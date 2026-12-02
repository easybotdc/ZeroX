"""Recurring announcements and birthday celebration tools."""

from __future__ import annotations

import datetime
import logging
import time
from typing import Any

import discord

from zeroai.storage.db import db
from zeroai.tools.common import result_json
from zeroai.tools.perms import refuse
from zeroai.utils.resolve import (
    parse_duration_seconds,
    resolve_channel,
    resolve_member,
)

log = logging.getLogger("zeroai.tools.community.scheduling")

_MIN_INTERVAL = 300  # 5 minutes minimum recurring interval
_MAX_INTERVAL = 365 * 86400


async def create_recurring_announcement(
    guild: discord.Guild,
    channel: str | None = None,
    content: str | None = None,
    interval: str | int | None = None,
    start: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **_: Any,
) -> str:
    """Schedule a recurring message every interval (e.g. 6h, 1d, 7d).

    `start` sets the first post: a delay ("2h"), a UTC clock time ("09:00"), or ISO time
    ("2026-10-19T09:00"). With interval=7d and a Monday start that's "every Monday 9am".
    """
    if requester is None:
        return refuse("internal: missing requester")

    text = (content or "").strip()
    if not text:
        return refuse("content is required for recurring announcements")

    ch = resolve_channel(guild, channel, fallback=current_channel)
    if not isinstance(ch, (discord.TextChannel, discord.Thread, discord.VoiceChannel)):
        return refuse("channel not found or not messageable")

    seconds = parse_duration_seconds(interval)
    if seconds is None or seconds < _MIN_INTERVAL:
        return refuse("interval must be at least 5m (e.g. 1h, 12h, 1d)")
    if seconds > _MAX_INTERVAL:
        return refuse("interval cannot exceed 365 days")

    count = await db.a_count_recurring(guild.id)
    if count >= 20:
        return refuse("maximum 20 active recurring announcements per server")

    if start is not None and str(start).strip():
        first = _parse_start(str(start))
        if first is None:
            return refuse("start must be a delay like 2h, a UTC time like 09:00, or an ISO date-time")
        next_due = first
    else:
        next_due = time.time() + seconds
    pid = await db.a_add_recurring(
        guild_id=guild.id,
        channel_id=ch.id,
        content=text,
        interval_seconds=seconds,
        next_due=next_due,
        created_by=requester.id,
        created_by_name=getattr(requester, "display_name", None) or requester.name,
    )

    return result_json(
        True,
        action="create_recurring_announcement",
        id=pid,
        channel=ch.name,
        interval_seconds=seconds,
        next_due_in_seconds=int(next_due - time.time()),
        first_post=f"<t:{int(next_due)}:F>",
        content_preview=text[:100] + ("..." if len(text) > 100 else ""),
    )


async def list_recurring_announcements(
    guild: discord.Guild,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """List all active recurring announcements in this server."""
    if requester is None:
        return refuse("internal: missing requester")

    posts = await db.a_list_recurring(guild.id)
    now = time.time()
    out = []
    for p in posts:
        ch = guild.get_channel(p["channel_id"]) or guild.get_thread(p["channel_id"])
        ch_name = ch.name if ch else str(p["channel_id"])
        due_in = max(0, int(p["next_due"] - now))
        out.append({
            "id": p["id"],
            "channel": ch_name,
            "interval_seconds": p["interval_seconds"],
            "next_due_in_seconds": due_in,
            "runs": p["runs"],
            "content": p["content"][:120],
        })

    return result_json(
        True,
        action="list_recurring_announcements",
        count=len(out),
        announcements=out,
    )


async def cancel_recurring_announcement(
    guild: discord.Guild,
    id: int | str | None = None,
    post_id: int | str | None = None,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Cancel and stop a recurring announcement."""
    if requester is None:
        return refuse("internal: missing requester")

    target_id = id if id is not None else post_id
    if target_id is None:
        return refuse("id of the recurring announcement is required")

    try:
        pid = int(target_id)
    except (TypeError, ValueError):
        return refuse("id must be an integer")

    ok = await db.a_cancel_recurring(guild.id, pid)
    if not ok:
        return refuse(f"recurring announcement #{pid} not found or already inactive")

    return result_json(True, action="cancel_recurring_announcement", id=pid)


def _parse_start(raw: str) -> float | None:
    """'2h' → now+2h · '09:00' → next 09:00 UTC · ISO → that moment (UTC if naive)."""
    text = raw.strip()
    secs = parse_duration_seconds(text)
    if secs is not None and secs > 0 and not text.count(":"):
        return time.time() + secs
    now = datetime.datetime.now(datetime.timezone.utc)
    if len(text) <= 5 and ":" in text:
        try:
            hh, mm = (int(x) for x in text.split(":", 1))
            when = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        except ValueError:
            return None
        if when <= now:
            when += datetime.timedelta(days=1)
        return when.timestamp()
    try:
        dt = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.timestamp() if dt > now else None


# --- Birthdays ---


async def set_birthday(
    guild: discord.Guild,
    member: str | None = None,
    month: int | str | None = None,
    day: int | str | None = None,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Record a member's birthday (month and day)."""
    if requester is None:
        return refuse("internal: missing requester")

    target = await resolve_member(guild, member, fallback=requester)
    if target is None:
        return refuse("member not found")

    try:
        m = int(month)  # type: ignore[arg-type]
        d = int(day)    # type: ignore[arg-type]
        if not (1 <= m <= 12 and 1 <= d <= 31):
            return refuse("invalid month (1-12) or day (1-31)")
        # Test valid date in a leap year
        datetime.date(2024, m, d)
    except (TypeError, ValueError):
        return refuse("month must be 1-12 and day must be 1-31 (e.g. month=5, day=21)")

    name = getattr(target, "display_name", None) or target.name
    await db.a_set_birthday(guild.id, target.id, name, m, d)

    month_name = datetime.date(2024, m, 1).strftime("%B")
    return result_json(
        True,
        action="set_birthday",
        member=name,
        month=m,
        day=d,
        formatted=f"{month_name} {d}",
    )


async def remove_birthday(
    guild: discord.Guild,
    member: str | None = None,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Remove a member's stored birthday."""
    if requester is None:
        return refuse("internal: missing requester")

    target = await resolve_member(guild, member, fallback=requester)
    if target is None:
        return refuse("member not found")

    ok = await db.a_remove_birthday(guild.id, target.id)
    if not ok:
        return refuse(f"no birthday on file for {target.display_name}")

    return result_json(True, action="remove_birthday", member=target.display_name)


async def list_birthdays(
    guild: discord.Guild,
    month: int | str | None = None,
    **_: Any,
) -> str:
    """List birthdays for this month or the entire year."""
    m_int = None
    if month is not None:
        try:
            m_int = int(month)
            if not (1 <= m_int <= 12):
                m_int = None
        except (ValueError, TypeError):
            m_int = None

    rows = await db.a_list_birthdays(guild.id, month=m_int)
    out = []
    for r in rows:
        m_name = datetime.date(2024, r["month"], 1).strftime("%B")
        out.append({
            "member_id": str(r["user_id"]),
            "member_name": r["user_name"],
            "birthday": f"{m_name} {r['day']}",
            "month": r["month"],
            "day": r["day"],
        })

    return result_json(True, action="list_birthdays", count=len(out), birthdays=out)


async def set_birthday_channel(
    guild: discord.Guild,
    channel: str | None = None,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Set the channel where daily birthday greetings will be posted (or 'none' to disable)."""
    if requester is None:
        return refuse("internal: missing requester")

    if not channel or channel.strip().lower() in {"none", "disable", "off"}:
        await db.a_delete_setting(guild.id, "birthday_channel_id")
        return result_json(True, action="set_birthday_channel", status="disabled")

    ch = resolve_channel(guild, channel)
    if not isinstance(ch, (discord.TextChannel, discord.Thread)):
        return refuse("birthday channel must be a text channel or thread")

    await db.a_set_setting(guild.id, "birthday_channel_id", str(ch.id), updated_by=requester.id)
    return result_json(True, action="set_birthday_channel", channel=ch.name)


# --- Background loops ---


async def fire_due_recurring(bot: discord.Client) -> int:
    """Fire any due recurring announcements."""
    now = time.time()
    rows = await db.a_due_recurring(now, limit=20)
    fired = 0
    for r in rows:
        guild = bot.get_guild(r["guild_id"])
        if guild is None:
            continue
        ch = guild.get_channel(r["channel_id"]) or guild.get_thread(r["channel_id"])
        if ch is None or not hasattr(ch, "send"):
            log.warning("recurring post %s channel missing, deactivating", r["id"])
            await db.a_deactivate_recurring(r["id"])
            continue
        interval = int(r["interval_seconds"])
        next_due = float(r["next_due"]) + interval
        if next_due <= now:
            # Bot was offline for a while: skip the missed slots instead of spamming them
            missed = int((now - next_due) // interval) + 1
            next_due += missed * interval
        try:
            await ch.send(  # type: ignore[union-attr]
                r["content"],
                allowed_mentions=discord.AllowedMentions(everyone=True, users=True, roles=True),
            )
            fired += 1
        except discord.Forbidden:
            log.warning("recurring post %s: no permission in channel — deactivating", r["id"])
            await db.a_deactivate_recurring(r["id"])
            continue
        except discord.HTTPException as exc:
            log.warning("failed to post recurring announcement %s: %s", r["id"], exc)
        await db.a_advance_recurring(r["id"], next_due)
    return fired


_last_birthday_check: str = ""


async def fire_due_birthdays(bot: discord.Client) -> int:
    """Announce today's birthdays once per day per server (UTC).

    The last announced date is stored per guild in SQLite, so restarting the bot on the
    same day doesn't post the birthday message twice. Feb 29 birthdays are celebrated on
    Feb 28 in non-leap years.
    """
    global _last_birthday_check
    now_dt = datetime.datetime.now(datetime.timezone.utc)
    today = now_dt.strftime("%Y-%m-%d")
    if _last_birthday_check == today:
        return 0

    month, day = now_dt.month, now_dt.day
    leap = month == 2 and day == 28 and not _is_leap(now_dt.year)

    announced = 0
    for gid in await db.a_guilds_with_birthdays():
        guild = bot.get_guild(gid)
        if guild is None:
            continue
        if await db.a_get_setting(gid, "birthday_last_announced") == today:
            continue
        ch_id_str = await db.a_get_setting(gid, "birthday_channel_id")
        if not ch_id_str or not str(ch_id_str).isdigit():
            continue
        ch = guild.get_channel(int(ch_id_str)) or guild.get_thread(int(ch_id_str))
        if not ch or not hasattr(ch, "send"):
            continue

        b_rows = await db.a_birthdays_on(gid, month, day)
        if leap:
            b_rows += await db.a_birthdays_on(gid, 2, 29)
        # Only celebrate people still in the server
        b_rows = [r for r in b_rows if guild.get_member(int(r["user_id"])) is not None]
        await db.a_set_setting(gid, "birthday_last_announced", today)
        if not b_rows:
            continue

        mentions = [f"<@{r['user_id']}>" for r in b_rows]
        msg = f"🎂 Happy Birthday to {', '.join(mentions)}! Hope you have an awesome day! 🎉"
        try:
            await ch.send(  # type: ignore[union-attr]
                msg[:2000],
                allowed_mentions=discord.AllowedMentions(everyone=False, users=True, roles=False),
            )
            announced += len(b_rows)
        except discord.HTTPException as exc:
            log.warning("failed to send birthday message in guild %s: %s", gid, exc)

    _last_birthday_check = today
    return announced


def _is_leap(year: int) -> bool:
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)
