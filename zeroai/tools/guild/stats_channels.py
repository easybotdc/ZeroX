"""Live stat counter channels ("Members: 1,234") — locked voice channels whose names update.

The background scheduler (zeroai.bot.scheduler) refreshes them. Discord only allows
2 renames per channel per 10 minutes, so updates are throttled to that.
"""

from __future__ import annotations

from typing import Any

import discord

from zeroai.bot import features
from zeroai.storage.db import db
from zeroai.tools.common import resolve_category, result_json
from zeroai.tools.perms import bot_member, refuse
from zeroai.utils.resolve import resolve_channel

KINDS = {
    "members": "👥 Members: {count}",
    "humans": "🙂 Humans: {count}",
    "bots": "🤖 Bots: {count}",
    "boosts": "💎 Boosts: {count}",
    "roles": "🎭 Roles: {count}",
    "channels": "💬 Channels: {count}",
}


def stat_value(guild: discord.Guild, kind: str) -> int:
    if kind == "members":
        return int(guild.member_count or len(guild.members))
    if kind == "bots":
        return sum(1 for m in guild.members if m.bot)
    if kind == "humans":
        return int(guild.member_count or len(guild.members)) - sum(1 for m in guild.members if m.bot)
    if kind == "boosts":
        return int(guild.premium_subscription_count or 0)
    if kind == "roles":
        return len(guild.roles) - 1
    if kind == "channels":
        return len([c for c in guild.channels if not isinstance(c, discord.CategoryChannel)])
    return 0


def render_name(guild: discord.Guild, kind: str, template: str) -> str:
    return template.replace("{count}", f"{stat_value(guild, kind):,}")[:100]


async def create_stats_channel(
    guild: discord.Guild,
    kind: str | None = "members",
    template: str | None = None,
    category: str | None = None,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Create an auto-updating counter channel. kind: members | humans | bots | boosts | roles | channels."""
    if requester is None:
        return refuse("internal: missing requester")
    k = (kind or "members").strip().lower()
    if k not in KINDS:
        return refuse(f"kind must be one of: {', '.join(KINDS)}")
    tmpl = (template or KINDS[k]).strip()
    if "{count}" not in tmpl:
        tmpl = f"{tmpl} {{count}}"
    me = bot_member(guild)
    if me is None or not (me.guild_permissions.manage_channels or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Channels")
    cat, cerr = resolve_category(guild, category)
    if cerr:
        return refuse(cerr)

    overwrites = {
        guild.default_role: discord.PermissionOverwrite(connect=False, view_channel=True),
        me: discord.PermissionOverwrite(connect=True, manage_channels=True, view_channel=True),
    }
    try:
        ch = await guild.create_voice_channel(
            name=render_name(guild, k, tmpl),
            category=cat,
            overwrites=overwrites,
            reason=f"ZeroX stats channel by {requester}",
        )
    except discord.HTTPException as exc:
        return refuse(f"could not create the channel: {exc}")

    config: dict[str, Any] = await db.a_get_json_setting(guild.id, features.STATS_KEY, {}) or {}
    config[str(ch.id)] = {"kind": k, "template": tmpl}
    await db.a_set_json_setting(guild.id, features.STATS_KEY, config, updated_by=requester.id)
    return result_json(True, action="create_stats_channel", channel=ch.name, channel_id=str(ch.id), id=str(ch.id), kind=k)


async def list_stats_channels(guild: discord.Guild, **_: Any) -> str:
    config: dict[str, Any] = await db.a_get_json_setting(guild.id, features.STATS_KEY, {}) or {}
    rows = []
    for cid, cfg in config.items():
        ch = guild.get_channel(int(cid)) if str(cid).isdigit() else None
        rows.append({"channel": getattr(ch, "name", None), "channel_id": cid, "kind": cfg.get("kind"), "exists": ch is not None})
    return result_json(True, action="list_stats_channels", count=len(rows), channels=rows)


async def remove_stats_channel(
    guild: discord.Guild,
    channel: str | None = None,
    delete_channel: bool | str | None = True,
    **_: Any,
) -> str:
    from zeroai.tools.common import parse_bool

    ch = resolve_channel(guild, channel)
    config: dict[str, Any] = await db.a_get_json_setting(guild.id, features.STATS_KEY, {}) or {}
    key = str(ch.id) if ch is not None else str(channel or "").strip()
    if key not in config:
        return refuse("that isn't a stats channel (see list_stats_channels)")
    config.pop(key)
    await db.a_set_json_setting(guild.id, features.STATS_KEY, config or None)
    deleted = False
    if ch is not None and parse_bool(delete_channel, True):
        try:
            await ch.delete(reason="ZeroX remove_stats_channel")
            deleted = True
        except discord.HTTPException:
            pass
    return result_json(True, action="remove_stats_channel", channel_id=key, deleted=deleted)


async def refresh_stats_channels(bot: discord.Client) -> int:
    """Rename counters whose value changed (called by the scheduler every ~10 minutes)."""
    renamed = 0
    for gid in await db.a_guilds_with_setting(features.STATS_KEY):
        guild = bot.get_guild(gid)
        if guild is None:
            continue
        config: dict[str, Any] = await db.a_get_json_setting(gid, features.STATS_KEY, {}) or {}
        changed = False
        for cid, cfg in list(config.items()):
            ch = guild.get_channel(int(cid)) if str(cid).isdigit() else None
            if ch is None:
                config.pop(cid)  # channel deleted by hand → stop tracking it
                changed = True
                continue
            new_name = render_name(guild, str(cfg.get("kind")), str(cfg.get("template") or "{count}"))
            if ch.name != new_name:
                try:
                    await ch.edit(name=new_name, reason="ZeroX stats refresh")
                    renamed += 1
                except discord.HTTPException:
                    pass
        if changed:
            await db.a_set_json_setting(gid, features.STATS_KEY, config or None)
    return renamed
