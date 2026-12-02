"""Subagents: the lead AI splits a big request into independent jobs that run in parallel.

Each subagent is a fresh, short agent loop with the same tools, permissions (the same admin as
requester, re-checked by run_tool) and audit logging, but:
- it only sees its own task plus a compact server header (not the lead's whole context);
- it cannot delegate again (depth 1 only), so there is no fan-out explosion;
- it gets fewer rounds and half the per-request token ceiling;
- at most MAX_SUBAGENTS run per request.
"""

from __future__ import annotations

import asyncio
import logging
from contextvars import ContextVar
from typing import Any

log = logging.getLogger("zeroai.subagents")

MAX_SUBAGENTS = 15  # an upper bound, not a target: the lead picks how many the task needs
SUBAGENT_MAX_ROUNDS = 8  # room to build long things in several steps
SUBAGENT_TIMEOUT_SECONDS = 130

SUBAGENT_NOTE = (
    "\n\n# You are a subagent\n"
    "The lead ZeroX agent gave you ONE job from an admin request; other subagents may be doing other jobs "
    "in parallel. Do only your job, in steps (plan, then one part per round). Nobody can answer questions, so never ask: pick sensible defaults, "
    "and if truly blocked, stop and say why. Finish with a 1–3 line report of exactly what you did "
    "(names of anything created/changed, anything that failed)."
)

# Set by Agent.run for the duration of one AI request; read by the delegate_tasks tool.
CURRENT_AGENT: ContextVar[dict[str, Any] | None] = ContextVar("zeroai_current_agent", default=None)


def _clean_tasks(tasks: Any) -> list[str]:
    if isinstance(tasks, str):
        tasks = [t for t in tasks.replace("\r", "").split("\n") if t.strip()]
    out: list[str] = []
    for t in tasks or []:
        if isinstance(t, dict):
            t = t.get("task") or t.get("description") or ""
        t = str(t).strip()
        if t:
            out.append(t[:1500])
    return out


async def run_subagents(tasks: Any, *, guild: Any, requester: Any, current_channel: Any, source_message: Any) -> dict[str, Any]:
    """Run each task in its own subagent concurrently; returns {"ok": bool, "results": [...]} or an error."""
    from zeroai.ai.agent import _Turn
    from zeroai.ai.openrouter import needs_cache_markers, system_message
    from zeroai.core.config import MAX_TURN_INPUT_TOKENS

    lead = CURRENT_AGENT.get()
    if lead is None:
        return {"ok": False, "error": "delegate_tasks only works inside an AI request"}
    if lead.get("depth", 0) >= 1:
        return {"ok": False, "error": "subagents can't delegate further — do the work yourself"}
    jobs = _clean_tasks(tasks)
    if not jobs:
        return {"ok": False, "error": "give delegate_tasks at least 1 task"}
    if len(jobs) > MAX_SUBAGENTS:
        return {"ok": False, "error": f"max {MAX_SUBAGENTS} subagents per request — merge some tasks"}

    system = lead["system_prompt"] + SUBAGENT_NOTE
    head = lead.get("head") or ""
    overall = lead.get("request") or ""

    async def one(idx: int, task: str) -> dict[str, Any]:
        token = CURRENT_AGENT.set({**lead, "depth": lead.get("depth", 0) + 1})
        try:
            turn = _Turn(
                client=lead["client"],
                guild=guild,
                requester=requester,
                current_channel=current_channel,
                source_message=source_message,
                model=lead["model"],
                plan=lead["plan"],
                user_text=task,
                max_rounds=SUBAGENT_MAX_ROUNDS,
                token_cap=max(50_000, MAX_TURN_INPUT_TOKENS // 2),
                is_subagent=True,
            )
            turn.messages = [
                system_message(system, cache=needs_cache_markers(lead["model"])),
                {
                    "role": "user",
                    "content": f"{head}\nOverall admin request (context only): {overall[:1500]}\n\nYOUR SUBTASK #{idx + 1}: {task}",
                },
            ]
            result = await asyncio.wait_for(turn.loop(), timeout=SUBAGENT_TIMEOUT_SECONDS)
            # keep each report short so 15 of them still fit in the lead's context
            report = result.text if len(result.text) <= 700 else result.text[:699] + "…"
            return {"task": task, "report": report, "tools_used": result.tools_used}
        except asyncio.TimeoutError:
            return {"task": task, "report": "timed out — some steps may have run", "tools_used": []}
        except Exception as exc:  # one subagent failing must not sink the others
            log.exception("subagent %s failed", idx + 1)
            return {"task": task, "report": f"failed: {exc}", "tools_used": []}
        finally:
            CURRENT_AGENT.reset(token)

    log.info("delegating %d subtasks", len(jobs))
    results = await asyncio.gather(*(one(i, t) for i, t in enumerate(jobs)))
    return {"ok": True, "results": list(results)}
