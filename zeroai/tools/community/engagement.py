"""Sticky pins, watchlist, welcome/modlog, raid lock — not pin_message or remember."""

from __future__ import annotations

import json
from typing import Any

import discord

from zeroai.bot import features
from zeroai.core.config import DISCORD_MAX_CHARS
from zeroai.storage.db import db
from zeroai.tools.common import (
    gather_limited,
    lock_overwrite_bits,
    merge_overwrite,
    parse_bool,
    result_json,
)
from zeroai.tools.perms import bot_member, can_manage_channel, can_moderate, refuse
from zeroai.utils.resolve import resolve_channel, resolve_member

_RAID_CAP = 200
_NONE = frozenset({"none", "null", "clear", "0", "off"})


def _messageable(ch: Any) -> discord.abc.Messageable | None:
    if isinstance(ch, (discord.TextChannel, discord.Thread, discord.VoiceChannel, discord.StageChannel)):
        return ch
    return None


def _display(member: discord.Member) -> str:
    return getattr(member, "display_name", None) or member.name


async def _drop_sticky_message(ch: Any, message_id: int | None) -> None:
    if not message_id:
        return
    fetch = getattr(ch, "fetch_message", None)
    if fetch is None:
        return
    try:
        msg = await fetch(int(message_id))
    except (discord.NotFound, discord.Forbidden, discord.HTTPException, TypeError, ValueError):
        return
    try:
        if getattr(msg, "pinned", False):
            await msg.unpin(reason="ZeroX sticky replace")
    except (discord.Forbidden, discord.HTTPException):
        pass
    guild = getattr(ch, "guild", None)
    me = bot_member(guild) if guild is not None else None
    if me is not None and getattr(msg.author, "id", None) == me.id:
        try:
            await msg.delete()
        except (discord.Forbidden, discord.HTTPException):
            pass


async def pin_sticky(
    guild: discord.Guild,
    content: str | None = None,
    channel: str | None = None,
    repost: bool | str | None = False,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **_: Any,
) -> str:
    """Send + pin a new sticky and replace the previous one. Not pin_message (existing ids)."""
    if requester is None:
        return refuse("internal: missing requester")
    text = (content or "").strip()
    if not text:
        return refuse("sticky content is required")
    if len(text) > DISCORD_MAX_CHARS:
        return refuse(f"content too long (max {DISCORD_MAX_CHARS})")

    ch = resolve_channel(guild, channel, fallback=current_channel)
    target = _messageable(ch)
    if ch is None or target is None:
        return refuse("channel not found / not messageable")
    me = bot_member(guild)
    if me is None:
        return refuse("bot member not available")
    perms = ch.permissions_for(me)  # type: ignore[union-attr]
    if not (perms.send_messages or perms.administrator):
        return refuse("bot lacks Send Messages")
    if not (perms.manage_messages or perms.administrator):
        return refuse("bot lacks Manage Messages")

    prev = await db.a_get_sticky(guild.id, ch.id)

    try:
        msg = await target.send(  # type: ignore[union-attr]
            text,
            allowed_mentions=discord.AllowedMentions(everyone=False, users=True, roles=False),
        )
        await msg.pin(reason=f"ZeroX sticky by {requester}")
    except discord.Forbidden:
        return refuse("bot forbidden from sending or pinning there")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    keep_at_bottom = bool(parse_bool(repost, False))
    await db.a_set_sticky(guild.id, ch.id, text, message_id=msg.id, repost=keep_at_bottom)
    features.invalidate(guild.id)
    if prev and prev.get("message_id"):
        await _drop_sticky_message(target, prev.get("message_id"))
    return result_json(
        True,
        action="pin_sticky",
        channel=getattr(ch, "name", str(ch.id)),
        channel_id=str(ch.id),
        message_id=str(msg.id),
        replaced=bool(prev),
        repost=keep_at_bottom,
    )


async def clear_sticky(
    guild: discord.Guild,
    channel: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **_: Any,
) -> str:
    ch = resolve_channel(guild, channel, fallback=current_channel)
    if ch is None:
        return refuse("channel not found")
    row = await db.a_get_sticky(guild.id, ch.id)
    if row is None:
        return refuse("no sticky in that channel")
    await _drop_sticky_message(_messageable(ch) or ch, row.get("message_id"))
    ok = await db.a_clear_sticky(guild.id, ch.id)
    features.invalidate(guild.id)
    if not ok:
        return refuse("no sticky in that channel")
    return result_json(True, action="clear_sticky", channel=getattr(ch, "name", str(ch.id)))


async def list_stickies(
    guild: discord.Guild,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **_: Any,
) -> str:
    rows = await db.a_list_stickies(guild.id)
    out = []
    for r in rows:
        cid = int(r.get("channel_id") or 0)
        ch = guild.get_channel(cid) or guild.get_thread(cid)
        out.append(
            {
                "channel": getattr(ch, "name", None),
                "channel_id": str(cid),
                "content": str(r.get("content") or "")[:160],
                "message_id": str(r.get("message_id") or ""),
            }
        )
    return result_json(True, action="list_stickies", count=len(out), stickies=out)


async def watch_member(
    guild: discord.Guild,
    member: str | None = None,
    reason: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **_: Any,
) -> str:
    """Moderation watchlist — not remember (freeform notes)."""
    if requester is None:
        return refuse("internal: missing requester")
    target = await resolve_member(guild, member)
    if target is None:
        return refuse("member not found")
    ok, why = can_moderate(guild, requester, target)
    if not ok:
        return refuse(why)
    note = (reason or "watched").strip()[:1000] or "watched"
    await db.a_add_watch(
        guild_id=guild.id,
        member_id=target.id,
        member_name=_display(target),
        reason=note,
        created_by=requester.id,
        created_by_name=_display(requester),
    )
    return result_json(
        True,
        action="watch_member",
        member=str(target),
        member_id=str(target.id),
        reason=note,
    )


async def unwatch_member(
    guild: discord.Guild,
    member: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **_: Any,
) -> str:
    if not member or not str(member).strip():
        return refuse("member is required")
    target = await resolve_member(guild, member)
    if target is not None:
        mid = target.id
        label = str(target)
    else:
        raw = str(member).strip()
        if not raw.isdigit():
            return refuse("member not found")
        mid = int(raw)
        label = raw
    ok = await db.a_remove_watch(guild.id, mid)
    if not ok:
        return refuse("that member is not on the watchlist")
    return result_json(True, action="unwatch_member", member=label, member_id=str(mid))


async def list_watched_members(
    guild: discord.Guild,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **_: Any,
) -> str:
    rows = await db.a_list_watch(guild.id)
    out = [
        {
            "member": r.get("member_name"),
            "member_id": str(r.get("member_id", "")),
            "reason": r.get("reason"),
            "by": r.get("created_by_name"),
            "at": r.get("created_at"),
        }
        for r in rows
    ]
    return result_json(True, action="list_watched_members", count=len(out), watched=out)


async def _store_channel_setting(
    guild: discord.Guild,
    channel: str | None,
    *,
    key: str,
    action: str,
    requester: discord.Member,
    current_channel: discord.abc.GuildChannel | discord.Thread | None,
) -> str:
    if channel is None or not str(channel).strip():
        return refuse("channel is required (or 'none')")
    raw = str(channel).strip()
    if raw.lower() in _NONE:
        await db.a_set_setting(guild.id, key, "", updated_by=requester.id)
        return result_json(True, action=action, channel=None, cleared=True)
    ch = resolve_channel(guild, raw, fallback=current_channel)
    if ch is None or not isinstance(ch, discord.TextChannel):
        return refuse("need a text channel or 'none'")
    me = bot_member(guild)
    if me is None:
        return refuse("bot member not available")
    perms = ch.permissions_for(me)
    if not (perms.send_messages or perms.administrator):
        return refuse("bot lacks Send Messages in that channel")
    await db.a_set_setting(guild.id, key, str(ch.id), updated_by=requester.id)
    return result_json(True, action=action, channel=ch.name, channel_id=str(ch.id))


async def set_modlog_channel(
    guild: discord.Guild,
    channel: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **_: Any,
) -> str:
    if requester is None:
        return refuse("internal: missing requester")
    return await _store_channel_setting(
        guild,
        channel,
        key="modlog_channel_id",
        action="set_modlog_channel",
        requester=requester,
        current_channel=current_channel,
    )


def _channel_name(guild: discord.Guild, raw_id: str | None) -> str | None:
    if not raw_id or not str(raw_id).isdigit():
        return None
    ch = guild.get_channel(int(raw_id))
    return getattr(ch, "name", None)


def welcome_setup(guild_id: int) -> tuple[str | None, str | None]:
    """(channel id, text) of the non-AI `!welcome` setup, read from the main ZeroX database."""
    try:
        from database import get_db

        d = get_db()
        ch = d.get_welcome_channel(guild_id)
        return (str(ch) if ch else None), (d.get_welcome_message(guild_id) if ch else None)
    except Exception:
        return None, None


async def get_community_config(
    guild: discord.Guild,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **_: Any,
) -> str:
    welcome_id, welcome_text = welcome_setup(guild.id)
    modlog_id = await db.a_get_setting(guild.id, "modlog_channel_id")
    raid_mode = await db.a_get_setting(guild.id, "raid_mode") or "off"
    locked_raw = await db.a_get_setting(guild.id, "raid_locked_channels") or "[]"
    try:
        locked = json.loads(locked_raw)
        if not isinstance(locked, list):
            locked = []
    except json.JSONDecodeError:
        locked = []
    return result_json(
        True,
        action="get_community_config",
        welcome_channel_id=welcome_id or None,
        welcome_channel=_channel_name(guild, welcome_id),
        welcome_text=welcome_text,
        welcome_note="Welcome messages are set by Bot Admins with !welcome #channel message ({user} = mention, {server}, {count}); the AI doesn't set them.",
        modlog_channel_id=modlog_id or None,
        modlog_channel=_channel_name(guild, modlog_id),
        raid_mode=raid_mode,
        raid_locked_count=len(locked),
    )


def _send_denied(ch: discord.abc.GuildChannel, guild: discord.Guild) -> bool:
    ow = ch.overwrites_for(guild.default_role)
    return ow.send_messages is False


async def enable_raid_mode(
    guild: discord.Guild,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **_: Any,
) -> str:
    if requester is None:
        return refuse("internal: missing requester")
    me = bot_member(guild)
    if me is None or not (me.guild_permissions.manage_channels or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Channels")
    current = (await db.a_get_setting(guild.id, "raid_mode") or "off").strip().lower()
    if current in {"on", "true", "1"}:
        return refuse("raid mode is already on")

    raid_channels: list[discord.abc.GuildChannel] = list(guild.text_channels)
    forum_cls = getattr(discord, "ForumChannel", None)
    if forum_cls is not None:
        raid_channels.extend(ch for ch in getattr(guild, "forum_channels", ()) or [] if isinstance(ch, forum_cls))
        raid_channels.extend(
            ch
            for ch in guild.channels
            if isinstance(ch, forum_cls) and ch not in raid_channels
        )
    everyone = guild.default_role
    unlocked = [
        ch
        for ch in sorted(set(raid_channels), key=lambda c: (getattr(c, "position", 0), c.id))
        # Skip channels already locked or that @everyone can't even see (staff-only)
        if not _send_denied(ch, guild) and ch.permissions_for(everyone).view_channel
    ]
    truncated = len(unlocked) > _RAID_CAP
    unlocked = unlocked[:_RAID_CAP]

    locked_ids: list[str] = []
    errors: list[str] = []
    jobs = []
    targets = []
    for ch in unlocked:
        ok, why = can_manage_channel(guild, ch)
        if not ok:
            errors.append(f"#{ch.name}: {why}")
            continue
        new_ow = merge_overwrite(ch.overwrites_for(guild.default_role), deny=lock_overwrite_bits(ch))
        jobs.append(ch.set_permissions(guild.default_role, overwrite=new_ow, reason="ZeroX enable_raid_mode"))
        targets.append(ch)
    for ch, res in zip(targets, await gather_limited(jobs)):
        if isinstance(res, Exception):
            errors.append(f"#{ch.name}: {res}")
        else:
            locked_ids.append(str(ch.id))

    if not locked_ids:
        return refuse("could not lock any channels: " + "; ".join(errors[:5] or ["none unlocked / no perms"]))

    await db.a_set_setting(
        guild.id, "raid_locked_channels", json.dumps(locked_ids), updated_by=requester.id
    )
    await db.a_set_setting(guild.id, "raid_mode", "on", updated_by=requester.id)
    return result_json(
        True,
        action="enable_raid_mode",
        locked=len(locked_ids),
        truncated=truncated,
        errors=errors[:8] or None,
    )


async def disable_raid_mode(
    guild: discord.Guild,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **_: Any,
) -> str:
    if requester is None:
        return refuse("internal: missing requester")
    me = bot_member(guild)
    if me is None or not (me.guild_permissions.manage_channels or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Channels")
    current = (await db.a_get_setting(guild.id, "raid_mode") or "off").strip().lower()
    if current not in {"on", "true", "1"}:
        return refuse("raid mode is not on")

    raw = await db.a_get_setting(guild.id, "raid_locked_channels") or "[]"
    try:
        ids = json.loads(raw)
        if not isinstance(ids, list):
            ids = []
    except json.JSONDecodeError:
        ids = []

    unlocked: list[str] = []
    errors: list[str] = []
    jobs = []
    targets = []
    for raw_id in ids:
        try:
            cid = int(raw_id)
        except (TypeError, ValueError):
            continue
        ch = guild.get_channel(cid)
        if ch is None or not isinstance(ch, discord.abc.GuildChannel):
            continue
        new_ow = merge_overwrite(ch.overwrites_for(guild.default_role), reset=lock_overwrite_bits(ch))
        jobs.append(
            ch.set_permissions(
                guild.default_role,
                overwrite=None if new_ow.is_empty() else new_ow,
                reason="ZeroX disable_raid_mode",
            )
        )
        targets.append(ch)
    for ch, res in zip(targets, await gather_limited(jobs)):
        if isinstance(res, Exception):
            errors.append(f"#{ch.name}: {res}")
        else:
            unlocked.append(ch.name)

    await db.a_set_setting(guild.id, "raid_mode", "off", updated_by=requester.id)
    await db.a_set_setting(guild.id, "raid_locked_channels", "[]", updated_by=requester.id)
    return result_json(
        True,
        action="disable_raid_mode",
        unlocked=unlocked,
        errors=errors[:8] or None,
    )
