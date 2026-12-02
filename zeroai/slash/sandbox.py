"""Sandboxed async Python runner for custom guild slash commands.

Admins can store Python that runs WITHOUT the LLM. Helpers:
- send / reply / send_embed / send_gif / send_sticker / …
- run_tool(name, **kwargs) → call any ZeroX tool (same admin + hierarchy checks as chat)
- options dict from Discord slash pickers (user/channel/role/string/…)

Security model (the previous regex blocklist was escapable — e.g. `random._os.system(...)`
and `(await send("x"))._state.http.token`):
- The code is parsed and checked as an AST: no imports, no access to any name or
  attribute starting with "_", no frame/code introspection attributes, no str.format
  (it can walk attributes), and only a small allow-list of builtins.
- Nothing powerful is ever handed to the script: helpers return plain data
  (SimpleNamespace / dict), never discord.py objects, and `random` is a tiny shim.
- Every loop iteration and function call ticks a budget, so `while True: pass` raises
  instead of freezing the bot; the whole run also has a wall-clock timeout.
No imports / OS / filesystem. Media is https link/embed only (no downloads).
"""

from __future__ import annotations

import ast
import asyncio
import json
import logging
import random as _random_mod
import time
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import discord

from zeroai.utils.embeds import make_embed
from zeroai.utils.net import ALLOWED_MEDIA_EXTS, assert_media_url, is_image_ext

log = logging.getLogger("zeroai.slash.sandbox")

_MAX_CODE_CHARS = 24_000
_TIMEOUT_SEC = 45.0
_MAX_SENDS = 25
_MAX_SEND_ATTEMPTS = 60
_MAX_TOOL_CALLS = 25
_MAX_EMBEDS = 10
_MAX_TICKS = 200_000  # loop iterations + function calls per run
_MAX_RANGE = 100_000
_ENTRY = "mimic_entry"
_TICK = "_mimic_tick"  # injected after validation; user code can't reference "_" names

# Attribute names that lead to frames / code / interpreter internals even without dunders
_FORBIDDEN_ATTRS = frozenset(
    {
        "format",
        "format_map",
        "mro",
        "gi_frame",
        "gi_code",
        "gi_yieldfrom",
        "cr_frame",
        "cr_code",
        "cr_await",
        "ag_frame",
        "ag_code",
        "ag_await",
        "f_back",
        "f_globals",
        "f_locals",
        "f_builtins",
        "f_code",
        "tb_frame",
        "tb_next",
        "func_globals",
        "func_code",
        "with_traceback",
    }
)
_FORBIDDEN_ATTR_PREFIXES = ("gi_", "cr_", "ag_", "f_", "tb_", "co_", "func_")
_FORBIDDEN_NAMES = frozenset(
    {
        "eval",
        "exec",
        "compile",
        "open",
        "input",
        "getattr",
        "setattr",
        "delattr",
        "hasattr",
        "globals",
        "locals",
        "vars",
        "dir",
        "type",
        "object",
        "super",
        "breakpoint",
        "help",
        "memoryview",
        "classmethod",
        "staticmethod",
        "property",
        "exit",
        "quit",
    }
)
_FORBIDDEN_NODES: tuple[type[ast.AST], ...] = (ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal, ast.ClassDef)

_BLOCKED_TOOLS = frozenset(
    {
        "create_slash_command",
        "edit_slash_command",
        "delete_slash_command",
        "list_slash_commands",
        "create_macro",
        "run_macro",
        "schedule_tool",
        "load_tools",
        "list_tools",
        "set_model",
        "set_personality",
        "set_usage_budget",
        "import_server_config",
    }
)


class SandboxLimit(RuntimeError):
    """Raised inside the script when it exceeds a resource limit."""


def _safe_range(*args: int) -> range:
    r = range(*args)
    if len(r) > _MAX_RANGE:
        raise SandboxLimit(f"range too large (max {_MAX_RANGE} items)")
    return r


class _SafeRandom:
    """Just the useful bits of `random` — the real module exposes `os` via random._os."""

    def __init__(self) -> None:
        self.__rng = _random_mod.Random()

    def random(self) -> float:
        return self.__rng.random()

    def randint(self, a: int, b: int) -> int:
        return self.__rng.randint(a, b)

    def uniform(self, a: float, b: float) -> float:
        return self.__rng.uniform(a, b)

    def choice(self, seq: Any) -> Any:
        return self.__rng.choice(seq)

    def choices(self, seq: Any, k: int = 1) -> list[Any]:
        return self.__rng.choices(seq, k=min(int(k), 1000))

    def sample(self, seq: Any, k: int) -> list[Any]:
        return self.__rng.sample(list(seq), k)

    def shuffle(self, seq: list[Any]) -> None:
        self.__rng.shuffle(seq)


def _safe_builtins() -> dict[str, Any]:
    return {
        "abs": abs,
        "all": all,
        "any": any,
        "bool": bool,
        "dict": dict,
        "enumerate": enumerate,
        "filter": filter,
        "float": float,
        "int": int,
        "isinstance": isinstance,
        "len": len,
        "list": list,
        "map": map,
        "max": max,
        "min": min,
        "range": _safe_range,
        "repr": repr,
        "reversed": reversed,
        "round": round,
        "set": set,
        "sorted": sorted,
        "str": str,
        "sum": sum,
        "tuple": tuple,
        "zip": zip,
        "Exception": Exception,
        "ValueError": ValueError,
        "KeyError": KeyError,
        "RuntimeError": RuntimeError,
        "True": True,
        "False": False,
        "None": None,
    }


def _check_ast(tree: ast.AST) -> str | None:
    for node in ast.walk(tree):
        if isinstance(node, _FORBIDDEN_NODES):
            return f"{type(node).__name__.lower()} statements aren't allowed in slash code"
        if isinstance(node, ast.Attribute):
            attr = node.attr
            if attr.startswith("_") or attr in _FORBIDDEN_ATTRS or attr.startswith(_FORBIDDEN_ATTR_PREFIXES):
                return f"attribute .{attr} isn't allowed in slash code"
        elif isinstance(node, ast.Name):
            if node.id.startswith("_") or node.id in _FORBIDDEN_NAMES:
                return f"name {node.id!r} isn't allowed in slash code"
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            args = node.args
            for a in [*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg]:
                if a is not None and a.arg.startswith("_"):
                    return f"argument name {a.arg!r} isn't allowed"
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("_"):
                return f"function name {node.name!r} isn't allowed"
        elif isinstance(node, ast.keyword) and node.arg and node.arg.startswith("_"):
            return f"keyword {node.arg!r} isn't allowed"
        elif isinstance(node, ast.alias):
            return "imports aren't allowed"
    return None


class _InjectTicks(ast.NodeTransformer):
    """Insert `_mimic_tick()` at the top of every loop body and function body."""

    @staticmethod
    def _tick() -> ast.stmt:
        return ast.Expr(value=ast.Call(func=ast.Name(id=_TICK, ctx=ast.Load()), args=[], keywords=[]))

    def _inject(self, node: Any) -> Any:
        self.generic_visit(node)
        node.body.insert(0, self._tick())
        return node

    visit_For = visit_AsyncFor = visit_While = visit_FunctionDef = visit_AsyncFunctionDef = _inject

    def visit_comprehension(self, node: ast.comprehension) -> ast.comprehension:
        # [x for a in A for b in B] can't hold statements, so tick through a filter that is always True
        self.generic_visit(node)
        node.ifs.append(ast.Call(func=ast.Name(id=_TICK, ctx=ast.Load()), args=[], keywords=[]))
        return node


def _wrap(code: str) -> ast.Module:
    """Parse user code as the body of `async def mimic_entry(): ...`."""
    lines = code.strip().splitlines() or ["pass"]
    source = f"async def {_ENTRY}():\n" + "\n".join("    " + ln for ln in lines) + "\n"
    return ast.parse(source, filename="<zeroai-slash>", mode="exec")


def validate_slash_code(code: str) -> str | None:
    """Return an error string if code is unsafe / invalid, else None."""
    text = (code or "").strip()
    if not text:
        return "code is empty"
    if len(text) > _MAX_CODE_CHARS:
        return f"code too long (max {_MAX_CODE_CHARS} chars)"
    try:
        tree = _wrap(text)
    except SyntaxError as exc:
        return f"code has a syntax error: {exc.msg} (line {max(1, (exc.lineno or 1) - 1)})"
    err = _check_ast(tree)
    if err:
        return f"code blocked by safety check: {err} — use send/run_tool/… helpers only"
    return None


def _info_guild(guild: discord.Guild) -> SimpleNamespace:
    return SimpleNamespace(id=guild.id, name=guild.name, member_count=guild.member_count)


def _info_channel(channel: Any) -> SimpleNamespace:
    return SimpleNamespace(
        id=getattr(channel, "id", None),
        name=getattr(channel, "name", None),
        mention=getattr(channel, "mention", None),
    )


def _info_member(member: discord.Member) -> SimpleNamespace:
    return SimpleNamespace(
        id=member.id,
        name=member.name,
        display_name=getattr(member, "display_name", None) or member.name,
        mention=member.mention,
        nick=member.nick,
    )


def _msg_info(msg: Any) -> SimpleNamespace | None:
    """Plain data about a sent message — never the live discord.Message (it carries the bot token)."""
    if msg is None:
        return None
    return SimpleNamespace(
        id=getattr(msg, "id", None),
        channel_id=getattr(getattr(msg, "channel", None), "id", None),
        jump_url=getattr(msg, "jump_url", None),
        content=getattr(msg, "content", None),
    )


def _plain_embed(embed: Any) -> discord.Embed:
    """Accept make_embed() results or dicts; always rebuild so scripts can't smuggle objects in."""
    if isinstance(embed, discord.Embed):
        return discord.Embed.from_dict(embed.to_dict())
    if isinstance(embed, dict):
        return make_embed(**{k: v for k, v in embed.items() if isinstance(k, str) and not k.startswith("_")})
    raise ValueError("embed must come from make_embed(...) or be a dict")


def _tool_arg(value: Any) -> Any:
    """Convert sandbox values into tool-friendly args (ids for members/channels/roles)."""
    if isinstance(value, SimpleNamespace):
        if getattr(value, "url", None) and not getattr(value, "id", None):
            return str(value.url)
        return str(getattr(value, "id", value))
    return value


@dataclass
class SlashRunContext:
    guild: discord.Guild
    channel: discord.abc.Messageable
    member: discord.Member
    details: str
    options: dict[str, Any] = field(default_factory=dict)
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None
    interaction: discord.Interaction | None = None
    sent_count: int = 0
    send_attempts: int = 0
    tool_calls: int = 0
    notes: list[str] = field(default_factory=list)


class SlashAPI:
    """Helpers injected into sandboxed slash-command scripts."""

    def __init__(self, ctx: SlashRunContext) -> None:
        self._ctx = ctx

    def _bump_send(self) -> None:
        # Successful sends are capped; attempts are capped separately so a script
        # can't retry failing sends forever and hammer the API.
        if self._ctx.sent_count >= _MAX_SENDS:
            raise RuntimeError(f"send limit reached ({_MAX_SENDS} messages per slash run)")
        if self._ctx.send_attempts >= _MAX_SEND_ATTEMPTS:
            raise RuntimeError(f"too many failed sends ({_MAX_SEND_ATTEMPTS} attempts)")
        self._ctx.send_attempts += 1
        self._ctx.sent_count += 1

    async def send(self, content: str = "", embed: Any = None, embeds: list[Any] | None = None) -> Any:
        """Send a text message (optionally with embeds) in the current channel."""
        text = str(content or "")
        if len(text) > 2000:
            raise ValueError("content max 2000 chars")
        kwargs: dict[str, Any] = {}
        emb_list = ([embed] if embed is not None else []) + list(embeds or [])
        if emb_list:
            kwargs["embeds"] = [_plain_embed(e) for e in emb_list[:_MAX_EMBEDS]]
        self._bump_send()
        try:
            msg = await self._ctx.channel.send(  # type: ignore[union-attr]
                content=text or None,
                allowed_mentions=discord.AllowedMentions(everyone=False, users=True, roles=True),
                **kwargs,
            )
        except Exception:
            self._ctx.sent_count -= 1
            raise
        return _msg_info(msg)

    async def send_file(self, url: str, content: str = "", filename: str | None = None) -> Any:
        return await self.send_files([url], content=content)

    async def send_files(
        self,
        urls: list[str],
        content: str = "",
        filenames: list[str | None] | None = None,  # noqa: ARG002
    ) -> Any:
        if not urls:
            raise ValueError("need at least one url")
        if len(urls) > 10:
            raise ValueError("max 10 media urls")

        cleaned: list[tuple[str, str]] = []
        for raw in urls:
            cleaned.append(assert_media_url(str(raw).strip(), allowed=ALLOWED_MEDIA_EXTS))

        text = str(content or "")
        if len(text) > 2000:
            raise ValueError("content max 2000 chars")

        embeds: list[discord.Embed] = []
        link_lines: list[str] = []
        for media_url, ext in cleaned:
            if is_image_ext(ext):
                emb = discord.Embed()
                emb.set_image(url=media_url)
                embeds.append(emb)
            else:
                link_lines.append(media_url)

        parts = [text] if text else []
        parts.extend(link_lines)
        body = "\n".join(parts).strip()
        if len(body) > 2000:
            raise ValueError("content + media urls exceed 2000 chars")

        self._bump_send()
        send_kwargs: dict[str, Any] = {
            "content": body or None,
            "allowed_mentions": discord.AllowedMentions(everyone=False, users=True, roles=True),
        }
        if embeds:
            send_kwargs["embeds"] = embeds[:10]
        try:
            msg = await self._ctx.channel.send(**send_kwargs)  # type: ignore[union-attr]
        except Exception:
            self._ctx.sent_count -= 1
            raise
        return _msg_info(msg)

    async def send_sticker(self, sticker: str | int) -> Any:
        stickers = list(getattr(self._ctx.guild, "stickers", []) or [])
        target = None
        raw = str(sticker).strip()
        if raw.isdigit():
            target = discord.utils.get(stickers, id=int(raw))
        if target is None:
            needle = raw.lower()
            matches = [s for s in stickers if (s.name or "").lower() == needle]
            target = matches[0] if matches else None
            if target is None:
                partial = [s for s in stickers if needle in (s.name or "").lower()]
                target = partial[0] if len(partial) == 1 else None
        if target is None:
            raise ValueError(f"sticker not found: {sticker!r}")
        self._bump_send()
        try:
            msg = await self._ctx.channel.send(stickers=[target])  # type: ignore[union-attr]
        except Exception:
            self._ctx.sent_count -= 1
            raise
        return _msg_info(msg)

    async def send_image(self, url: str, content: str = "") -> Any:
        return await self.send_file(url, content=content)

    async def send_gif(self, url: str, content: str = "") -> Any:
        return await self.send_file(url, content=content)

    async def run_tool(self, tool: str, **kwargs: Any) -> dict[str, Any]:
        """
        Run any ZeroX tool (change_nickname, timeout_member, purge_messages, …).
        Uses the slash invoker as requester — same hierarchy/admin checks as chat tools.
        """
        from zeroai.tools.registry.dispatch import HANDLERS, run_tool

        name = str(tool or "").strip()
        if not name:
            raise ValueError("tool name required")
        if name in _BLOCKED_TOOLS:
            raise ValueError(f"can't call {name} from slash code")
        if name not in HANDLERS:
            raise ValueError(f"unknown tool: {name}")
        if self._ctx.tool_calls >= _MAX_TOOL_CALLS:
            raise RuntimeError(f"tool call limit reached ({_MAX_TOOL_CALLS} per slash run)")
        self._ctx.tool_calls += 1

        args = {k: _tool_arg(v) for k, v in kwargs.items()}
        result = await run_tool(
            name,
            args,
            guild=self._ctx.guild,
            requester=self._ctx.member,
            current_channel=self._ctx.current_channel,
            source_message=None,
        )
        try:
            parsed = json.loads(result) if isinstance(result, str) else {"ok": True, "raw": result}
        except (json.JSONDecodeError, TypeError):
            parsed = {"ok": True, "raw": result}
        if not isinstance(parsed, dict):
            parsed = {"ok": True, "raw": parsed}
        self._ctx.notes.append(name)
        if parsed.get("ok") is False:
            raise RuntimeError(parsed.get("error") or f"{name} failed")
        return parsed

    # Friendly aliases → run_tool
    async def change_nickname(self, member: Any, nickname: str | None = None) -> dict[str, Any]:
        return await self.run_tool("change_nickname", member=_tool_arg(member), nickname=nickname)

    async def timeout(self, member: Any, duration: str | int, reason: str | None = None) -> dict[str, Any]:
        return await self.run_tool(
            "timeout_member",
            member=_tool_arg(member),
            duration=duration,
            reason=reason,
        )

    async def kick(self, member: Any, reason: str | None = None) -> dict[str, Any]:
        return await self.run_tool("kick_member", member=_tool_arg(member), reason=reason)

    async def ban(self, member: Any, reason: str | None = None) -> dict[str, Any]:
        return await self.run_tool("ban_member", member=_tool_arg(member), reason=reason)

    async def purge(self, amount: int, channel: Any = None) -> dict[str, Any]:
        kwargs: dict[str, Any] = {"amount": amount}
        if channel is not None:
            kwargs["channel"] = _tool_arg(channel)
        return await self.run_tool("purge_messages", **kwargs)

    async def lock(self, channel: Any = None) -> dict[str, Any]:
        kwargs: dict[str, Any] = {}
        if channel is not None:
            kwargs["channel"] = _tool_arg(channel)
        return await self.run_tool("lock_channel", **kwargs)

    async def unlock(self, channel: Any = None) -> dict[str, Any]:
        kwargs: dict[str, Any] = {}
        if channel is not None:
            kwargs["channel"] = _tool_arg(channel)
        return await self.run_tool("unlock_channel", **kwargs)

    async def rank(self, member: Any, role: Any) -> dict[str, Any]:
        return await self.run_tool("rank", member=_tool_arg(member), role=_tool_arg(role))

    async def unrank(self, member: Any, role: Any) -> dict[str, Any]:
        return await self.run_tool("unrank", member=_tool_arg(member), role=_tool_arg(role))

    async def softban(self, member: Any, reason: str | None = None) -> dict[str, Any]:
        return await self.run_tool("softban_member", member=_tool_arg(member), reason=reason)

    async def unban(self, user: Any, reason: str | None = None) -> dict[str, Any]:
        return await self.run_tool("unban_member", user=_tool_arg(user), reason=reason)

    async def remove_timeout(self, member: Any, reason: str | None = None) -> dict[str, Any]:
        return await self.run_tool("remove_timeout", member=_tool_arg(member), reason=reason)

    async def move(self, member: Any, channel: Any = None) -> dict[str, Any]:
        kwargs: dict[str, Any] = {"member": _tool_arg(member)}
        if channel is not None:
            kwargs["channel"] = _tool_arg(channel)
        else:
            kwargs["channel"] = "none"
        return await self.run_tool("move_member", **kwargs)

    async def disconnect(self, member: Any) -> dict[str, Any]:
        return await self.run_tool("disconnect_member", member=_tool_arg(member))

    async def mute(self, member: Any, mute: bool = True) -> dict[str, Any]:
        return await self.run_tool("server_mute_member", member=_tool_arg(member), mute=mute)

    async def deafen(self, member: Any, deafen: bool = True) -> dict[str, Any]:
        return await self.run_tool("server_deafen_member", member=_tool_arg(member), deafen=deafen)

    async def slowmode(self, seconds: int, channel: Any = None) -> dict[str, Any]:
        kwargs: dict[str, Any] = {"seconds": seconds}
        if channel is not None:
            kwargs["channel"] = _tool_arg(channel)
        return await self.run_tool("set_slowmode", **kwargs)

    async def pin(self, message_id: Any = None, **kwargs: Any) -> dict[str, Any]:
        if message_id is not None:
            kwargs["message_id"] = _tool_arg(message_id)
        return await self.run_tool("pin_message", **kwargs)

    async def unpin(self, message_id: Any = None, **kwargs: Any) -> dict[str, Any]:
        if message_id is not None:
            kwargs["message_id"] = _tool_arg(message_id)
        return await self.run_tool("unpin_message", **kwargs)

    async def react(self, emoji: str, message_id: Any = None, **kwargs: Any) -> dict[str, Any]:
        kwargs["emoji"] = emoji
        if message_id is not None:
            kwargs["message_id"] = _tool_arg(message_id)
        return await self.run_tool("add_reaction", **kwargs)

    async def send_to(self, content: str, channel: Any = None, **kwargs: Any) -> dict[str, Any]:
        """Post via send_message tool (supports channel picker + media urls)."""
        args: dict[str, Any] = {"content": content, **kwargs}
        if channel is not None:
            args["channel"] = _tool_arg(channel)
        return await self.run_tool("send_message", **args)

    async def warn(self, member: Any, reason: str | None = None) -> dict[str, Any]:
        return await self.run_tool("warn_member", member=_tool_arg(member), reason=reason)

    async def hide(self, channel: Any = None) -> dict[str, Any]:
        kwargs: dict[str, Any] = {}
        if channel is not None:
            kwargs["channel"] = _tool_arg(channel)
        return await self.run_tool("hide_channel", **kwargs)

    async def unhide(self, channel: Any = None) -> dict[str, Any]:
        kwargs: dict[str, Any] = {}
        if channel is not None:
            kwargs["channel"] = _tool_arg(channel)
        return await self.run_tool("unhide_channel", **kwargs)

    async def remind(self, content: str, delay: str | int) -> dict[str, Any]:
        return await self.run_tool("create_reminder", content=content, **{"in": delay})

    async def reply(self, content: str = "", *, embed: Any = None, embeds: list[Any] | None = None) -> Any:
        """Reply on the slash interaction followup (preferred for status messages)."""
        text = str(content or "")
        if len(text) > 2000:
            raise ValueError("content max 2000 chars")
        inter = self._ctx.interaction
        kwargs: dict[str, Any] = {
            "allowed_mentions": discord.AllowedMentions(everyone=False, users=True, roles=True),
        }
        if text:
            kwargs["content"] = text
        emb_list: list[discord.Embed] = []
        if embed is not None:
            emb_list.append(_plain_embed(embed))
        for e in (embeds or [])[:_MAX_EMBEDS]:
            emb_list.append(_plain_embed(e))
        if emb_list:
            kwargs["embeds"] = emb_list
        self._bump_send()
        try:
            if inter is not None:
                return _msg_info(await inter.followup.send(**kwargs))
            return _msg_info(await self._ctx.channel.send(**kwargs))  # type: ignore[union-attr]
        except Exception:
            self._ctx.sent_count -= 1
            raise

    async def send_embed(self, embed: Any = None, content: str = "", **kwargs: Any) -> Any:
        """Send an embed. Pass a make_embed(...) result, or kwargs for make_embed."""
        emb = _plain_embed(embed) if embed is not None else _plain_embed(kwargs)
        return await self.send(content=content, embed=emb)

    async def send_attachment(self, attachment: Any, content: str = "") -> Any:
        """Post a Discord slash attachment (https CDN url) as an embed/link — no download."""
        url = None
        if isinstance(attachment, SimpleNamespace):
            url = getattr(attachment, "url", None) or getattr(attachment, "proxy_url", None)
        elif isinstance(attachment, str):
            url = attachment
        if not url or not str(url).startswith("https://"):
            raise ValueError("attachment must be an https Discord upload from a slash attachment option")
        # Prefer image embed when possible; otherwise post the link
        try:
            return await self.send_file(str(url), content=content)
        except ValueError:
            text = f"{content}\n{url}".strip() if content else str(url)
            return await self.send(text)


async def run_slash_code(
    code: str,
    *,
    guild: discord.Guild,
    channel: discord.abc.Messageable,
    member: discord.Member,
    details: str = "",
    options: dict[str, Any] | None = None,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    interaction: discord.Interaction | None = None,
) -> tuple[bool, str, int]:
    """
    Execute sandboxed slash command code.
    Returns (ok, summary, messages_sent).
    """
    err = validate_slash_code(code)
    if err:
        return False, err, 0

    opts = options or {}
    ctx = SlashRunContext(
        guild=guild,
        channel=channel,
        member=member,
        details=details or "",
        options=opts,
        current_channel=current_channel,
        interaction=interaction,
    )
    api = SlashAPI(ctx)

    ticks = 0
    deadline = time.monotonic() + _TIMEOUT_SEC

    def tick() -> bool:
        nonlocal ticks
        ticks += 1
        if ticks > _MAX_TICKS:
            raise SandboxLimit(f"too much work (over {_MAX_TICKS} loop steps)")
        if ticks % 1000 == 0 and time.monotonic() > deadline:
            raise SandboxLimit("code ran too long")
        return True

    async def safe_sleep(seconds: float) -> None:
        await asyncio.sleep(max(0.0, min(float(seconds), 10.0)))

    ns: dict[str, Any] = {
        "__builtins__": _safe_builtins(),
        _TICK: tick,
        "send": api.send,
        "reply": api.reply,
        "send_file": api.send_file,
        "send_files": api.send_files,
        "send_sticker": api.send_sticker,
        "send_image": api.send_image,
        "send_gif": api.send_gif,
        "send_media": api.send_file,
        "send_embed": api.send_embed,
        "send_attachment": api.send_attachment,
        "make_embed": make_embed,
        "embed": make_embed,
        "run_tool": api.run_tool,
        "tool": api.run_tool,
        "change_nickname": api.change_nickname,
        "timeout": api.timeout,
        "remove_timeout": api.remove_timeout,
        "kick": api.kick,
        "ban": api.ban,
        "softban": api.softban,
        "unban": api.unban,
        "purge": api.purge,
        "lock": api.lock,
        "unlock": api.unlock,
        "rank": api.rank,
        "unrank": api.unrank,
        "move": api.move,
        "disconnect": api.disconnect,
        "mute": api.mute,
        "deafen": api.deafen,
        "slowmode": api.slowmode,
        "pin": api.pin,
        "unpin": api.unpin,
        "react": api.react,
        "send_to": api.send_to,
        "warn": api.warn,
        "hide": api.hide,
        "unhide": api.unhide,
        "remind": api.remind,
        "guild": _info_guild(guild),
        "channel": _info_channel(channel),
        "member": _info_member(member),
        "caller": _info_member(member),
        "details": details or "",
        "options": opts,
        "subcommand": opts.get("subcommand"),
        "subcommand_group": opts.get("subcommand_group") or opts.get("group"),
        "sleep": safe_sleep,
        "random": _SafeRandom(),
        "json_dumps": json.dumps,
        "json_loads": json.loads,
    }
    for key, val in opts.items():
        if key.isidentifier() and not key.startswith("_") and key not in ns:
            ns[key] = val

    tree = _InjectTicks().visit(_wrap(code))
    ast.fix_missing_locations(tree)
    try:
        exec(compile(tree, "<zeroai-slash>", "exec"), ns, ns)  # noqa: S102 — validated + instrumented AST
        result = await asyncio.wait_for(ns[_ENTRY](), timeout=_TIMEOUT_SEC)
    except asyncio.TimeoutError:
        return False, f"code timed out after {_TIMEOUT_SEC}s", ctx.sent_count
    except SandboxLimit as exc:
        return False, f"code stopped: {exc}", ctx.sent_count
    except Exception as exc:
        log.warning("slash code error: %s", exc)
        return False, f"code error: {type(exc).__name__}: {exc}", ctx.sent_count

    extra = ""
    if result is not None and str(result).strip():
        if ctx.sent_count == 0:
            try:
                await api.reply(str(result)[:2000])
            except Exception as exc:
                return False, f"failed to send return value: {exc}", ctx.sent_count
        else:
            extra = f" (returned {str(result)[:80]})"

    tools_bit = f" · tools={','.join(ctx.notes)}" if ctx.notes else ""
    return (
        True,
        f"code ok · sent {ctx.sent_count} message(s){tools_bit}{extra}",
        ctx.sent_count,
    )
