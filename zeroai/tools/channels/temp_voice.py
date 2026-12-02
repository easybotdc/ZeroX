"""Join-to-create voice rooms: joining the hub VC creates a personal room that's deleted when empty.

Runtime: on_voice_state_update (handle_voice below), called from the client. Created rooms are
persisted so rooms left over from a restart still get cleaned up.
"""

from __future__ import annotations

import logging
from typing import Any

import discord

from zeroai.bot import features
from zeroai.storage.db import db
from zeroai.tools.common import resolve_category, result_json
from zeroai.tools.perms import bot_member, refuse
from zeroai.utils.resolve import resolve_channel

log = logging.getLogger("zeroai.temp_voice")
_ROOMS_KEY = "_jtc_rooms"


async def setup_join_to_create(
    guild: discord.Guild,
    hub_channel: str | None = None,
    category: str | None = None,
    name_template: str | None = "{user}'s room",
    user_limit: int | str | None = 0,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Members who join the hub VC get their own voice room (they can rename / limit it)."""
    if requester is None:
        return refuse("internal: missing requester")
    me = bot_member(guild)
    if me is None or not (
        me.guild_permissions.administrator or (me.guild_permissions.manage_channels and me.guild_permissions.move_members)
    ):
        return refuse("bot needs Manage Channels + Move Members")
    cat, cerr = resolve_category(guild, category)
    if cerr:
        return refuse(cerr)
    if hub_channel:
        hub = resolve_channel(guild, hub_channel)
        if not isinstance(hub, discord.VoiceChannel):
            return refuse("hub_channel must be a voice channel")
        cat = cat or hub.category
    else:
        try:
            hub = await guild.create_voice_channel("➕ Join to create", category=cat, reason="ZeroX join-to-create hub")
        except discord.HTTPException as exc:
            return refuse(f"couldn't create the hub channel: {exc}")
    try:
        limit = max(0, min(int(user_limit or 0), 99))
    except (TypeError, ValueError):
        limit = 0
    cfg = {
        "hub_id": str(hub.id),
        "category_id": str(cat.id) if cat else (str(hub.category.id) if hub.category else None),
        "template": (name_template or "{user}'s room")[:80],
        "limit": limit,
    }
    await db.a_set_json_setting(guild.id, features.JOIN_TO_CREATE_KEY, cfg, updated_by=requester.id)
    features.invalidate(guild.id)
    return result_json(True, action="setup_join_to_create", hub=hub.name, hub_id=str(hub.id), template=cfg["template"])


async def disable_join_to_create(guild: discord.Guild, **_: Any) -> str:
    await db.a_set_json_setting(guild.id, features.JOIN_TO_CREATE_KEY, None)
    features.invalidate(guild.id)
    return result_json(True, action="disable_join_to_create", note="the hub channel was kept; delete it if you like")


async def _rooms(guild_id: int) -> list[str]:
    return list(await db.a_get_json_setting(guild_id, _ROOMS_KEY, []) or [])


async def handle_voice(member: discord.Member, before: discord.VoiceState, after: discord.VoiceState) -> None:
    guild = member.guild
    cfg = (await features.get(guild.id)).join_to_create
    rooms = await _rooms(guild.id) if (cfg or before.channel) else []

    # someone left a temp room → delete it once empty
    if before.channel is not None and str(before.channel.id) in rooms and not before.channel.members:
        try:
            await before.channel.delete(reason="ZeroX: temp voice room empty")
        except discord.HTTPException:
            pass
        rooms.remove(str(before.channel.id))
        await db.a_set_json_setting(guild.id, _ROOMS_KEY, rooms or None)

    if not cfg or after.channel is None or str(after.channel.id) != cfg.get("hub_id") or member.bot:
        return
    category = guild.get_channel(int(cfg["category_id"])) if cfg.get("category_id") else after.channel.category
    name = str(cfg.get("template") or "{user}'s room").replace("{user}", member.display_name)[:100]
    overwrites = {member: discord.PermissionOverwrite(manage_channels=True, move_members=True, connect=True)}
    try:
        room = await guild.create_voice_channel(
            name,
            category=category if isinstance(category, discord.CategoryChannel) else None,
            user_limit=int(cfg.get("limit") or 0),
            overwrites={**(category.overwrites if isinstance(category, discord.CategoryChannel) else {}), **overwrites},
            reason=f"ZeroX join-to-create for {member}",
        )
        await member.move_to(room, reason="ZeroX join-to-create")
    except discord.HTTPException as exc:
        log.warning("join-to-create failed in %s: %s", guild.id, exc)
        return
    rooms.append(str(room.id))
    await db.a_set_json_setting(guild.id, _ROOMS_KEY, rooms[-200:])


async def cleanup_empty_rooms(bot: discord.Client) -> int:
    """Scheduler: delete leftover empty temp rooms (e.g. emptied while the bot was offline)."""
    removed = 0
    for gid in await db.a_guilds_with_setting(_ROOMS_KEY):
        guild = bot.get_guild(gid)
        if guild is None:
            continue
        keep = []
        for rid in await _rooms(gid):
            ch = guild.get_channel(int(rid)) if str(rid).isdigit() else None
            if ch is None:
                continue
            if not getattr(ch, "members", []):
                try:
                    await ch.delete(reason="ZeroX: temp voice room empty")
                    removed += 1
                    continue
                except discord.HTTPException:
                    pass
            keep.append(rid)
        await db.a_set_json_setting(gid, _ROOMS_KEY, keep or None)
    return removed
