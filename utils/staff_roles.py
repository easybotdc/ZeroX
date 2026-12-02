"""One place that creates, finds and orders ZeroX's staff roles (Bot Mod < Bot Admin < Bot Controller).

Used by auto-onboarding, `!setup`, and startup. Discord puts every new role at the bottom of the list, so
creating Mod → Admin → Controller used to leave Bot Controller LOWEST in the hierarchy, which broke
moderation and role assignment for Controllers. order_staff_roles() fixes that, also for old servers.
"""

from __future__ import annotations

import logging

import discord

from database import get_db

log = logging.getLogger("zerox.staff")
db = get_db()

# Lowest → highest
STAFF_ROLES: tuple[tuple[str, discord.Colour], ...] = (
    ("Bot Mod", discord.Colour.blue()),
    ("Bot Admin", discord.Colour.green()),
    ("Bot Controller", discord.Colour.gold()),
)


def find_staff_role(guild: discord.Guild, name: str) -> discord.Role | None:
    """The role for a staff tier: cached id if it still exists, otherwise a case-insensitive name match."""
    cached = db.get_guild_roles(guild.id)
    idx = [n for n, _ in STAFF_ROLES].index(name)
    if cached and cached[idx]:
        role = guild.get_role(int(cached[idx]))
        if role is not None:
            return role
    want = name.strip().lower()
    matches = [r for r in guild.roles if r.name.strip().lower() == want]
    return max(matches, key=lambda r: r.position) if matches else None


async def order_staff_roles(guild: discord.Guild) -> bool:
    """Make sure Bot Controller > Bot Admin > Bot Mod, reusing the slots they already occupy."""
    roles = [find_staff_role(guild, n) for n, _ in STAFF_ROLES]
    present = [r for r in roles if r is not None]
    if len(present) < 2:
        return True
    if all(a.position < b.position for a, b in zip(present, present[1:])):
        return True  # already in the right order
    me = guild.me
    if me is None or not (me.guild_permissions.manage_roles or me.guild_permissions.administrator):
        log.warning("Staff roles are out of order in %s but I can't reorder them (need Manage Roles)", guild.id)
        return False
    if any(r >= me.top_role for r in present):
        log.warning("Staff roles in %s sit above my role — move my role higher so I can order them", guild.id)
        return False
    slots = sorted(r.position for r in present)
    try:
        await guild.edit_role_positions(
            positions={r: p for r, p in zip(present, slots)}, reason="ZeroX: order staff roles Mod < Admin < Controller"
        )
        log.info("Reordered staff roles in %s (%s)", guild.name, guild.id)
        return True
    except discord.HTTPException:
        log.exception("Could not reorder staff roles in %s", guild.id)
        return False


async def ensure_staff_roles(guild: discord.Guild, *, reason: str = "ZeroX setup") -> dict[str, discord.Role | None]:
    """Find or create Bot Mod / Bot Admin / Bot Controller, cache their ids and put them in order."""
    resolved: dict[str, discord.Role | None] = {}
    for name, colour in STAFF_ROLES:
        role = find_staff_role(guild, name)
        if role is None:
            try:
                role = await guild.create_role(name=name, colour=colour, hoist=True, reason=reason)
            except discord.HTTPException:
                log.warning("Failed to create role %r in guild %s", name, guild.id)
                role = None
        resolved[name] = role
    db.set_guild_roles(
        guild.id,
        *(resolved[n].id if resolved[n] else None for n, _ in STAFF_ROLES),
    )
    await order_staff_roles(guild)
    return resolved
