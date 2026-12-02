"""Read-only info tools: channels, roles, members, server."""

from __future__ import annotations

from typing import Any

import discord

from zeroai.tools.common import is_voice_channel, overwrite_to_dict, result_json
from zeroai.utils.resolve import resolve_channel, resolve_member


def _channel_type_name(channel: discord.abc.GuildChannel | discord.Thread) -> str:
    return type(channel).__name__


def _list_guild_channels(guild: discord.Guild) -> list[discord.abc.GuildChannel]:
    """All guild channels (any type), grouped by category then position."""

    def key(c: discord.abc.GuildChannel) -> tuple[int, int, int, int]:
        cat = getattr(c, "category", None)
        if isinstance(c, discord.CategoryChannel):
            return (c.position, -1, 0, c.id)
        if cat is None:
            return (-1, 0, getattr(c, "position", 0), c.id)
        return (cat.position, 0, getattr(c, "position", 0), c.id)

    return sorted(guild.channels, key=key)


async def list_channels(
    guild: discord.Guild,
    type: str | None = None,
    limit: int | str | None = None,
    **_: Any,
) -> str:
    rows = []
    needle = (type or "").strip().lower()
    aliases = {
        "text": "TextChannel",
        "voice": "VoiceChannel",
        "forum": "ForumChannel",
        "category": "CategoryChannel",
        "stage": "StageChannel",
        "announcement": "news",
        "news": "news",
    }
    want = aliases.get(needle, needle)
    try:
        cap = int(limit) if limit is not None else None
    except (TypeError, ValueError):
        cap = None
    if cap is not None:
        cap = max(1, min(cap, 200))

    for ch in _list_guild_channels(guild):
        kind = _channel_type_name(ch)
        if want:
            if want == "news":
                is_news = isinstance(ch, discord.TextChannel) and (
                    ch.is_news() if hasattr(ch, "is_news") else ch.type == discord.ChannelType.news
                )
                if not is_news:
                    continue
            elif want.lower() not in kind.lower():
                continue
        cat = getattr(ch, "category", None)
        rows.append(
            {
                "id": str(ch.id),
                "name": ch.name,
                "type": kind,
                "category": cat.name if cat else None,
                "is_voice": is_voice_channel(ch),
            }
        )
        if cap is not None and len(rows) >= cap:
            break
    return result_json(True, count=len(rows), channels=rows)


async def list_roles(guild: discord.Guild, **_: Any) -> str:
    rows = []
    for role in sorted(guild.roles, key=lambda r: r.position, reverse=True):
        rows.append(
            {
                "id": str(role.id),
                "name": role.name,
                "position": role.position,
                "color": str(role.color),
                "administrator": bool(role.permissions.administrator),
                "mentionable": role.mentionable,
                "hoist": role.hoist,
                "members": len(role.members) if not role.is_default() else guild.member_count,
            }
        )
    return result_json(True, count=len(rows), roles=rows)


async def get_channel_info(
    guild: discord.Guild,
    channel: str | None = None,
    *,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    ch = resolve_channel(guild, channel, fallback=current_channel)
    if ch is None:
        return result_json(False, error="channel not found")

    data: dict[str, Any] = {
        "id": str(ch.id),
        "name": ch.name,
        "type": _channel_type_name(ch),
        "category": getattr(getattr(ch, "category", None), "name", None),
        "position": getattr(ch, "position", None),
        "is_voice": is_voice_channel(ch),
    }
    if isinstance(ch, discord.TextChannel):
        data["topic"] = ch.topic
        data["slowmode_delay"] = ch.slowmode_delay
        data["nsfw"] = ch.nsfw
        data["is_news"] = ch.is_news() if hasattr(ch, "is_news") else ch.type == discord.ChannelType.news
    if isinstance(ch, discord.ForumChannel):
        data["topic"] = getattr(ch, "topic", None)
        data["nsfw"] = getattr(ch, "nsfw", False)
        data["tag_count"] = len(getattr(ch, "available_tags", []) or [])
    if isinstance(ch, discord.Thread):
        data["archived"] = ch.archived
        data["locked"] = ch.locked
        data["parent_id"] = str(ch.parent_id) if ch.parent_id else None
    if isinstance(ch, discord.VoiceChannel):
        data["user_limit"] = ch.user_limit
        data["bitrate"] = ch.bitrate
        data["connected_members"] = len(ch.members)
        data["status"] = getattr(ch, "status", None)
    if not isinstance(ch, discord.Thread) and hasattr(ch, "overwrites"):
        data["overwrite_count"] = len(ch.overwrites)
    return result_json(True, channel=data)


async def list_channel_permissions(
    guild: discord.Guild,
    channel: str | None = None,
    *,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    ch = resolve_channel(guild, channel, fallback=current_channel)
    if ch is None:
        return result_json(False, error="channel not found")
    # Threads inherit overwrites from parent — show the parent's overwrites
    if isinstance(ch, discord.Thread):
        parent = ch.parent
        if not isinstance(parent, discord.abc.GuildChannel):
            return result_json(False, error="thread has no parent channel")
        ch = parent

    overwrites = []
    for target, ow in ch.overwrites.items():
        kind = "role" if isinstance(target, discord.Role) else "member"
        overwrites.append(
            {
                "target_type": kind,
                "target_id": str(target.id),
                "target_name": getattr(target, "name", str(target.id)),
                **overwrite_to_dict(ow),
            }
        )
    return result_json(True, channel_id=str(ch.id), channel_name=ch.name, overwrites=overwrites)


async def get_server_info(guild: discord.Guild, **_: Any) -> str:
    features = [str(f) for f in (guild.features or [])]
    return result_json(
        True,
        server={
            "id": str(guild.id),
            "name": guild.name,
            "owner_id": str(guild.owner_id) if guild.owner_id else None,
            "member_count": guild.member_count,
            "channels": len(guild.channels),
            "roles": len(guild.roles),
            "boost_level": guild.premium_tier,
            "boosts": guild.premium_subscription_count,
            "features": features,
            "community": ("COMMUNITY" in {f.upper() for f in features})
            or ("NEWS" in {f.upper() for f in features}),
            "description": guild.description,
        },
    )


async def get_member_info(
    guild: discord.Guild,
    member: str | None = None,
    **_: Any,
) -> str:
    target = await resolve_member(guild, member)
    if target is None:
        return result_json(False, error="member not found")

    roles = [
        {"id": str(r.id), "name": r.name}
        for r in sorted(target.roles, key=lambda r: r.position, reverse=True)
        if not r.is_default()
    ]
    until = getattr(target, "communication_disabled_until", None)
    timed_out = bool(getattr(target, "timed_out", False))
    return result_json(
        True,
        member={
            "id": str(target.id),
            "name": target.name,
            "display_name": target.display_name,
            "bot": target.bot,
            "joined_at": target.joined_at.isoformat() if target.joined_at else None,
            "created_at": target.created_at.isoformat() if getattr(target, "created_at", None) else None,
            "top_role": target.top_role.name,
            "administrator": bool(target.guild_permissions.administrator),
            "roles": roles[:40],
            "timed_out": timed_out,
            "timeout_until": until.isoformat() if until else None,
            "boosting": bool(getattr(target, "premium_since", None)),
        },
    )


async def list_members(
    guild: discord.Guild,
    query: str | None = None,
    limit: int | str | None = 25,
    **_: Any,
) -> str:
    try:
        lim = max(1, min(int(limit or 25), 50))
    except (TypeError, ValueError):
        lim = 25

    needle = (query or "").strip().lower()
    members = list(guild.members)
    if needle:
        members = [
            m
            for m in members
            if needle in (m.name or "").lower()
            or needle in (m.display_name or "").lower()
            or (m.nick and needle in m.nick.lower())
        ]

    members = members[:lim]
    rows = [
        {
            "id": str(m.id),
            "name": m.name,
            "display_name": m.display_name,
            "bot": m.bot,
            "top_role": m.top_role.name,
        }
        for m in members
    ]
    return result_json(True, count=len(rows), query=query, members=rows)


async def get_member_avatar(guild: discord.Guild, member: str | None = None, **_: Any) -> str:
    """Avatar + banner links for a member (links only — nothing is downloaded)."""
    target = await resolve_member(guild, member)
    if target is None:
        return result_json(False, error="member not found")
    banner = None
    try:
        user = await target._state._get_client().fetch_user(target.id)  # banner isn't on the cached Member
        banner = str(user.banner.url) if user.banner else None
    except Exception:
        pass
    return result_json(
        True,
        action="get_member_avatar",
        member=str(target),
        avatar_url=str(target.display_avatar.url),
        global_avatar_url=str(target.avatar.url) if target.avatar else None,
        banner_url=banner,
    )


async def get_role_info(guild: discord.Guild, role: str | None = None, **_: Any) -> str:
    """Everything about one role: permissions, member count, color, position, flags."""
    from zeroai.utils.resolve import resolve_role

    r = resolve_role(guild, role)
    if r is None:
        return result_json(False, error="role not found")
    return result_json(
        True,
        action="get_role_info",
        id=str(r.id),
        name=r.name,
        position=r.position,
        color=str(r.color),
        hoist=r.hoist,
        mentionable=r.mentionable,
        managed=r.managed,
        members=guild.member_count if r.is_default() else len(r.members),
        permissions=[p for p, v in r.permissions if v],
        created_at=r.created_at.isoformat(),
    )


async def member_profile(guild: discord.Guild, member: str | None = None, **_: Any) -> str:
    """Everything ZeroX knows about a member: account, roles, warnings, cases, notes, XP, invites."""
    from datetime import datetime, timezone

    from zeroai.storage.db import db

    target = await resolve_member(guild, member)
    if target is None:
        return result_json(False, error="member not found")
    now = datetime.now(timezone.utc)
    warns = await db.a_list_warnings(guild.id, member_id=target.id, limit=5)
    cases = await db.a_list_cases(guild.id, member_id=target.id, limit=5)
    notes = await db.a_list_member_notes(guild.id, target.id, limit=5)
    xp = await db.a_get_xp(guild.id, target.id)
    inv = await db.a_inviter_of(guild.id, target.id)
    watched = any(int(w["member_id"]) == target.id for w in await db.a_list_watch(guild.id))
    from zeroai.tools.community.leveling import level_from_xp

    return result_json(
        True,
        action="member_profile",
        member=str(target),
        id=str(target.id),
        account_age_days=(now - target.created_at).days,
        joined_days_ago=(now - target.joined_at).days if target.joined_at else None,
        top_role=target.top_role.name,
        roles=[r.name for r in target.roles if not r.is_default()][:20],
        timed_out=bool(getattr(target, "timed_out", False)),
        watched=watched,
        warnings=await db.a_warning_count(guild.id, target.id),
        recent_warnings=[w["reason"] for w in warns],
        cases=[{"id": c["id"], "kind": c["kind"], "closed": bool(c["closed"])} for c in cases],
        notes=[n["note"][:120] for n in notes],
        level=level_from_xp(int(xp["xp"])) if xp else 0,
        messages_counted=xp["messages"] if xp else 0,
        invited_by=(str(guild.get_member(int(inv["inviter_id"])) or inv["inviter_id"]) if inv and inv["inviter_id"] else None),
    )
