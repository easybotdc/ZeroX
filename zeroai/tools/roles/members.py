"""Member extras: search, bots, join-age, missing-role, DMs, multi-role add/strip.

Unique vs list_members / rank / unrank / send_message — not aliases of those.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import discord

from zeroai.core.config import DISCORD_MAX_CHARS
from zeroai.tools.common import parse_bool, result_json
from zeroai.tools.perms import (
    bot_member,
    can_manage_member,
    can_manage_role,
    can_rank_member,
    refuse,
)
from zeroai.utils.resolve import resolve_member, resolve_role

_ADD_ROLES_CAP = 20
_SHOWN_CAP = 40


def _split_csv(raw: str | list[str] | None) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    return [p.strip() for p in str(raw).replace(";", ",").split(",") if p.strip()]


def _member_row(m: discord.Member, *, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": str(m.id),
        "name": m.name,
        "display_name": m.display_name,
        "bot": bool(m.bot),
        "top_role": m.top_role.name,
        "joined_at": m.joined_at.isoformat() if m.joined_at else None,
    }
    if extra:
        row.update(extra)
    return row


def _needle_in_member(m: discord.Member, needle: str) -> bool:
    names = (
        m.name or "",
        m.display_name or "",
        m.nick or "",
        getattr(m, "global_name", None) or "",
    )
    return any(needle in n.lower() for n in names if n)


async def search_members(
    guild: discord.Guild,
    query: str | None = None,
    limit: int | str | None = 20,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    """Contains-match on name/display_name. Query required — not a list_members dump."""
    needle = (query or "").strip().lower()
    if not needle:
        return refuse("query is required (name/display_name contains — this is not a full member dump)")
    try:
        cap = max(1, min(int(limit or 20), 40))
    except (TypeError, ValueError):
        cap = 20

    hits: list[discord.Member] = []
    for m in guild.members:
        if _needle_in_member(m, needle):
            hits.append(m)
            if len(hits) >= cap:
                break

    return result_json(
        True,
        action="search_members",
        query=str(query).strip(),
        count=len(hits),
        members=[_member_row(m) for m in hits],
    )


async def list_bots(
    guild: discord.Guild,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    me = bot_member(guild)
    bots = [m for m in guild.members if m.bot]
    rows = [
        _member_row(m, extra={"is_self": bool(me and m.id == me.id)})
        for m in bots[:_SHOWN_CAP]
    ]
    return result_json(
        True,
        action="list_bots",
        total=len(bots),
        shown=len(rows),
        bots=rows,
    )


async def list_new_members(
    guild: discord.Guild,
    days: int | str | None = 7,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    try:
        window = max(1, min(int(days or 7), 90))
    except (TypeError, ValueError):
        return refuse("days must be an integer")

    cutoff = datetime.now(timezone.utc) - timedelta(days=window)
    joined: list[discord.Member] = []
    for m in guild.members:
        if m.joined_at is None:
            continue
        at = m.joined_at
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        if at >= cutoff:
            joined.append(m)

    joined.sort(key=lambda m: m.joined_at or cutoff, reverse=True)
    rows = [_member_row(m) for m in joined[:_SHOWN_CAP]]
    return result_json(
        True,
        action="list_new_members",
        days=window,
        total=len(joined),
        shown=len(rows),
        members=rows,
    )


async def list_members_without_role(
    guild: discord.Guild,
    role: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    r = resolve_role(guild, role)
    if r is None:
        return refuse("role not found")
    if r.is_default():
        return result_json(
            True,
            action="list_members_without_role",
            role=r.name,
            role_id=str(r.id),
            total=0,
            shown=0,
            members=[],
            note="everyone already has @everyone",
        )

    missing = [m for m in guild.members if r not in m.roles]
    rows = [_member_row(m) for m in missing[:_SHOWN_CAP]]
    return result_json(
        True,
        action="list_members_without_role",
        role=r.name,
        role_id=str(r.id),
        total=len(missing),
        shown=len(rows),
        members=rows,
    )


async def send_dm(
    guild: discord.Guild,
    member: str | None = None,
    content: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    """Bot DMs a guild member. Unique vs send_message (channel). Text only — no files."""
    if requester is None:
        return refuse("internal: missing requester")
    text = (content or "").strip()
    if not text:
        return refuse("content is required")
    if len(text) > DISCORD_MAX_CHARS:
        return refuse(f"content too long (max {DISCORD_MAX_CHARS})")

    target = await resolve_member(guild, member)
    if target is None:
        return refuse("member not found")
    if target.bot:
        return refuse("won't DM a bot account")

    try:
        sent = await target.send(
            text,
            allowed_mentions=discord.AllowedMentions(everyone=False, users=True, roles=False),
        )
    except discord.Forbidden:
        return refuse("cannot DM that member — their DMs are closed or they blocked the bot")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    return result_json(
        True,
        action="send_dm",
        member=str(target),
        member_id=str(target.id),
        message_id=str(sent.id),
        content_preview=text[:120],
    )


async def add_roles(
    guild: discord.Guild,
    member: str | None = None,
    roles: str | list[str] | None = None,
    reason: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    """Add many roles to one member. Unique vs rank (single role). Admin roles OK if bot is admin."""
    if requester is None:
        return refuse("internal: missing requester")

    target = await resolve_member(guild, member)
    if target is None:
        return refuse("member not found")
    ok, why = can_rank_member(guild, requester, target)
    if not ok:
        return refuse(why)

    names = _split_csv(roles)
    if not names:
        return refuse("roles required (comma-separated names/mentions/ids)")
    if len(names) > _ADD_ROLES_CAP:
        return refuse(f"max {_ADD_ROLES_CAP} roles per add_roles call")

    me = bot_member(guild)
    if me is None or not (me.guild_permissions.manage_roles or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Roles")

    to_add: list[discord.Role] = []
    skipped: list[str] = []
    seen: set[int] = set()
    for name in names:
        r = resolve_role(guild, name)
        if r is None:
            skipped.append(f"{name}: not found")
            continue
        if r.is_default():
            skipped.append(f"{r.name}: @everyone is already on everyone")
            continue
        if r.id in seen:
            continue
        seen.add(r.id)
        if r in target.roles:
            skipped.append(f"{r.name}: already has it")
            continue
        role_ok, role_why = can_manage_role(guild, r)
        if not role_ok:
            skipped.append(f"{r.name}: {role_why}")
            continue
        if r.permissions.administrator and not me.guild_permissions.administrator:
            skipped.append(f"{r.name}: bot needs Administrator itself to assign Administrator roles")
            continue
        to_add.append(r)

    if not to_add:
        return refuse("added no roles: " + "; ".join(skipped[:6]))

    try:
        await target.add_roles(*to_add, reason=reason or f"ZeroX add_roles by {requester}")
    except discord.Forbidden:
        return refuse("bot forbidden from adding those roles")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    return result_json(
        True,
        action="add_roles",
        member=str(target),
        member_id=str(target.id),
        added=[r.name for r in to_add],
        added_ids=[str(r.id) for r in to_add],
        added_count=len(to_add),
        skipped=skipped or None,
    )


async def strip_roles(
    guild: discord.Guild,
    member: str | None = None,
    confirm: bool | str | None = False,
    reason: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    """Remove every non-managed, non-@everyone role. Unique vs unrank (one role)."""
    if requester is None:
        return refuse("internal: missing requester")
    if not parse_bool(confirm, False):
        return refuse("strip_roles needs confirm=true — this removes all assignable roles from that member")

    target = await resolve_member(guild, member)
    if target is None:
        return refuse("member not found")
    # Removing roles is not "rank": a lower admin must not strip a higher admin
    ok, why = can_manage_member(guild, requester, target, action="strip_roles")
    if not ok:
        return refuse(why)

    me = bot_member(guild)
    if me is None or not (me.guild_permissions.manage_roles or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Roles")

    removable: list[discord.Role] = []
    skipped: list[str] = []
    for r in target.roles:
        if r.is_default() or r.managed:
            continue
        role_ok, role_why = can_manage_role(guild, r)
        if not role_ok:
            skipped.append(f"{r.name}: {role_why}")
            continue
        removable.append(r)

    if not removable:
        return refuse(
            "no strip-able roles: " + "; ".join(skipped[:6])
            if skipped
            else "member has no non-managed roles to strip"
        )

    try:
        await target.remove_roles(*removable, reason=reason or f"ZeroX strip_roles by {requester}")
    except discord.Forbidden:
        return refuse("bot forbidden from stripping those roles")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    return result_json(
        True,
        action="strip_roles",
        member=str(target),
        member_id=str(target.id),
        removed=[r.name for r in removable],
        removed_count=len(removable),
        skipped=skipped or None,
    )


async def list_inactive_members(
    guild: discord.Guild,
    days: int | str | None = 30,
    limit: int | str | None = 30,
    **_: Any,
) -> str:
    """List members who joined over N days ago and still have no assigned roles (excluding @everyone)."""
    try:
        min_days = max(1, min(int(days or 30), 365))
    except (TypeError, ValueError):
        min_days = 30

    try:
        cap = max(1, min(int(limit or 30), 100))
    except (TypeError, ValueError):
        cap = 30

    cutoff = datetime.now(timezone.utc) - timedelta(days=min_days)
    inactive = []

    for m in guild.members:
        if m.bot:
            continue
        if not m.joined_at or m.joined_at > cutoff:
            continue
        # Check if they only have default role
        non_default_roles = [r for r in m.roles if not r.is_default()]
        if not non_default_roles:
            days_ago = int((datetime.now(timezone.utc) - m.joined_at).total_seconds() / 86400)
            inactive.append({
                "id": str(m.id),
                "name": str(m),
                "joined_at": m.joined_at.strftime("%Y-%m-%d"),
                "days_in_server": days_ago,
            })
            if len(inactive) >= cap:
                break

    return result_json(
        True,
        action="list_inactive_members",
        min_days=min_days,
        count=len(inactive),
        inactive_members=inactive,
    )


__all__ = [
    "search_members",
    "list_bots",
    "list_new_members",
    "list_members_without_role",
    "send_dm",
    "add_roles",
    "strip_roles",
    "list_inactive_members",
]



async def pick_random_member(
    guild: discord.Guild,
    role: str | None = None,
    count: int | str | None = 1,
    include_bots: bool | str | None = False,
    **_: Any,
) -> str:
    """Pick random member(s) — optionally only from a role (raffles, spotlights, …)."""
    import random

    pool = list(guild.members)
    if role:
        r = resolve_role(guild, role)
        if r is None:
            return refuse("role not found")
        pool = list(r.members)
    if not parse_bool(include_bots, False):
        pool = [m for m in pool if not m.bot]
    try:
        n = max(1, min(int(count or 1), 25))
    except (TypeError, ValueError):
        n = 1
    if not pool:
        return refuse("nobody to pick from")
    picked = random.sample(pool, min(n, len(pool)))
    return result_json(
        True, action="pick_random_member", pool=len(pool), picked=[{"member": str(m), "mention": m.mention} for m in picked]
    )


async def dehoist_members(
    guild: discord.Guild,
    dry_run: bool | str | None = True,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Fix names that start with symbols to sit at the top of the member list (e.g. "!!!bob")."""
    import re as _re

    hoisted = []
    for m in guild.members:
        if m.bot:
            continue
        name = m.display_name
        if name and not name[0].isalnum():
            clean = _re.sub(r"^[^0-9A-Za-z\u00C0-\uFFFF]+", "", name).strip()[:32] or "dehoisted"
            hoisted.append((m, clean))
    if parse_bool(dry_run, True):
        return result_json(
            True, action="dehoist_members", dry_run=True, count=len(hoisted),
            sample=[f"{m.display_name} → {c}" for m, c in hoisted[:15]], hint="dry_run=false to rename them",
        )
    me = bot_member(guild)
    changed, skipped = 0, 0
    for m, clean in hoisted[:200]:
        if me is None or m.top_role >= me.top_role or m.id == guild.owner_id:
            skipped += 1
            continue
        try:
            await m.edit(nick=clean, reason="ZeroX dehoist")
            changed += 1
        except discord.HTTPException:
            skipped += 1
    return result_json(True, action="dehoist_members", renamed=changed, skipped=skipped)
