"""Timed reminders stored in SQLite. Fired by a background loop — no LLM."""

from __future__ import annotations

import logging
import time
from typing import Any

import discord

from zeroai.storage.db import db
from zeroai.tools.common import result_json
from zeroai.tools.perms import refuse
from zeroai.utils.resolve import parse_duration_seconds, resolve_channel

log = logging.getLogger("zeroai.reminders")

_MAX_PENDING = 40
# Retry transient failures, but never forever
_GIVE_UP_AFTER = 3 * 86400


async def create_reminder(
    guild: discord.Guild,
    content: str | None = None,
    in_: str | int | None = None,
    when: str | None = None,
    channel: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **kwargs: Any,
) -> str:
    if requester is None:
        return refuse("internal: missing requester")
    text = (content or "").strip()
    if not text:
        return refuse("reminder content is required")

    delay_raw = in_ if in_ is not None else (when or kwargs.get("in") or kwargs.get("delay"))
    seconds = parse_duration_seconds(delay_raw)
    if seconds is None or seconds <= 0:
        return refuse("need when/in like 10m, 2h, 1d, 1w")
    if seconds > 30 * 86400:
        return refuse("max reminder is 30 days")

    pending = await db.a_count_pending_reminders(guild.id)
    if pending >= _MAX_PENDING:
        return refuse(f"this server already has {_MAX_PENDING} pending reminders")

    ch = resolve_channel(guild, channel, fallback=current_channel)
    if ch is None:
        return refuse("channel not found")
    if not hasattr(ch, "send"):
        return refuse("reminders need a text/thread/voice channel, not a category")
    due_at = time.time() + seconds
    rid = await db.a_add_reminder(
        guild_id=guild.id,
        channel_id=ch.id,
        created_by=requester.id,
        created_by_name=getattr(requester, "display_name", None) or requester.name,
        content=text,
        due_at=due_at,
    )
    return result_json(
        True,
        action="create_reminder",
        reminder_id=rid,
        content=text[:200],
        due_in_seconds=seconds,
        channel=getattr(ch, "name", str(ch.id)),
    )


async def list_reminders(guild: discord.Guild, **_: Any) -> str:
    rows = await db.a_list_reminders(guild.id, include_fired=False, limit=30)
    now = time.time()
    out = []
    for r in rows:
        out.append(
            {
                "id": r["id"],
                "content": r["content"][:160],
                "by": r["created_by_name"],
                "channel_id": str(r["channel_id"]),
                "due_in_seconds": max(0, int(r["due_at"] - now)),
            }
        )
    return result_json(True, action="list_reminders", count=len(out), reminders=out)


async def cancel_reminder(
    guild: discord.Guild,
    reminder_id: int | str | None = None,
    **_: Any,
) -> str:
    if reminder_id is None:
        return refuse("reminder_id is required")
    try:
        rid = int(reminder_id)
    except (TypeError, ValueError):
        return refuse("reminder_id must be an integer")
    ok = await db.a_cancel_reminder(guild.id, rid)
    if not ok:
        return refuse(f"no pending reminder #{rid}")
    return result_json(True, action="cancel_reminder", reminder_id=rid)


async def fire_due_reminders(bot: discord.Client) -> int:
    rows = await db.a_due_reminders(time.time(), limit=20)
    fired = 0
    for row in rows:
        marked = await db.a_mark_reminder_fired(row["id"])
        if not marked:
            continue
        guild = bot.get_guild(int(row["guild_id"]))
        if guild is None:
            # Guild unavailable (outage) → retry; bot removed for days → drop it
            if time.time() - float(row["due_at"]) < _GIVE_UP_AFTER:
                await db.a_unmark_reminder_fired(row["id"])
            continue
        ch = guild.get_channel(int(row["channel_id"])) or guild.get_thread(int(row["channel_id"]))
        if ch is None or not hasattr(ch, "send"):
            # Channel gone — don't retry forever
            continue
        who = int(row["created_by"])
        text = f"⏰ reminder for <@{who}>: {row['content']}"[:2000]
        try:
            await ch.send(  # type: ignore[union-attr]
                text,
                allowed_mentions=discord.AllowedMentions(everyone=False, users=True, roles=False),
            )
            fired += 1
        except discord.Forbidden:
            log.warning("no permission to send reminder %s in guild %s — dropping", row["id"], row["guild_id"])
        except discord.HTTPException:
            log.warning("failed to send reminder %s in guild %s", row["id"], row["guild_id"])
            if time.time() - float(row["due_at"]) < _GIVE_UP_AFTER:
                await db.a_unmark_reminder_fired(row["id"])
    return fired
