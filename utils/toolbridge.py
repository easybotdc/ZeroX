"""Run one of the AI engine's tool handlers directly from a normal (non-AI) command.

Lets commands like `!starboard` or `!ticketpanel` reuse the battle-tested feature code without calling
the AI. The command's own `@has_tier` check decides who may run it; this sets the request context the
handlers' permission gates expect, makes sure the AI-side database is open, and returns parsed JSON.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from discord.ext import commands

log = logging.getLogger("zerox.toolbridge")


async def call_tool(ctx: commands.Context, name: str, **kwargs: Any) -> dict[str, Any]:
    from zeroai.tools.perms import CURRENT_REQUESTER
    from zeroai.tools.registry.dispatch import HANDLERS

    ai = ctx.bot.get_cog("AI")
    if ai is not None:
        ai._ensure_db()
    handler = HANDLERS.get(name)
    if handler is None:
        return {"ok": False, "error": f"feature {name} is not available"}
    token = CURRENT_REQUESTER.set(ctx.author)
    try:
        raw = await handler(
            guild=ctx.guild,
            requester=ctx.author,
            current_channel=ctx.channel,
            source_message=ctx.message,
            **{k: v for k, v in kwargs.items() if v is not None},
        )
    except Exception as exc:  # never let a feature crash the command
        log.exception("tool %s failed from a command", name)
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    finally:
        CURRENT_REQUESTER.reset(token)
    try:
        data = json.loads(raw) if isinstance(raw, str) else {"ok": True, "result": raw}
    except json.JSONDecodeError:
        return {"ok": True, "result": raw}
    return data if isinstance(data, dict) else {"ok": True, "result": data}


async def reply_result(ctx: commands.Context, data: dict[str, Any], success: str) -> bool:
    """Send ✅ success text, or ❌ with the feature's own error message. Returns ok."""
    if data.get("ok") is False:
        err = str(data.get("error") or data.get("reason") or "that didn't work")
        await ctx.send(f"❌ {err[:1].upper() + err[1:400]}")
        return False
    await ctx.send(success)
    return True
