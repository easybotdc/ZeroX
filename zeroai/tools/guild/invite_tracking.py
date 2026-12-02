"""Invite tracking: who invited whom, per-member invite counts, and a leaderboard.

Works by comparing invite use-counts before/after each join (Discord doesn't say which invite
was used). Needs Manage Server so the bot can read invites.
"""

from __future__ import annotations

import logging
from typing import Any

import discord

from zeroai.bot import features
from zeroai.storage.db import db
from zeroai.tools.common import parse_bool, result_json
from zeroai.tools.perms import bot_member, refuse
from zeroai.utils.resolve import resolve_member

log = logging.getLogger("zeroai.invites")

# guild_id -> {code: (uses, inviter_id)}
_cache: dict[int, dict[str, tuple[int, int]]] = {}


async def refresh_cache(guild: discord.Guild) -> bool:
    me = bot_member(guild)
    if me is None or not (me.guild_permissions.manage_guild or me.guild_permissions.administrator):
        return False
    try:
        invites = await guild.invites()
    except discord.HTTPException:
        return False
    _cache[guild.id] = {i.code: (int(i.uses or 0), getattr(i.inviter, "id", 0) or 0) for i in invites}
    return True


async def enable_invite_tracking(
    guild: discord.Guild,
    enabled: bool | str | None = True,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Start (or stop) tracking which invite each new member used."""
    on = bool(parse_bool(enabled, True))
    if on and not await refresh_cache(guild):
        return refuse("bot needs Manage Server to read invites")
    await db.a_set_json_setting(guild.id, features.INVITE_TRACKING_KEY, True if on else None)
    features.invalidate(guild.id)
    return result_json(True, action="enable_invite_tracking", enabled=on, invites_cached=len(_cache.get(guild.id, {})))


async def get_invite_stats(guild: discord.Guild, member: str | None = None, **_: Any) -> str:
    """How many people a member invited (and how many stayed), plus who invited them."""
    target = await resolve_member(guild, member)
    if target is None:
        return refuse("member not found")
    stats = await db.a_invite_stats(guild.id, target.id)
    by = await db.a_inviter_of(guild.id, target.id)
    inviter = None
    if by:
        m = guild.get_member(int(by["inviter_id"])) if by["inviter_id"] else None
        inviter = str(m) if m else ("vanity URL" if by["code"] == "vanity" else str(by["inviter_id"] or "unknown"))
    return result_json(
        True,
        action="get_invite_stats",
        member=str(target),
        invited=stats["total"],
        left=stats["left"],
        still_here=stats["total"] - stats["left"],
        invited_by=inviter,
        recent=[{"member_id": str(r["member_id"]), "code": r["code"], "left": bool(r["has_left"])} for r in stats["recent"]],
    )


async def invite_leaderboard(guild: discord.Guild, limit: int | str | None = 10, **_: Any) -> str:
    try:
        cap = max(1, min(int(limit or 10), 25))
    except (TypeError, ValueError):
        cap = 10
    rows = await db.a_invite_leaderboard(guild.id, limit=cap)
    out = []
    for i, r in enumerate(rows, 1):
        m = guild.get_member(int(r["inviter_id"]))
        out.append(
            {"rank": i, "member": str(m) if m else str(r["inviter_id"]), "invited": r["total"], "still_here": r["total"] - r["left_count"]}
        )
    return result_json(True, action="invite_leaderboard", count=len(out), leaderboard=out)


async def on_member_join(member: discord.Member) -> None:
    guild = member.guild
    if not (await features.get(guild.id)).invite_tracking or member.bot:
        return
    before = dict(_cache.get(guild.id, {}))
    if not await refresh_cache(guild):
        return
    after = _cache.get(guild.id, {})
    used = [code for code, (uses, _inv) in after.items() if uses > before.get(code, (0, 0))[0]]
    # invites that vanished since (max-uses reached) were probably the one used
    gone = [code for code in before if code not in after]
    code, inviter = "", 0
    if len(used) == 1:
        code, inviter = used[0], after[used[0]][1]
    elif not used and len(gone) == 1:
        code, inviter = gone[0], before[gone[0]][1]
    elif not used and getattr(guild, "vanity_url_code", None):
        code = "vanity"
    await db.a_record_invite_join(guild.id, member.id, inviter, code or "unknown")


async def on_member_remove(member: discord.Member) -> None:
    if (await features.get(member.guild.id)).invite_tracking:
        await db.a_mark_invite_left(member.guild.id, member.id)


async def on_invite_change(invite: discord.Invite) -> None:
    guild = getattr(invite, "guild", None)
    if isinstance(guild, discord.Guild) and (await features.get(guild.id)).invite_tracking:
        await refresh_cache(guild)


async def warm_all(bot: discord.Client) -> None:
    for gid in await db.a_guilds_with_setting(features.INVITE_TRACKING_KEY):
        guild = bot.get_guild(gid)
        if guild is not None:
            await refresh_cache(guild)
