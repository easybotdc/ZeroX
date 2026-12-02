"""Starboard settings only. Parent handles on_raw_reaction_add."""

from __future__ import annotations

import re
from typing import Any

import discord

from zeroai.storage.db import db
from zeroai.tools.common import result_json
from zeroai.tools.perms import bot_member, refuse
from zeroai.utils.resolve import resolve_channel

_CH = "starboard_channel_id"
_EMOJI = "starboard_emoji"
_MIN = "starboard_min"
_DEFAULT_EMOJI = "⭐"
_CUSTOM_RE = re.compile(r"^<a?:(?P<name>\w+):(?P<id>\d+)>$")


def _star_emoji(guild: discord.Guild, raw: str | None) -> tuple[str | None, str | None]:
    """Return (storage_key, error). Never downloads emoji images."""
    if raw is None or not str(raw).strip():
        return _DEFAULT_EMOJI, None
    text = str(raw).strip()
    if "://" in text or text.lower().startswith("http"):
        return None, "never download emoji images — pass unicode or a custom emoji name/id"

    custom = _CUSTOM_RE.match(text)
    if custom:
        eid = int(custom.group("id"))
        em = guild.get_emoji(eid)
        name = em.name if em is not None else custom.group("name")
        return f"{name}:{eid}", None

    if text.isdigit():
        em = guild.get_emoji(int(text))
        if em is None:
            return None, "custom emoji id not found in this server"
        return f"{em.name}:{em.id}", None

    name = text.strip(":").lower()
    matches = [e for e in guild.emojis if e.name.lower() == name]
    if len(matches) == 1:
        e = matches[0]
        return f"{e.name}:{e.id}", None
    partial = [e for e in guild.emojis if name in e.name.lower()]
    if len(partial) == 1:
        e = partial[0]
        return f"{e.name}:{e.id}", None

    if 1 <= len(text) <= 64 and not text.startswith("<"):
        return text, None
    return None, "emoji not found — use unicode or a custom emoji name/id"


async def setup_starboard(
    guild: discord.Guild,
    channel: str | None = None,
    emoji: str | None = None,
    min_stars: int | str | None = 3,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    if requester is None:
        return refuse("internal: missing requester")
    ch = resolve_channel(guild, channel, fallback=current_channel)
    if not isinstance(ch, discord.TextChannel):
        return refuse("starboard channel must be a text channel")

    me = bot_member(guild)
    if me is None:
        return refuse("bot member not available")
    perms = ch.permissions_for(me)
    if not (perms.send_messages or perms.administrator):
        return refuse("bot lacks Send Messages in that channel")
    if not (perms.embed_links or perms.administrator):
        return refuse("bot lacks Embed Links in that channel")

    key, err = _star_emoji(guild, emoji)
    if err or key is None:
        return refuse(err or "emoji not found")

    try:
        minimum = max(1, min(int(min_stars if min_stars is not None else 3), 50))
    except (TypeError, ValueError):
        return refuse("min_stars must be an integer")

    await db.a_set_setting(guild.id, _CH, str(ch.id), updated_by=requester.id)
    await db.a_set_setting(guild.id, _EMOJI, key, updated_by=requester.id)
    await db.a_set_setting(guild.id, _MIN, str(minimum), updated_by=requester.id)
    return result_json(
        True,
        action="setup_starboard",
        channel=ch.name,
        channel_id=str(ch.id),
        emoji=key,
        min_stars=minimum,
    )


async def disable_starboard(
    guild: discord.Guild,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    if requester is None:
        return refuse("internal: missing requester")
    deleted = 0
    for key in (_CH, _EMOJI, _MIN):
        if await db.a_delete_setting(guild.id, key):
            deleted += 1
    return result_json(True, action="disable_starboard", cleared=deleted, enabled=False)


async def get_starboard_config(
    guild: discord.Guild,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    ch_id = await db.a_get_setting(guild.id, _CH)
    emoji = await db.a_get_setting(guild.id, _EMOJI)
    raw_min = await db.a_get_setting(guild.id, _MIN)
    try:
        minimum = int(raw_min) if raw_min is not None else None
    except (TypeError, ValueError):
        minimum = None

    ch = guild.get_channel(int(ch_id)) if ch_id and str(ch_id).isdigit() else None
    return result_json(
        True,
        action="get_starboard_config",
        enabled=bool(ch_id),
        channel=getattr(ch, "name", None),
        channel_id=str(ch_id) if ch_id else None,
        emoji=emoji or (_DEFAULT_EMOJI if ch_id else None),
        min_stars=minimum if minimum is not None else (3 if ch_id else None),
    )


__all__ = [
    "setup_starboard",
    "disable_starboard",
    "get_starboard_config",
]
