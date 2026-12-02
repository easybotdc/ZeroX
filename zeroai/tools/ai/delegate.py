"""delegate_tasks tool: hand 2–4 independent jobs to parallel subagents (see zeroai/ai/subagents.py)."""

from __future__ import annotations

from typing import Any

import discord

from zeroai.tools.common import result_json


async def delegate_tasks(
    guild: discord.Guild,
    requester: discord.Member,
    current_channel: Any = None,
    source_message: Any = None,
    tasks: Any = None,
    **_: Any,
) -> str:
    from zeroai.ai.subagents import run_subagents

    out = await run_subagents(
        tasks, guild=guild, requester=requester, current_channel=current_channel, source_message=source_message
    )
    if not out.get("ok"):
        return result_json(False, error=out.get("error") or "delegation failed")
    return result_json(True, action="delegate_tasks", results=out["results"])
