"""Discord native polls via py-cord Poll API — not a send_message wrapper."""

from __future__ import annotations

import json
from typing import Any

import discord

from zeroai.tools.common import (
    fetch_target_message,
    messageable,
    parse_bool,
    result_json,
)
from zeroai.tools.perms import bot_member, refuse
from zeroai.utils.resolve import resolve_channel

_MIN_ANSWERS = 2
_MAX_ANSWERS = 10
_MAX_ANSWER_LEN = 55
_MAX_QUESTION_LEN = 300
_MIN_HOURS = 1
_MAX_HOURS = 768  # Discord Poll duration cap: 32 days








def _can_send_poll(perms: discord.Permissions) -> bool:
    """Send Polls when the bit exists on this py-cord build; otherwise Send Messages."""
    if getattr(perms, "administrator", False):
        return True
    if hasattr(perms, "send_polls"):
        return bool(perms.send_polls)
    return bool(getattr(perms, "send_messages", False))


def _split_answers(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        text = raw.strip()
        if text.startswith("["):
            try:
                parsed = json.loads(text)
            except (json.JSONDecodeError, TypeError):
                parsed = None
            if isinstance(parsed, list):
                raw = parsed
            else:
                raw = [p.strip() for p in text.replace(";", ",").split(",") if p.strip()]
        else:
            raw = [p.strip() for p in text.replace(";", ",").split(",") if p.strip()]
    if isinstance(raw, (list, tuple)):
        out: list[str] = []
        seen: set[str] = set()
        for item in raw:
            label = str(item).strip()
            if not label:
                continue
            key = label.casefold()
            if key in seen:
                continue
            seen.add(key)
            out.append(label)
        return out
    label = str(raw).strip()
    return [label] if label else []





def _poll_hours(raw: Any) -> tuple[int | None, str | None]:
    if raw is None or raw == "":
        return 24, None
    try:
        hours = int(float(str(raw).strip()))
    except (TypeError, ValueError):
        return None, "duration_hours must be a number of hours"
    if hours < _MIN_HOURS or hours > _MAX_HOURS:
        return None, f"duration_hours must be {_MIN_HOURS}–{_MAX_HOURS} (Discord max 32 days)"
    return hours, None


async def create_poll(
    guild: discord.Guild,
    question: str | None = None,
    answers: str | list[str] | None = None,
    duration_hours: int | str | None = 24,
    allow_multiselect: bool | str | None = False,
    channel: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    """Post a native Discord poll (discord.Poll), not a regular text message."""
    if requester is None:
        return refuse("internal: missing requester")

    q = (question or "").strip()
    if not q:
        return refuse("question is required")
    if len(q) > _MAX_QUESTION_LEN:
        return refuse(f"question too long (max {_MAX_QUESTION_LEN})")

    labels = _split_answers(answers)
    if len(labels) < _MIN_ANSWERS:
        return refuse(f"need at least {_MIN_ANSWERS} answers (comma-separated or a list)")
    if len(labels) > _MAX_ANSWERS:
        return refuse(f"max {_MAX_ANSWERS} answers")
    too_long = [a for a in labels if len(a) > _MAX_ANSWER_LEN]
    if too_long:
        return refuse(f"each answer max {_MAX_ANSWER_LEN} characters")

    hours, herr = _poll_hours(duration_hours)
    if herr or hours is None:
        return refuse(herr or "invalid duration_hours")

    multi = parse_bool(allow_multiselect, default=False) or False

    ch = resolve_channel(guild, channel, fallback=current_channel)
    target = messageable(ch)
    if target is None:
        return refuse("channel not found / not messageable")

    me = bot_member(guild)
    if me is None:
        return refuse("bot member not available")
    perms = ch.permissions_for(me)  # type: ignore[union-attr]
    if not _can_send_poll(perms):
        return refuse("bot lacks Send Polls (or Send Messages) in that channel")

    poll = discord.Poll(q, duration=hours, allow_multiselect=multi)
    for label in labels:
        poll.add_answer(text=label)

    try:
        msg = await target.send(  # type: ignore[union-attr]
            poll=poll,
            allowed_mentions=discord.AllowedMentions(everyone=False, users=False, roles=False),
        )
    except discord.Forbidden:
        return refuse("bot forbidden from sending a poll there")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    return result_json(
        True,
        action="create_poll",
        message_id=str(msg.id),
        channel_id=str(msg.channel.id),
        jump_url=msg.jump_url,
        question=q,
        answers=labels,
        duration_hours=hours,
        allow_multiselect=multi,
    )


async def close_poll(
    guild: discord.Guild,
    message_id: str | int | None = None,
    channel: str | None = None,
    use_replied_message: bool | str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    source_message: discord.Message | None = None,
    **_: Any,
) -> str:
    """End a native poll early via Message.end_poll()."""
    if requester is None:
        return refuse("internal: missing requester")

    msg, err = await fetch_target_message(
        guild,
        message_id=message_id,
        channel=channel,
        current_channel=current_channel,
        source_message=source_message,
        use_replied_message=parse_bool(use_replied_message, default=False),
    )
    if err:
        return err
    assert msg is not None

    poll = getattr(msg, "poll", None)
    if poll is None:
        return refuse("that message has no Discord poll")
    ended = poll.has_ended() if hasattr(poll, "has_ended") else None
    if ended is True:
        return refuse("that poll has already ended")

    try:
        updated = await msg.end_poll()
    except discord.Forbidden:
        return refuse("bot forbidden from ending that poll (must be the poll owner)")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    return result_json(
        True,
        action="close_poll",
        message_id=str(updated.id if updated else msg.id),
        channel_id=str(msg.channel.id),
        jump_url=getattr(updated, "jump_url", None) or msg.jump_url,
    )


async def get_poll_results(
    guild: discord.Guild,
    message_id: str | int | None = None,
    channel: str | None = None,
    use_replied_message: bool | str | None = None,
    *,
    current_channel: discord.abc.GuildChannel | None = None,
    source_message: discord.Message | None = None,
    **_: Any,
) -> str:
    """Vote counts for a native poll or a reaction poll (quick_poll / suggestions)."""
    msg, err = await fetch_target_message(
        guild, message_id=message_id, channel=channel, current_channel=current_channel,
        source_message=source_message, use_replied_message=use_replied_message,
    )
    if err:
        return err
    assert msg is not None
    poll = getattr(msg, "poll", None)
    if poll is not None:
        rows = [{"answer": getattr(a, "text", str(a)), "votes": int(getattr(a, "count", 0) or 0)} for a in poll.answers]
        total = sum(r["votes"] for r in rows)
        return result_json(
            True, action="get_poll_results", kind="native", question=getattr(poll.question, "text", str(poll.question)),
            total_votes=total, results=rows, ended=bool(poll.has_ended()) if hasattr(poll, "has_ended") else None,
        )
    rows = [{"option": str(r.emoji), "votes": max(0, r.count - (1 if r.me else 0))} for r in msg.reactions]
    if not rows:
        return refuse("that message has no poll or reactions")
    rows.sort(key=lambda r: -r["votes"])
    return result_json(True, action="get_poll_results", kind="reactions", total_votes=sum(r["votes"] for r in rows), results=rows)
