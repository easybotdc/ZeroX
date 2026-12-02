"""Housekeeping tools: clone a whole category, find duplicate roles, archive stale threads,
and apply a nickname pattern to everyone in a role. Bulk changes default to dry_run."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

import discord

from zeroai.tools.common import result_json, soft_rate_pause
from zeroai.tools.perms import can_change_nickname, refuse
from zeroai.utils.resolve import resolve_channel, resolve_role


async def clone_category(
    guild: discord.Guild,
    category: str = "",
    new_name: str = "",
    **_: Any,
) -> str:
    """Duplicate a category with all its channels, topics, slowmode and permission overwrites."""
    src = resolve_channel(guild, category)
    if not isinstance(src, discord.CategoryChannel):
        return refuse(f"category {category!r} not found")
    me = guild.me
    if me is None or not (me.guild_permissions.manage_channels or me.guild_permissions.administrator):
        return refuse("I need Manage Channels")
    name = (new_name or f"{src.name} copy").strip()[:100]
    new_cat = await guild.create_category(name=name, overwrites=src.overwrites, reason="ZeroX clone_category")
    made: list[str] = []
    failed: list[str] = []
    for ch in sorted(src.channels, key=lambda c: c.position):
        try:
            # clone() copies overwrites/topic/slowmode but keeps the original category: move the copy
            clone = await ch.clone(name=ch.name, reason="ZeroX clone_category")
            await clone.edit(category=new_cat, sync_permissions=False)
            made.append(ch.name)
        except discord.HTTPException as exc:
            failed.append(f"{ch.name}: {exc}")
        await soft_rate_pause()
    return result_json(
        not failed or bool(made),
        action="clone_category",
        category=new_cat.name,
        category_id=str(new_cat.id),
        channels=made,
        failed=failed[:10],
    )


async def find_duplicate_roles(guild: discord.Guild, **_: Any) -> str:
    """Roles that share a name, or share the exact same permissions + colour (cleanup candidates)."""
    roles = [r for r in guild.roles if not r.is_default() and not r.managed]
    by_name: dict[str, list[discord.Role]] = defaultdict(list)
    by_shape: dict[tuple[int, int], list[discord.Role]] = defaultdict(list)
    for r in roles:
        by_name[r.name.strip().lower()].append(r)
        by_shape[(r.permissions.value, r.colour.value)].append(r)

    def fmt(group: list[discord.Role]) -> list[dict[str, Any]]:
        return [{"role": r.name, "id": str(r.id), "members": len(r.members)} for r in group]

    same_name = [fmt(g) for g in by_name.values() if len(g) > 1]
    same_shape = [fmt(g) for g in by_shape.values() if len(g) > 1 and len({r.name for r in g}) > 1]
    return result_json(
        True,
        action="find_duplicate_roles",
        same_name=same_name[:20],
        same_permissions_and_colour=same_shape[:20],
        note="Nothing was changed. Empty duplicates are usually safe to delete.",
    )


async def archive_inactive_threads(
    guild: discord.Guild,
    days: int = 7,
    channel: str | None = None,
    dry_run: bool = True,
    **_: Any,
) -> str:
    """Archive active threads with no messages in the last N days (optionally in one channel)."""
    try:
        cutoff_days = max(1, min(int(days or 7), 365))
    except (TypeError, ValueError):
        cutoff_days = 7
    cutoff = datetime.now(timezone.utc) - timedelta(days=cutoff_days)
    parent = resolve_channel(guild, channel) if channel else None
    if channel and parent is None:
        return refuse(f"channel {channel!r} not found")
    threads = await guild.active_threads()
    stale: list[discord.Thread] = []
    for t in threads:
        if parent is not None and t.parent_id != parent.id:
            continue
        last_id = t.last_message_id or t.id
        if discord.utils.snowflake_time(last_id) < cutoff:
            stale.append(t)
    names = [t.name for t in stale[:100]]
    if dry_run or not stale:
        return result_json(True, action="archive_inactive_threads", dry_run=dry_run, days=cutoff_days, would_archive=names)
    done = 0
    for t in stale[:100]:
        try:
            await t.edit(archived=True, reason=f"ZeroX: inactive {cutoff_days}+ days")
            done += 1
        except discord.HTTPException:
            pass
        await soft_rate_pause()
    return result_json(True, action="archive_inactive_threads", archived=done, days=cutoff_days)


async def bulk_nickname(
    guild: discord.Guild,
    requester: discord.Member,
    role: str = "",
    pattern: str = "{name}",
    reset: bool = False,
    dry_run: bool = True,
    **_: Any,
) -> str:
    """Give everyone in a role a nickname from a pattern ({name} = their username), or reset them."""
    target_role = resolve_role(guild, role)
    if target_role is None:
        return refuse(f"role {role!r} not found")
    if not reset and "{name}" not in (pattern or ""):
        return refuse("pattern must contain {name}, e.g. '[Staff] {name}'")
    plan: list[tuple[discord.Member, str | None]] = []
    skipped: list[str] = []
    for m in target_role.members[:200]:
        if m.bot:
            continue
        ok, why = can_change_nickname(guild, requester, m)
        if not ok:
            skipped.append(f"{m.display_name}: {why}")
            continue
        new = None if reset else pattern.replace("{name}", m.global_name or m.name)[:32]
        if new != m.nick:
            plan.append((m, new))
    preview = [{"member": m.display_name, "new_nick": n or "(reset)"} for m, n in plan[:40]]
    if dry_run or not plan:
        return result_json(
            True, action="bulk_nickname", dry_run=dry_run, count=len(plan), changes=preview, skipped=skipped[:15]
        )
    done, failed = 0, 0
    for m, n in plan[:100]:
        try:
            await m.edit(nick=n, reason="ZeroX bulk_nickname")
            done += 1
        except discord.HTTPException:
            failed += 1
        await soft_rate_pause()
    return result_json(
        True, action="bulk_nickname", changed=done, failed=failed, skipped=len(skipped),
        not_done_over_limit=max(0, len(plan) - 100),
    )
