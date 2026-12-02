"""Forum tags and extra thread membership tools."""

from __future__ import annotations

from typing import Any

import discord

from zeroai.tools.channels.threads import _resolve_thread, _thread_payload
from zeroai.tools.common import parse_bool, result_json
from zeroai.tools.perms import bot_member, can_manage_channel, refuse
from zeroai.utils.resolve import resolve_channel, resolve_member


def _forum(ch: discord.abc.GuildChannel | discord.Thread | None) -> discord.ForumChannel | None:
    if isinstance(ch, discord.ForumChannel):
        return ch
    if isinstance(ch, discord.Thread) and isinstance(ch.parent, discord.ForumChannel):
        return ch.parent
    return None


def _tag_row(t: discord.ForumTag) -> dict[str, Any]:
    return {
        "id": str(t.id),
        "name": t.name,
        "moderated": t.moderated,
        "emoji": str(t.emoji) if t.emoji else None,
    }


async def list_forum_tags(
    guild: discord.Guild,
    channel: str | None = None,
    *,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **_: Any,
) -> str:
    ch = _forum(resolve_channel(guild, channel, fallback=current_channel))
    if ch is None:
        return refuse("forum channel not found")
    tags = [_tag_row(t) for t in (ch.available_tags or [])]
    return result_json(True, action="list_forum_tags", channel=ch.name, count=len(tags), tags=tags)


async def add_forum_tag(
    guild: discord.Guild,
    name: str | None = None,
    channel: str | None = None,
    moderated: bool | str | None = False,
    *,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **_: Any,
) -> str:
    label = (name or "").strip()[:20]
    if not label:
        return refuse("tag name is required (max 20 chars)")
    ch = _forum(resolve_channel(guild, channel, fallback=current_channel))
    if ch is None:
        return refuse("forum channel not found")
    ok, why = can_manage_channel(guild, ch)
    if not ok:
        return refuse(why)
    existing = list(ch.available_tags or [])
    if len(existing) >= 20:
        return refuse("Discord allows at most 20 forum tags")
    if any(t.name.lower() == label.lower() for t in existing):
        return refuse("a tag with that name already exists")
    tag = discord.ForumTag(name=label, moderated=bool(parse_bool(moderated, False)))
    try:
        await ch.edit(available_tags=existing + [tag], reason="ZeroX add_forum_tag")
    except discord.Forbidden:
        return refuse("bot forbidden from editing forum tags")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")
    return result_json(True, action="add_forum_tag", channel=ch.name, name=label)


async def delete_forum_tag(
    guild: discord.Guild,
    tag: str | None = None,
    channel: str | None = None,
    *,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **_: Any,
) -> str:
    if not tag or not str(tag).strip():
        return refuse("tag name or id required")
    ch = _forum(resolve_channel(guild, channel, fallback=current_channel))
    if ch is None:
        return refuse("forum channel not found")
    ok, why = can_manage_channel(guild, ch)
    if not ok:
        return refuse(why)
    raw = str(tag).strip()
    keep: list[discord.ForumTag] = []
    removed = None
    for t in ch.available_tags or []:
        if (raw.isdigit() and str(t.id) == raw) or t.name.lower() == raw.lower():
            removed = t
            continue
        keep.append(t)
    if removed is None:
        return refuse("tag not found")
    try:
        await ch.edit(available_tags=keep, reason="ZeroX delete_forum_tag")
    except discord.Forbidden:
        return refuse("bot forbidden from editing forum tags")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")
    return result_json(True, action="delete_forum_tag", channel=ch.name, **_tag_row(removed))


async def set_forum_post_tags(
    guild: discord.Guild,
    tags: str | list[str] | None = None,
    thread: str | None = None,
    *,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **_: Any,
) -> str:
    t = await _resolve_thread(guild, thread, current_channel)
    if t is None:
        return refuse("forum post/thread not found")
    parent = t.parent if isinstance(t.parent, discord.ForumChannel) else None
    if parent is None:
        return refuse("that thread is not a forum post")
    me = bot_member(guild)
    if me is None:
        return refuse("bot member not available")
    if not (t.permissions_for(me).manage_threads or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Threads")
    if tags is None:
        return refuse("tags required (comma-separated names/ids, or empty string to clear)")
    if isinstance(tags, str):
        names = [p.strip() for p in tags.replace(";", ",").split(",") if p.strip()]
    else:
        names = [str(x).strip() for x in tags if str(x).strip()]
    applied: list[discord.ForumTag] = []
    available = list(parent.available_tags or [])
    for raw in names:
        match = None
        if raw.isdigit():
            match = parent.get_tag(int(raw))
        if match is None:
            needle = raw.lower()
            hits = [x for x in available if x.name.lower() == needle]
            match = hits[0] if hits else None
        if match is None:
            return refuse(f"forum tag not found: {raw}")
        applied.append(match)
    try:
        await t.edit(applied_tags=applied, reason="ZeroX set_forum_post_tags")
    except discord.Forbidden:
        return refuse("bot forbidden from editing that post's tags")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")
    return result_json(
        True,
        action="set_forum_post_tags",
        thread=t.name,
        tags=[_tag_row(x) for x in applied],
    )


async def create_private_thread(
    guild: discord.Guild,
    name: str | None = None,
    channel: str | None = None,
    auto_archive_minutes: int | str | None = 1440,
    *,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    if not name or not str(name).strip():
        return refuse("thread name is required")
    ch = resolve_channel(guild, channel, fallback=current_channel)
    if not isinstance(ch, discord.TextChannel):
        return refuse("private threads start in a text channel")
    me = bot_member(guild)
    if me is None:
        return refuse("bot member not available")
    perms = ch.permissions_for(me)
    if not (perms.create_private_threads or perms.administrator):
        return refuse("bot lacks Create Private Threads")
    try:
        archive = int(auto_archive_minutes or 1440)
    except (TypeError, ValueError):
        archive = 1440
    if archive not in (60, 1440, 4320, 10080):
        archive = 1440
    try:
        thread = await ch.create_thread(
            name=str(name).strip()[:100],
            auto_archive_duration=archive,
            type=discord.ChannelType.private_thread,
        )
    except discord.Forbidden:
        return refuse("bot forbidden from creating private threads")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")
    return result_json(True, action="create_private_thread", **_thread_payload(thread))


async def add_thread_member(
    guild: discord.Guild,
    member: str | None = None,
    thread: str | None = None,
    *,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **_: Any,
) -> str:
    t = await _resolve_thread(guild, thread, current_channel)
    if t is None:
        return refuse("thread not found")
    target = await resolve_member(guild, member)
    if target is None:
        return refuse("member not found")
    me = bot_member(guild)
    if me is None:
        return refuse("bot member not available")
    if not (t.permissions_for(me).manage_threads or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Threads")
    try:
        await t.add_user(target)
    except discord.Forbidden:
        return refuse("bot forbidden from adding that member")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")
    return result_json(True, action="add_thread_member", thread=t.name, member=str(target))


async def remove_thread_member(
    guild: discord.Guild,
    member: str | None = None,
    thread: str | None = None,
    *,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **_: Any,
) -> str:
    t = await _resolve_thread(guild, thread, current_channel)
    if t is None:
        return refuse("thread not found")
    target = await resolve_member(guild, member)
    if target is None:
        return refuse("member not found")
    me = bot_member(guild)
    if me is None:
        return refuse("bot member not available")
    if not (t.permissions_for(me).manage_threads or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Threads")
    try:
        await t.remove_user(target)
    except discord.Forbidden:
        return refuse("bot forbidden from removing that member")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")
    return result_json(True, action="remove_thread_member", thread=t.name, member=str(target))
