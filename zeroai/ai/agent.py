"""The agent loop: model ↔ tools, until the model answers in plain text.

Design notes (speed + cost + correctness):
- Only the "core" tools plus keyword-matched groups are attached up front; anything else
  comes in via load_tools. Fewer schemas per request = fewer tokens on every round.
- Read-only tool calls in one round run in parallel; mutating calls run one at a time in
  the order the model gave them (so "create role X, then give X to Bob" can't race).
- Read results are cached for the turn, and the cache is dropped after any mutation so a
  list_roles after create_role is never stale.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any

import discord

from zeroai.ai.context import ContextPlan
from zeroai.ai.effort import pick_effort
from zeroai.ai.textcalls import parse_text_tool_calls
from zeroai.ai.openrouter import (
    OpenRouterClient,
    message_text,
    needs_cache_markers,
    system_message,
)
from zeroai.core.config import (
    MAX_LOADER_STREAK,
    MAX_TOOL_ROUNDS,
    MAX_TURN_INPUT_TOKENS,
    OPENROUTER_LONG_MAX_TOKENS,
    OPENROUTER_SUMMARY_MAX_TOKENS,
)
from zeroai.tools.common import result_json
from zeroai.tools.registry.dispatch import READ_ONLY_TOOLS, run_tool, tool_timeout
from zeroai.tools.registry.selection import (
    names_from_loader_args,
    names_from_loader_result,
    select_schemas,
)
from zeroai.utils.text import clean_model_text, truncate

log = logging.getLogger("zeroai.agent")

_LOADER_TOOLS = frozenset({"load_tools", "list_tools"})
_NUDGE = (
    "Those tools are attached now. Call them, or reply in plain text. "
    "Do not call load_tools or list_tools again."
)
_SKIP_SUMMARY_KEYS = frozenset({"ok", "action", "jump_url", "overwrite", "payload", "arguments", "prev", "previous"})


@dataclass
class ChatResult:
    text: str
    tools_used: list[str] = field(default_factory=list)

    @property
    def used_purge(self) -> bool:
        return "purge_messages" in self.tools_used


# ---------- tool-call parsing (providers disagree on the exact shape) ----------


# Arguments that weren't valid JSON (often cut off). Running the tool with {} instead could do the
# wrong thing with defaults (e.g. purge the current channel), so such calls are refused.
BAD_ARGS = '{"__invalid_arguments__": true}'


def _args_json(raw: Any) -> str:
    if raw is None or raw == "":
        return "{}"
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return BAD_ARGS
        return raw if isinstance(parsed, dict) else BAD_ARGS
    if isinstance(raw, dict):
        return json.dumps(raw, default=str)
    return "{}"


def extract_tool_calls(message: dict[str, Any]) -> list[dict[str, Any]]:
    blobs: list[Any] = [message.get("tool_calls"), message.get("toolCalls")]
    content = message.get("content")
    if isinstance(content, list):
        blobs.append(content)
    fc = message.get("function_call")
    if isinstance(fc, dict):
        blobs.append([{"type": "function", "function": fc, "id": "call-0"}])

    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for blob in blobs:
        if isinstance(blob, str):
            try:
                blob = json.loads(blob)
            except json.JSONDecodeError:
                continue
        if not isinstance(blob, list):
            continue
        for raw in blob:
            if not isinstance(raw, dict) or str(raw.get("type") or "") in {"text", "output_text", "reasoning"}:
                continue
            fn = raw.get("function")
            if isinstance(fn, dict):
                name, arguments = str(fn.get("name") or ""), fn.get("arguments")
            else:
                name = str(raw.get("name") or "")
                arguments = raw.get("input") if "input" in raw else raw.get("arguments")
            name = name.strip()
            if not name:
                continue
            call_id = str(raw.get("id") or f"call-{len(out)}")
            if call_id in seen:
                continue
            seen.add(call_id)
            out.append({"id": call_id, "type": "function", "function": {"name": name, "arguments": _args_json(arguments)}})
    return out


# ---------- tool result shaping ----------


def _compact_json(value: Any) -> Any:
    """Drop null / empty values recursively so tool results cost fewer tokens."""
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, val in value.items():
            cleaned = _compact_json(val)
            if cleaned is None or cleaned == "" or cleaned == [] or cleaned == {}:
                continue
            out[key] = cleaned
        return out
    if isinstance(value, list):
        items = (_compact_json(v) for v in value)
        return [v for v in items if not (v is None or v == "" or v == [] or v == {})]
    return value


def clip_tool_result(text: str, limit: int) -> str:
    raw = text or ""
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return truncate(raw, limit)
    if isinstance(data, dict):
        # Undo bookkeeping is for the audit log, not the model
        data = {k: v for k, v in data.items() if k not in {"prev", "previous"}}
    compact = json.dumps(_compact_json(data), ensure_ascii=False, separators=(",", ":"), default=str)
    if len(compact) <= limit:
        return compact
    return truncate(compact, limit) + " [truncated — ask for a narrower query if you need the rest]"


def local_summary(pairs: list[tuple[str, str]]) -> str:
    """Turn tool JSON into a short chat line — used when the model can't produce a reply."""
    chunks: list[str] = []
    for name, raw in pairs:
        try:
            data = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            chunks.append(truncate(str(raw), 200))
            continue
        if not isinstance(data, dict):
            chunks.append(truncate(str(data), 200))
            continue
        if data.get("ok") is False:
            chunks.append(f"{name}: " + str(data.get("error") or "failed")[:240])
            continue
        action = str(data.get("action") or name).replace("_", " ")
        extras: list[str] = []
        for key, val in data.items():
            if key in _SKIP_SUMMARY_KEYS or key.endswith("_id") or key.endswith("_json") or val in (None, "", [], {}):
                continue
            if isinstance(val, list):
                extras.append(f"{key}×{len(val)}" if val and isinstance(val[0], dict) else ", ".join(str(x) for x in val[:10]))
            elif isinstance(val, (str, int, float, bool)):
                extras.append(str(val)[:80])
        chunks.append(f"{action}: " + " · ".join(extras[:5]) if extras else action)
    return truncate("\n".join(chunks).strip() or "done", 1500)


def _cache_key(name: str, arguments: Any) -> tuple[str, str]:
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except json.JSONDecodeError:
            return (name, arguments)
    return (name, json.dumps(arguments, sort_keys=True, default=str))


# ---------- the loop ----------


class Agent:
    def __init__(self, client: OpenRouterClient) -> None:
        self.client = client

    async def run(
        self,
        *,
        system_prompt: str,
        user_payload: str,
        user_text: str,
        guild: discord.Guild,
        requester: discord.Member,
        current_channel: discord.abc.GuildChannel | discord.Thread | None,
        source_message: discord.Message | None,
        model: str,
        plan: ContextPlan,
    ) -> ChatResult:
        state = _Turn(
            client=self.client,
            guild=guild,
            requester=requester,
            current_channel=current_channel,
            source_message=source_message,
            model=model,
            plan=plan,
            user_text=user_text,
        )
        state.messages = [
            system_message(system_prompt, cache=needs_cache_markers(model)),
            {"role": "user", "content": user_payload},
        ]
        from zeroai.ai.subagents import CURRENT_AGENT

        token = CURRENT_AGENT.set(
            {
                "client": self.client,
                "system_prompt": system_prompt,
                "model": model,
                "plan": plan,
                "depth": 0,
                "head": "\n".join(user_payload.splitlines()[:3]),
                "request": user_text,
            }
        )
        try:
            return await state.loop()
        finally:
            CURRENT_AGENT.reset(token)


@dataclass
class _Turn:
    client: OpenRouterClient
    guild: discord.Guild
    requester: discord.Member
    current_channel: Any
    source_message: discord.Message | None
    model: str
    plan: ContextPlan
    user_text: str
    messages: list[dict[str, Any]] = field(default_factory=list)
    tools_used: list[str] = field(default_factory=list)
    result_pairs: list[tuple[str, str]] = field(default_factory=list)
    extra_tools: set[str] = field(default_factory=set)
    seen_calls: set[tuple[str, str]] = field(default_factory=set)
    read_cache: dict[tuple[str, str], str] = field(default_factory=dict)
    effort: str | None = None
    input_tokens: int = 0
    max_rounds: int = MAX_TOOL_ROUNDS
    token_cap: int = MAX_TURN_INPUT_TOKENS
    is_subagent: bool = False
    last_problem: str = ""

    def _tools(self) -> list[dict[str, Any]]:
        tools = select_schemas(self.user_text, self.extra_tools)
        if self.is_subagent:  # subagents never delegate again
            tools = [t for t in tools if (t.get("function") or {}).get("name") != "delegate_tasks"]
        return tools

    async def loop(self) -> ChatResult:
        if not self.is_subagent and pick_effort(self.user_text) == "high":
            self.extra_tools.add("delegate_tasks")  # difficult/long ask: let the lead hand it off
        tools = self._tools()
        # "auto" = think harder only for heavy asks; a fixed low/medium/high in .env wins
        cfg = getattr(self.client, "config", None)
        self.effort = pick_effort(self.user_text) if getattr(cfg, "reasoning_effort", "") == "auto" else None
        loader_streak = 0
        nudged = False

        for round_idx in range(self.max_rounds):
            message, calls, visible, finish = await self._model_round(tools)
            assistant_msg: dict[str, Any] = {"role": "assistant", "content": visible}
            if calls:
                assistant_msg["tool_calls"] = calls
            self.messages.append(assistant_msg)

            if not calls:
                text = clean_model_text(visible)
                if text:
                    return ChatResult(text, self.tools_used)
                if self.result_pairs:
                    summary = local_summary(self.result_pairs)
                    if self.last_problem == "cut_off":
                        summary += "\n⚠️ I got cut off before finishing — anything after these steps wasn't done."
                    return ChatResult(summary, self.tools_used)
                return ChatResult(self._empty_reply(finish), self.tools_used)

            log.info("tool round %s: %s call(s)", round_idx + 1, len(calls))
            results = await self._execute(calls)

            names = [n for n, _ in results]
            loader_only = bool(names) and all(n in _LOADER_TOOLS for n in names)
            repeats = 0
            expanded = False
            for call, (name, result) in zip(calls, results):
                sig = _cache_key(name, call["function"]["arguments"])
                if sig in self.seen_calls:
                    repeats += 1
                self.seen_calls.add(sig)
                if name in _LOADER_TOOLS:
                    self.extra_tools.update(names_from_loader_args(call["function"]["arguments"]))
                    self.extra_tools.update(names_from_loader_result(result))
                    expanded = True
                else:
                    self.tools_used.append(name)
                    self.result_pairs.append((name, result))
                self.messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "name": name,
                        "content": clip_tool_result(result, self.plan.tool_result_chars),
                    }
                )
            if expanded:
                tools = self._tools()

            if self.input_tokens > self.token_cap:
                log.warning("request used %s input tokens (cap %s); wrapping up", self.input_tokens, self.token_cap)
                return await self._summarize()

            if repeats == len(results) and not loader_only:
                log.warning("identical tool calls repeated; wrapping up")
                return await self._summarize()

            if loader_only:
                loader_streak += 1
                if self.extra_tools and not nudged:
                    self.messages.append({"role": "user", "content": _NUDGE})
                    nudged = True
                elif loader_streak >= MAX_LOADER_STREAK:
                    return await self._summarize()
            else:
                loader_streak = 0

        log.info("tool round cap reached; asking for a final reply")
        return await self._summarize()

    async def _model_round(self, tools: list[dict[str, Any]]) -> tuple[dict[str, Any], list[dict[str, Any]], str, str]:
        """One model call → (message, tool calls, visible text, finish_reason).

        - Tool calls the provider left as plain text (DeepSeek DSML, <tool_call> tags) are parsed into
          real calls and never shown in chat.
        - If the output was cut off (finish_reason=length, or half-written tool markup), the round is
          retried once with much more output room instead of posting garbage or a fake excuse.
        """
        max_tokens: int | None = None
        for attempt in range(2):
            data = await self.client.complete(
                self.messages, tools=tools, model=self.model, guild_id=self.guild.id,
                effort=self.effort, max_tokens=max_tokens,
            )
            choice = (data.get("choices") or [None])[0] or {}
            message = choice.get("message") or {}
            finish = str(choice.get("finish_reason") or "")
            try:
                self.input_tokens += int((data.get("usage") or {}).get("prompt_tokens") or 0)
            except (TypeError, ValueError):
                pass
            calls = extract_tool_calls(message)
            visible = message_text(message) or ""
            truncated = finish == "length"
            if not calls:
                parsed, leftover, broken = parse_text_tool_calls(visible)
                if parsed or broken:
                    log.warning("model wrote tool calls as text (%d parsed, cut off=%s)", len(parsed), broken)
                    visible = leftover
                calls = parsed if not broken else []
                truncated = truncated or broken
            if truncated and calls:
                # Cut off mid tool call: the last call's arguments may be incomplete JSON. Never run
                # those — retry with more room, and on the second cut-off drop the calls entirely.
                calls = [] if attempt == 1 else calls
            if not truncated or attempt == 1:
                if truncated:
                    self.last_problem = "cut_off"
                return message, calls, "" if truncated else visible, finish
            log.warning("model output was cut off (finish=%s); retrying with more room", finish or "markup")
            max_tokens = OPENROUTER_LONG_MAX_TOKENS
        return {}, [], "", ""

    def _empty_reply(self, finish: str) -> str:
        """Honest reply when the model gave no usable answer (never a fake excuse)."""
        if self.last_problem == "cut_off" or finish == "length":
            return (
                "⚠️ I couldn't finish that: my answer was too long and got cut off twice, so nothing was changed. "
                "Try asking for a smaller version, or split it into steps."
            )
        if finish == "content_filter":
            return "⚠️ The AI provider blocked that answer (content filter), so nothing was changed."
        return (
            "⚠️ The model sent back an empty answer"
            + (f" (finish reason: {finish})" if finish else "")
            + ", so nothing was changed. Try again; if it keeps happening, switch OPENROUTER_MODEL."
        )

    async def _execute(self, calls: list[dict[str, Any]]) -> list[tuple[str, str]]:
        """Reads in parallel, writes sequentially in order; results keep the call order."""
        results: list[tuple[str, str] | None] = [None] * len(calls)
        pending_reads: list[int] = []

        async def flush_reads() -> None:
            if not pending_reads:
                return
            done = await asyncio.gather(*(self._run_one(calls[i]) for i in pending_reads))
            for i, res in zip(pending_reads, done):
                results[i] = res
            pending_reads.clear()

        for i, call in enumerate(calls):
            name = call["function"]["name"]
            if name in READ_ONLY_TOOLS or name in _LOADER_TOOLS:
                pending_reads.append(i)
                continue
            await flush_reads()
            results[i] = await self._run_one(call)
        await flush_reads()
        return [r if r is not None else ("", result_json(False, error="not run")) for r in results]

    async def _run_one(self, call: dict[str, Any]) -> tuple[str, str]:
        name = call["function"]["name"]
        arguments = call["function"]["arguments"]
        if arguments == BAD_ARGS:
            return name, result_json(
                False, error="your arguments were not valid JSON (maybe cut off) — nothing ran; call it again with complete arguments"
            )
        key = _cache_key(name, arguments)
        is_read = name in READ_ONLY_TOOLS
        if is_read and key in self.read_cache:
            return name, self.read_cache[key]

        t0 = time.perf_counter()
        try:
            result = await asyncio.wait_for(
                run_tool(
                    name,
                    arguments,
                    guild=self.guild,
                    requester=self.requester,
                    current_channel=self.current_channel,
                    source_message=self.source_message,
                ),
                timeout=tool_timeout(name),
            )
        except asyncio.TimeoutError:
            result = result_json(False, error=f"{name} timed out — it may have partially completed")
        log.info("tool %s finished in %.2fs", name, time.perf_counter() - t0)

        if is_read:
            self.read_cache[key] = result
        elif name not in _LOADER_TOOLS:
            # Something changed: earlier reads may be stale now
            self.read_cache.clear()
        return name, result

    async def _summarize(self) -> ChatResult:
        fallback = local_summary(self.result_pairs) if self.result_pairs else self._empty_reply("")
        try:
            # Keep the tool list (some providers reject tool messages without it) but forbid calls
            data = await self.client.complete(
                self.messages,
                tools=self._tools(),
                tool_choice="none",
                model=self.model,
                guild_id=self.guild.id,
                kind="summary_reply",
                max_tokens=OPENROUTER_SUMMARY_MAX_TOKENS,
                effort="low",  # just wording the final reply
            )
        except Exception:
            log.exception("summary round failed")
            return ChatResult(fallback, self.tools_used)
        choice = (data.get("choices") or [None])[0]
        text = message_text((choice or {}).get("message") or {})
        _calls, text, broken = parse_text_tool_calls(text or "")
        text = "" if broken else clean_model_text(text)
        return ChatResult(text or fallback, self.tools_used)
