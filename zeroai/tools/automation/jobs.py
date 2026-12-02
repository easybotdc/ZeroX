"""Schedule a ZeroX tool to run later. Distinct from create_reminder (which only pings)."""

from __future__ import annotations

import json
import logging
import time
from typing import Any

import discord

from zeroai.storage.db import db
from zeroai.tools.common import result_json
from zeroai.tools.perms import refuse
from zeroai.utils.resolve import parse_duration_seconds, resolve_channel

log = logging.getLogger("zeroai.jobs")

_MAX_PENDING = 30
_MAX_DELAY = 30 * 86400
_GIVE_UP_AFTER = 3 * 86400
_BLOCKED = frozenset(
    {
        "create_slash_command",
        "edit_slash_command",
        "delete_slash_command",
        "list_slash_commands",
        "create_macro",
        "run_macro",
        "delete_macro",
        "list_macros",
        "schedule_tool",
        "load_tools",
        "list_tools",
    }
)


def _encode_arguments(raw: Any) -> tuple[str | None, str | None]:
    if raw is None or raw == "":
        return "{}", None
    if isinstance(raw, dict):
        try:
            return json.dumps(raw, ensure_ascii=False, default=str, separators=(",", ":")), None
        except (TypeError, ValueError):
            return None, "arguments could not be encoded"
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return None, "arguments must be a JSON object"
        if not isinstance(data, dict):
            return None, "arguments must be a JSON object"
        return json.dumps(data, ensure_ascii=False, default=str, separators=(",", ":")), None
    return None, "arguments must be an object or JSON string"


def _job_row(r: dict[str, Any], now: float) -> dict[str, Any]:
    args_preview = r.get("arguments_json") or "{}"
    if len(str(args_preview)) > 160:
        args_preview = str(args_preview)[:157] + "..."
    return {
        "id": r.get("id"),
        "tool": r.get("tool"),
        "arguments": args_preview,
        "by": r.get("created_by_name"),
        "channel_id": str(r.get("channel_id", "")),
        "due_in_seconds": max(0, int(float(r.get("due_at") or 0) - now)),
    }


async def schedule_tool(
    guild: discord.Guild,
    tool: str | None = None,
    delay: str | int | None = None,
    in_: str | int | None = None,
    when: str | None = None,
    arguments: str | dict[str, Any] | None = None,
    channel: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **kwargs: Any,
) -> str:
    """Queue one existing tool. Not a reminder ping — the named tool actually runs later."""
    if requester is None:
        return refuse("internal: missing requester")

    name = str(tool or "").strip().lower()
    if not name:
        return refuse("tool is required")
    if name in _BLOCKED:
        return refuse(f"can't schedule {name}")

    from zeroai.tools.registry.dispatch import HANDLERS

    if name not in HANDLERS:
        return refuse(f"unknown tool: {name}")

    delay_raw = delay if delay is not None else (in_ if in_ is not None else (when or kwargs.get("in")))
    seconds = parse_duration_seconds(delay_raw)
    if seconds is None or seconds <= 0:
        return refuse("need delay/in/when like 10m, 2h, 1d")
    if seconds > _MAX_DELAY:
        return refuse("max delay is 30 days")

    pending = await db.a_count_pending_jobs(guild.id)
    if pending >= _MAX_PENDING:
        return refuse(f"this server already has {_MAX_PENDING} pending scheduled tools")

    args_json, err = _encode_arguments(arguments)
    if err or args_json is None:
        return refuse(err or "invalid arguments")

    ch = resolve_channel(guild, channel, fallback=current_channel)
    if ch is None:
        return refuse("channel not found")
    if not isinstance(ch, (discord.abc.GuildChannel, discord.Thread)):
        return refuse("channel not found")

    due_at = time.time() + seconds
    jid = await db.a_add_job(
        guild_id=guild.id,
        channel_id=ch.id,
        created_by=requester.id,
        created_by_name=getattr(requester, "display_name", None) or requester.name,
        due_at=due_at,
        tool=name,
        arguments_json=args_json,
    )
    return result_json(
        True,
        action="schedule_tool",
        job_id=jid,
        tool=name,
        due_in_seconds=seconds,
        channel=getattr(ch, "name", str(ch.id)),
    )


async def list_scheduled_tools(
    guild: discord.Guild,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **_: Any,
) -> str:
    rows = await db.a_list_jobs(guild.id)
    now = time.time()
    out = [_job_row(r, now) for r in rows]
    return result_json(True, action="list_scheduled_tools", count=len(out), jobs=out)


async def cancel_scheduled_tool(
    guild: discord.Guild,
    job_id: int | str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **_: Any,
) -> str:
    if job_id is None:
        return refuse("job_id is required")
    try:
        jid = int(job_id)
    except (TypeError, ValueError):
        return refuse("job_id must be an integer")
    ok = await db.a_cancel_job(guild.id, jid)
    if not ok:
        return refuse(f"no pending scheduled tool #{jid}")
    return result_json(True, action="cancel_scheduled_tool", job_id=jid)


async def execute_due_jobs(bot: discord.Client) -> int:
    """Claim due jobs and run them once. Results are posted back in the job's channel."""
    from zeroai.tools.registry.dispatch import run_tool

    rows = await db.a_due_jobs(time.time())
    ran = 0
    for row in rows:
        marked = await db.a_mark_job_fired(row["id"])
        if not marked:
            continue
        guild = bot.get_guild(int(row["guild_id"]))
        if guild is None:
            # Guild outage → retry later; bot removed for days → drop
            if time.time() - float(row["due_at"]) < _GIVE_UP_AFTER:
                await db.a_unmark_job_fired(row["id"])
            continue
        requester = guild.get_member(int(row["created_by"]))
        if requester is None:
            try:
                requester = await guild.fetch_member(int(row["created_by"]))
            except (discord.NotFound, discord.HTTPException):
                requester = None
        ch_id = int(row["channel_id"])
        ch = guild.get_channel(ch_id) or guild.get_thread(ch_id)
        if requester is None:
            log.warning("scheduled job %s skipped — requester left guild %s", row["id"], row["guild_id"])
            await _report(ch, f"⏱️ scheduled `{row['tool']}` (#{row['id']}) skipped — whoever scheduled it left")
            continue
        try:
            result = await run_tool(
                str(row["tool"]),
                row.get("arguments_json") or "{}",
                guild=guild,
                requester=requester,
                current_channel=ch,
            )
            ran += 1
        except Exception as exc:
            # Never re-queue: a job that crashes would otherwise retry every poll forever
            log.exception("scheduled job %s crashed", row["id"])
            result = json.dumps({"ok": False, "error": str(exc)})
        await _report(ch, _job_summary(row, result))
    return ran


def _job_summary(row: dict[str, Any], result: str) -> str:
    try:
        data = json.loads(result)
    except (TypeError, ValueError):
        data = {}
    if isinstance(data, dict) and data.get("ok") is False:
        return f"⏱️ scheduled `{row['tool']}` (#{row['id']}) failed: {str(data.get('error') or '?')[:300]}"
    return f"⏱️ scheduled `{row['tool']}` (#{row['id']}) done"


async def _report(ch: Any, text: str) -> None:
    if ch is None or not hasattr(ch, "send"):
        return
    try:
        await ch.send(text[:2000], allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException:
        pass


async def schedule_message(
    guild: discord.Guild,
    content: str | None = None,
    channel: str | None = None,
    at: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **kwargs: Any,
) -> str:
    """Post a message later. at: delay (2h), UTC clock time (18:30), or ISO date-time."""
    from zeroai.tools.community.scheduling import _parse_start

    if requester is None:
        return refuse("internal: missing requester")
    text = (content or "").strip()
    if not text or len(text) > 2000:
        return refuse("content is required (max 2000 chars)")
    when = _parse_start(str(at or kwargs.get("in") or kwargs.get("when") or ""))
    if when is None:
        return refuse("at must be a delay like 2h, a UTC time like 18:30, or an ISO date-time in the future")
    if when - time.time() > _MAX_DELAY:
        return refuse("max 30 days ahead")
    ch = resolve_channel(guild, channel, fallback=current_channel)
    if ch is None or not hasattr(ch, "send"):
        return refuse("channel not found / not messageable")
    if await db.a_count_pending_jobs(guild.id) >= _MAX_PENDING:
        return refuse(f"this server already has {_MAX_PENDING} pending scheduled items")
    jid = await db.a_add_job(
        guild_id=guild.id,
        channel_id=ch.id,
        created_by=requester.id,
        created_by_name=getattr(requester, "display_name", None) or requester.name,
        due_at=when,
        tool="send_message",
        arguments_json=json.dumps({"content": text, "channel": str(ch.id)}),
    )
    return result_json(True, action="schedule_message", job_id=jid, channel=getattr(ch, "name", ""), posts_at=f"<t:{int(when)}:F>")
