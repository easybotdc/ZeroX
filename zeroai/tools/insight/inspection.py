"""Read-only guild inspection — computed perms, visibility, idle channels, role diffs.

Not a wrapper of list_roles / list_channels: each tool answers a specific audit question.
Never downloads media. Never joins voice.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import discord

from zeroai.tools.common import parse_bool, result_json
from zeroai.tools.perms import refuse
from zeroai.utils.resolve import resolve_channel, resolve_member

_LIST_CAP = 50
_DANGEROUS_FLAGS = (
    "administrator",
    "manage_guild",
    "ban_members",
    "kick_members",
    "manage_roles",
    "mention_everyone",
)


def _perm_flags(perms: discord.Permissions) -> tuple[list[str], dict[str, bool]]:
    granted: list[str] = []
    flags: dict[str, bool] = {}
    for name, value in perms:
        flags[name] = bool(value)
        if value:
            granted.append(name)
    return granted, flags


def _role_brief(role: discord.Role) -> dict[str, Any]:
    return {
        "id": str(role.id),
        "name": role.name,
        "position": role.position,
        "color": str(role.color),
        "mentionable": role.mentionable,
        "managed": bool(role.managed),
    }


def _member_brief(member: discord.Member) -> dict[str, Any]:
    return {
        "id": str(member.id),
        "name": member.name,
        "display_name": member.display_name,
        "bot": bool(member.bot),
    }


async def get_effective_permissions(
    guild: discord.Guild,
    member: str | None = None,
    channel: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **_: Any,
) -> str:
    """Guild-wide or channel.permissions_for computed flags for one member."""
    target = await resolve_member(guild, member)
    if target is None:
        return refuse("member not found")

    ch = None
    if channel and str(channel).strip():
        ch = resolve_channel(guild, channel)
        if ch is None:
            return refuse("channel not found")

    if ch is not None:
        if not hasattr(ch, "permissions_for"):
            return refuse("channel does not expose permissions")
        perms = ch.permissions_for(target)
        scope: dict[str, Any] = {
            "type": "channel",
            "id": str(ch.id),
            "name": getattr(ch, "name", str(ch.id)),
            "channel_type": type(ch).__name__,
        }
    else:
        perms = target.guild_permissions
        scope = {"type": "guild"}

    granted, _flags = _perm_flags(perms)
    # Only granted names: the full 45-flag dict doubled the tokens for no extra info
    return result_json(
        True,
        action="get_effective_permissions",
        member=_member_brief(target),
        scope=scope,
        administrator=bool(perms.administrator),
        granted=granted,
        value=int(perms.value),
    )


async def list_who_can_see(
    guild: discord.Guild,
    channel: str | None = None,
    skip_bots: bool | str | None = False,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **_: Any,
) -> str:
    """Members whose effective view_channel is true. Lists up to 50 plus a total."""
    ch = resolve_channel(guild, channel, fallback=current_channel)
    if ch is None:
        return refuse("channel not found")
    if not hasattr(ch, "permissions_for"):
        return refuse("channel does not expose permissions")

    hide_bots = bool(parse_bool(skip_bots, False))
    visible: list[discord.Member] = []
    for m in guild.members:
        if hide_bots and m.bot:
            continue
        try:
            if ch.permissions_for(m).view_channel:
                visible.append(m)
        except Exception:
            continue

    visible.sort(key=lambda m: ((m.display_name or m.name).lower(), m.id))
    listed = [_member_brief(m) for m in visible[:_LIST_CAP]]
    return result_json(
        True,
        action="list_who_can_see",
        channel={"id": str(ch.id), "name": getattr(ch, "name", str(ch.id)), "type": type(ch).__name__},
        skip_bots=hide_bots,
        total=len(visible),
        listed=len(listed),
        scanned=len(guild.members),
        members=listed,
    )


async def list_empty_roles(
    guild: discord.Guild,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    """Unused roles that are not managed and not @everyone."""
    empty: list[dict[str, Any]] = []
    for role in guild.roles:
        if role.is_default() or role.managed:
            continue
        if role.members:
            continue
        empty.append(_role_brief(role))
    empty.sort(key=lambda r: (-int(r["position"]), r["name"].lower()))
    return result_json(
        True,
        action="list_empty_roles",
        total=len(empty),
        listed=min(len(empty), _LIST_CAP),
        roles=empty[:_LIST_CAP],
    )


async def list_quiet_channels(
    guild: discord.Guild,
    days: int | str | None = 14,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    """Text channels whose last_message_id snowflake is older than N days (or never posted)."""
    try:
        window = int(days if days is not None else 14)
    except (TypeError, ValueError):
        window = 14
    window = max(1, min(window, 365))

    cutoff = discord.utils.utcnow() - timedelta(days=window)
    quiet: list[dict[str, Any]] = []
    for ch in guild.text_channels:
        last_id = getattr(ch, "last_message_id", None)
        last_at = None
        if last_id:
            try:
                last_at = discord.utils.snowflake_time(int(last_id))
            except (TypeError, ValueError, OSError):
                last_at = None
        if last_at is not None and last_at >= cutoff:
            continue
        age_days = None
        if last_at is not None:
            age_days = round((discord.utils.utcnow() - last_at).total_seconds() / 86400, 2)
        cat = getattr(ch, "category", None)
        quiet.append(
            {
                "id": str(ch.id),
                "name": ch.name,
                "category": cat.name if cat else None,
                "last_message_id": str(last_id) if last_id else None,
                "last_message_at": last_at.isoformat() if last_at else None,
                "days_quiet": age_days,
                "never_posted": last_id is None,
            }
        )

    quiet.sort(key=lambda r: (r["last_message_at"] is not None, r["last_message_at"] or "", r["name"]))
    return result_json(
        True,
        action="list_quiet_channels",
        days=window,
        cutoff=cutoff.isoformat(),
        total=len(quiet),
        listed=min(len(quiet), _LIST_CAP),
        channels=quiet[:_LIST_CAP],
    )


async def list_timed_out_members(
    guild: discord.Guild,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    """Members currently timed out (timed_out flag or communication_disabled_until in the future)."""
    now = discord.utils.utcnow()
    rows: list[dict[str, Any]] = []
    for m in guild.members:
        until = getattr(m, "communication_disabled_until", None)
        flagged = bool(getattr(m, "timed_out", False))
        active = until is not None and until > now
        if not (flagged or active):
            continue
        rows.append(
            {
                **_member_brief(m),
                "timed_out": flagged,
                "timeout_until": until.isoformat() if until else None,
            }
        )
    rows.sort(key=lambda r: (r["timeout_until"] or "", r["display_name"].lower()))
    return result_json(
        True,
        action="list_timed_out_members",
        total=len(rows),
        listed=min(len(rows), _LIST_CAP),
        members=rows[:_LIST_CAP],
    )


async def list_dangerous_roles(
    guild: discord.Guild,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    """Roles holding administrator, manage_guild, ban, kick, manage_roles, or mention_everyone."""
    rows: list[dict[str, Any]] = []
    for role in guild.roles:
        held = [name for name in _DANGEROUS_FLAGS if bool(getattr(role.permissions, name, False))]
        if not held:
            continue
        rows.append(
            {
                **_role_brief(role),
                "flags": held,
                "administrator": "administrator" in held,
                "members": guild.member_count if role.is_default() else len(role.members),
                "everyone": bool(role.is_default()),
            }
        )
    rows.sort(key=lambda r: (-int(r["position"]), r["name"].lower()))
    return result_json(
        True,
        action="list_dangerous_roles",
        flags=_DANGEROUS_FLAGS,
        total=len(rows),
        roles=rows,
    )


async def compare_member_roles(
    guild: discord.Guild,
    member_a: str | None = None,
    member_b: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    """Role set difference: only_a / only_b / shared (excludes @everyone)."""
    left = await resolve_member(guild, member_a)
    if left is None:
        return refuse("member_a not found")
    right = await resolve_member(guild, member_b)
    if right is None:
        return refuse("member_b not found")

    map_a = {r.id: r for r in left.roles if not r.is_default()}
    map_b = {r.id: r for r in right.roles if not r.is_default()}
    ids_a, ids_b = set(map_a), set(map_b)

    def _sorted(ids: set[int], source: dict[int, discord.Role]) -> list[dict[str, Any]]:
        roles = [source[i] for i in ids]
        roles.sort(key=lambda r: r.position, reverse=True)
        return [{"id": str(r.id), "name": r.name, "position": r.position} for r in roles]

    return result_json(
        True,
        action="compare_member_roles",
        member_a=_member_brief(left),
        member_b=_member_brief(right),
        only_a=_sorted(ids_a - ids_b, map_a),
        only_b=_sorted(ids_b - ids_a, map_b),
        shared=_sorted(ids_a & ids_b, map_a),
    )
