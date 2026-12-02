"""Role management tools."""

from __future__ import annotations

from typing import Any

import discord

from zeroai.tools.common import (
    BULK_INLINE_MAX,
    bulk_member_job,
    normalize_perm_name,
    parse_bool,
    parse_color,
    result_json,
    spawn_background,
)
from zeroai.tools.perms import (
    bot_member,
    can_manage_member,
    can_manage_role,
    can_rank_member,
    refuse,
)
from zeroai.utils.resolve import resolve_member, resolve_role


def _parse_role_perm_names(raw: str | None) -> tuple[list[str] | None, str | None]:
    if not raw or not str(raw).strip():
        return [], None
    out: list[str] = []
    for part in str(raw).replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        canon = normalize_perm_name(part)
        if canon is None:
            key = part.lower().replace(" ", "_").replace("-", "_")
            if key in {"admin", "administrator"}:
                canon = "administrator"
            elif hasattr(discord.Permissions(), key):
                canon = key
            else:
                return None, f"unknown permission: {part}"
        out.append(canon)
    return out, None


def _perms_from_names(names: list[str], base: discord.Permissions | None = None) -> discord.Permissions:
    perms = discord.Permissions(base.value) if base is not None else discord.Permissions.none()
    for p in names:
        if hasattr(perms, p):
            setattr(perms, p, True)
    return perms


def _role_payload(role: discord.Role) -> dict[str, Any]:
    return {
        "id": str(role.id),
        "name": role.name,
        "position": role.position,
        "color": str(role.color),
        "hoist": role.hoist,
        "mentionable": role.mentionable,
        "administrator": bool(role.permissions.administrator),
        "mention": role.mention,
    }


async def create_role(
    guild: discord.Guild,
    name: str | None = None,
    color: str | int | None = None,
    hoist: bool | str | None = None,
    mentionable: bool | str | None = None,
    permissions: str | None = None,
    **_: Any,
) -> str:
    if not name or not str(name).strip():
        return refuse("role name is required")

    me = bot_member(guild)
    if me is None or not (me.guild_permissions.manage_roles or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Roles")

    kwargs: dict[str, Any] = {"name": str(name).strip()[:100], "reason": "ZeroX create_role"}
    colour = parse_color(color)
    if colour is not None:
        kwargs["colour"] = colour
    h = parse_bool(hoist)
    if h is not None:
        kwargs["hoist"] = h
    m = parse_bool(mentionable)
    if m is not None:
        kwargs["mentionable"] = m
    perm_names, err = _parse_role_perm_names(permissions)
    if err:
        return refuse(err)
    if perm_names:
        if "administrator" in perm_names and not me.guild_permissions.administrator:
            return refuse("bot needs Administrator itself to create an Administrator role")
        kwargs["permissions"] = _perms_from_names(perm_names)

    try:
        role = await guild.create_role(**kwargs)
    except discord.Forbidden:
        return refuse("bot forbidden from creating roles")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    return result_json(True, action="create_role", **_role_payload(role))


async def delete_role(
    guild: discord.Guild,
    role: str | None = None,
    reason: str | None = None,
    **_: Any,
) -> str:
    r = resolve_role(guild, role)
    if r is None:
        return refuse("role not found")
    if r.is_default():
        return refuse("cannot delete @everyone")
    if r.managed:
        return refuse("cannot delete managed/integration roles")

    ok, why = can_manage_role(guild, r)
    if not ok:
        return refuse(why)

    payload = _role_payload(r)
    try:
        await r.delete(reason=reason or "ZeroX delete_role")
    except discord.Forbidden:
        return refuse("bot forbidden from deleting that role")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    return result_json(True, action="delete_role", **payload)


async def edit_role(
    guild: discord.Guild,
    role: str | None = None,
    name: str | None = None,
    color: str | int | None = None,
    hoist: bool | str | None = None,
    mentionable: bool | str | None = None,
    **_: Any,
) -> str:
    r = resolve_role(guild, role)
    if r is None:
        return refuse("role not found")
    if r.is_default() and name:
        return refuse("cannot rename @everyone")

    ok, why = can_manage_role(guild, r)
    if not ok and not r.is_default():
        return refuse(why)

    options: dict[str, Any] = {}
    if name is not None and str(name).strip():
        options["name"] = str(name).strip()[:100]
    colour = parse_color(color)
    if colour is not None:
        options["colour"] = colour
    h = parse_bool(hoist)
    if h is not None:
        options["hoist"] = h
    m = parse_bool(mentionable)
    if m is not None:
        options["mentionable"] = m

    if not options:
        return refuse("nothing to edit")

    previous: dict[str, Any] = {}
    for key in options:
        val = getattr(r, key, None)
        previous[key] = val.value if isinstance(val, discord.Colour) else val

    try:
        updated = await r.edit(**options, reason="ZeroX edit_role")
        target = updated or r
    except discord.Forbidden:
        return refuse("bot forbidden from editing that role")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    return result_json(
        True, action="edit_role", **_role_payload(target), updated=list(options.keys()), previous=previous
    )


async def rank(
    guild: discord.Guild,
    member: str | None = None,
    role: str | None = None,
    reason: str | None = None,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    if requester is None:
        return refuse("internal: missing requester")

    target = await resolve_member(guild, member)
    if target is None:
        return refuse("member not found")

    ok, why = can_rank_member(guild, requester, target)
    if not ok:
        return refuse(why)

    r = resolve_role(guild, role)
    if r is None:
        return refuse("role not found")
    if r.is_default():
        return refuse("@everyone is already on everyone")
    if r.managed:
        return refuse("cannot assign managed/integration roles")

    ok, why = can_manage_role(guild, r)
    if not ok:
        return refuse(why)

    me = bot_member(guild)
    if me is None or not (me.guild_permissions.manage_roles or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Roles")

    if r.permissions.administrator and not me.guild_permissions.administrator:
        return refuse("bot needs Administrator itself to assign Administrator roles")

    try:
        await target.add_roles(r, reason=reason or f"ZeroX rank by {requester}")
    except discord.Forbidden:
        return refuse("bot forbidden from adding that role")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    return result_json(
        True,
        action="rank",
        member=str(target),
        member_id=str(target.id),
        role=r.name,
        role_id=str(r.id),
    )


async def unrank(
    guild: discord.Guild,
    member: str | None = None,
    role: str | None = None,
    reason: str | None = None,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    if requester is None:
        return refuse("internal: missing requester")

    target = await resolve_member(guild, member)
    if target is None:
        return refuse("member not found")

    # Taking roles off staff is allowed, but not off staff at/above the requester (see can_manage_member)
    ok, why = can_manage_member(guild, requester, target, action="unrank")
    if not ok:
        return refuse(why)

    r = resolve_role(guild, role)
    if r is None:
        return refuse("role not found")
    if r.is_default():
        return refuse("cannot remove @everyone")
    if r.managed:
        return refuse("cannot remove managed/integration roles")

    ok, why = can_manage_role(guild, r)
    if not ok:
        return refuse(why)

    try:
        await target.remove_roles(r, reason=reason or f"ZeroX unrank by {requester}")
    except discord.Forbidden:
        return refuse("bot forbidden from removing that role")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    return result_json(
        True,
        action="unrank",
        member=str(target),
        member_id=str(target.id),
        role=r.name,
        role_id=str(r.id),
    )


async def move_role(
    guild: discord.Guild,
    role: str | None = None,
    position: int | str | None = None,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    r = resolve_role(guild, role)
    if r is None:
        return refuse("role not found")
    if r.is_default():
        return refuse("cannot move @everyone")
    ok, why = can_manage_role(guild, r)
    if not ok:
        return refuse(why)
    try:
        pos = int(position)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return refuse("position must be an integer")
    me = bot_member(guild)
    if me is None or not (me.guild_permissions.manage_roles or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Roles")
    if pos >= me.top_role.position and guild.owner_id != me.id:
        return refuse("cannot move a role to/above the bot's top role")
    if requester is not None and guild.owner_id != requester.id and pos >= requester.top_role.position:
        return refuse("cannot move a role to/above your own top role")
    try:
        # py-cord returns a new Role; the original object keeps the old position
        updated = await r.edit(position=pos, reason="ZeroX move_role")
    except discord.Forbidden:
        return refuse("bot forbidden from moving that role")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")
    final = updated or r
    return result_json(True, action="move_role", **_role_payload(final), position=final.position)


async def set_role_permissions(
    guild: discord.Guild,
    role: str | None = None,
    allow: str | None = None,
    deny: str | None = None,
    **_: Any,
) -> str:
    """Enable/disable named permission flags on a role (guild-wide), including Administrator."""
    r = resolve_role(guild, role)
    if r is None:
        return refuse("role not found")
    if r.is_default():
        return refuse("edit @everyone carefully via Discord UI — blocked here for safety")
    ok, why = can_manage_role(guild, r)
    if not ok:
        return refuse(why)

    allow_list, err = _parse_role_perm_names(allow)
    if err:
        return refuse(err)
    deny_list, err = _parse_role_perm_names(deny)
    if err:
        return refuse(err)
    if not allow_list and not deny_list:
        return refuse("provide allow and/or deny permission names")

    me = bot_member(guild)
    granting_admin = "administrator" in (allow_list or [])
    if granting_admin and (me is None or not me.guild_permissions.administrator):
        return refuse("bot needs Administrator itself to grant Administrator on a role")

    perms = discord.Permissions(r.permissions.value)
    updated: list[str] = []
    for p in allow_list or []:
        if not hasattr(perms, p):
            return refuse(f"unknown permission: {p}")
        setattr(perms, p, True)
        updated.append(f"+{p}")
    for p in deny_list or []:
        if not hasattr(perms, p):
            return refuse(f"unknown permission: {p}")
        setattr(perms, p, False)
        updated.append(f"-{p}")

    previous_value = r.permissions.value
    try:
        await r.edit(permissions=perms, reason="ZeroX set_role_permissions")
    except discord.Forbidden:
        return refuse("bot forbidden from editing that role's permissions")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    return result_json(
        True,
        action="set_role_permissions",
        role=r.name,
        role_id=str(r.id),
        id=str(r.id),
        updated=updated,
        previous={"permissions": previous_value},
    )


async def copy_role(
    guild: discord.Guild,
    role: str | None = None,
    name: str | None = None,
    **_: Any,
) -> str:
    r = resolve_role(guild, role)
    if r is None:
        return refuse("role not found")
    ok, why = can_manage_role(guild, r)
    if not ok and not r.is_default():
        return refuse(why)
    me = bot_member(guild)
    if me is None or not (me.guild_permissions.manage_roles or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Roles")
    if r.permissions.administrator and not me.guild_permissions.administrator:
        return refuse("bot needs Administrator itself to copy an Administrator role")
    new_name = (str(name).strip() if name else f"{r.name} copy")[:100]
    try:
        created = await guild.create_role(
            name=new_name,
            permissions=r.permissions,
            colour=r.colour,
            hoist=r.hoist,
            mentionable=r.mentionable,
            reason="ZeroX copy_role",
        )
    except discord.Forbidden:
        return refuse("bot forbidden from creating roles")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")
    return result_json(True, action="copy_role", source=r.name, **_role_payload(created))


async def mass_rank(
    guild: discord.Guild,
    role: str | None = None,
    members: str | list[str] | None = None,
    reason: str | None = None,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Assign a role to multiple members (comma-separated). Skips failures."""
    if requester is None:
        return refuse("internal: missing requester")
    r = resolve_role(guild, role)
    if r is None:
        return refuse("role not found")
    if r.managed:
        return refuse("cannot assign managed/integration roles")
    me = bot_member(guild)
    if r.permissions.administrator and (me is None or not me.guild_permissions.administrator):
        return refuse("bot needs Administrator itself to assign Administrator roles")
    ok, why = can_manage_role(guild, r)
    if not ok:
        return refuse(why)

    if isinstance(members, str):
        names = [p.strip() for p in members.replace(";", ",").split(",") if p.strip()]
    elif isinstance(members, list):
        names = [str(m).strip() for m in members if str(m).strip()]
    else:
        return refuse("members required (comma-separated names/mentions/ids)")

    names = list(dict.fromkeys(names))
    if not names:
        return refuse("no members provided")
    if len(names) > 25:
        return refuse("max 25 members per mass_rank call")

    added: list[str] = []
    errors: list[str] = []
    for name in names:
        target = await resolve_member(guild, name)
        if target is None:
            errors.append(f"{name}: not found")
            continue
        ok, why = can_rank_member(guild, requester, target)
        if not ok:
            errors.append(f"{name}: {why}")
            continue
        try:
            await target.add_roles(r, reason=reason or f"ZeroX mass_rank by {requester}")
            added.append(str(target))
        except (discord.Forbidden, discord.HTTPException) as exc:
            errors.append(f"{name}: {exc}")

    if not added:
        return refuse("could not rank anyone: " + "; ".join(errors[:5]))
    return result_json(
        True,
        action="mass_rank",
        role=r.name,
        added=added,
        added_count=len(added),
        errors=errors or None,
    )


async def clean_empty_roles(
    guild: discord.Guild,
    dry_run: bool | str | None = True,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Find and delete roles that have 0 members assigned. Default dry_run=true for safety."""
    if requester is None:
        return refuse("internal: missing requester")

    is_dry = bool(parse_bool(dry_run, True))
    me = bot_member(guild)
    if me is None or not (me.guild_permissions.manage_roles or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Roles")

    empty_roles = [
        r for r in guild.roles
        if len(r.members) == 0 and not r.managed and not r.is_default() and r < me.top_role
    ]

    if is_dry:
        return result_json(
            True,
            action="clean_empty_roles",
            dry_run=True,
            count=len(empty_roles),
            empty_roles=[r.name for r in empty_roles],
            hint="pass dry_run=false to delete these empty roles",
        )

    deleted = []
    failed = []
    # Cap at 15 to avoid hitting harsh Discord rate limits
    for r in empty_roles[:15]:
        try:
            name = r.name
            await r.delete(reason=f"Deleted empty role by {requester}")
            deleted.append(name)
        except Exception:
            failed.append(r.name)

    return result_json(
        True,
        action="clean_empty_roles",
        deleted_count=len(deleted),
        deleted=deleted,
        failed=failed or None,
        remaining_empty=max(0, len(empty_roles) - len(deleted)),
    )


async def compare_roles(
    guild: discord.Guild,
    role_a: str | None = None,
    role_b: str | None = None,
    **_: Any,
) -> str:
    """Compare two roles: member count, color, position, and permission differences."""
    ra = resolve_role(guild, role_a)
    rb = resolve_role(guild, role_b)
    if ra is None:
        return refuse("role_a not found")
    if rb is None:
        return refuse("role_b not found")

    perms_a = {name for name, val in ra.permissions if val}
    perms_b = {name for name, val in rb.permissions if val}

    only_in_a = sorted(perms_a - perms_b)
    only_in_b = sorted(perms_b - perms_a)
    shared = sorted(perms_a & perms_b)

    return result_json(
        True,
        action="compare_roles",
        role_a={
            "name": ra.name,
            "id": str(ra.id),
            "members": len(ra.members),
            "position": ra.position,
            "color": str(ra.color),
            "unique_permission_count": len(only_in_a),
            "unique_permissions": only_in_a[:10],
        },
        role_b={
            "name": rb.name,
            "id": str(rb.id),
            "members": len(rb.members),
            "position": rb.position,
            "color": str(rb.color),
            "unique_permission_count": len(only_in_b),
            "unique_permissions": only_in_b[:10],
        },
        shared_permission_count=len(shared),
    )


async def clone_role_permissions(
    guild: discord.Guild,
    source_role: str | None = None,
    target_role: str | None = None,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Copy all permissions from source_role to target_role."""
    if requester is None:
        return refuse("internal: missing requester")
    src = resolve_role(guild, source_role)
    dst = resolve_role(guild, target_role)
    if src is None:
        return refuse("source_role not found")
    if dst is None:
        return refuse("target_role not found")

    ok, why = can_manage_role(guild, dst)
    if not ok:
        return refuse(why)
    if dst >= requester.top_role and guild.owner_id != requester.id:
        return refuse("your top role must be above the target role")

    me = bot_member(guild)
    if me is None or not (me.guild_permissions.manage_roles or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Roles")

    if src.permissions.administrator and not me.guild_permissions.administrator:
        return refuse("cannot clone Administrator permission: bot lacks Administrator")

    try:
        await dst.edit(permissions=src.permissions, reason=f"Cloned permissions from {src.name} by {requester}")
    except (discord.Forbidden, discord.HTTPException) as exc:
        return refuse(f"discord error: {exc}")

    return result_json(
        True,
        action="clone_role_permissions",
        source_role=src.name,
        target_role=dst.name,
        permissions_applied=src.permissions.value,
    )


async def bulk_role_add(
    guild: discord.Guild,
    role_to_add: str | None = None,
    filter_has_role: str | None = None,
    filter_no_roles: bool | str = False,
    dry_run: bool | str = True,
    *,
    requester: discord.Member | None = None,
    current_channel: Any = None,
    **_: Any,
) -> str:
    """Add a role to all members matching filter criteria (e.g. all members with another role, or with no roles)."""
    if requester is None:
        return refuse("internal: missing requester")
    target_role = resolve_role(guild, role_to_add)
    if target_role is None:
        return refuse("role_to_add not found")

    ok, why = can_manage_role(guild, target_role)
    if not ok:
        return refuse(why)
    if target_role >= requester.top_role and guild.owner_id != requester.id:
        return refuse("your top role must be above the target role")

    has_role = resolve_role(guild, filter_has_role) if filter_has_role else None
    no_roles_only = parse_bool(filter_no_roles) or False
    is_dry = parse_bool(dry_run)
    if is_dry is None:
        is_dry = True

    candidates: list[discord.Member] = []
    for m in guild.members:
        if m.bot or target_role in m.roles:
            continue
        if has_role and has_role not in m.roles:
            continue
        if no_roles_only and len([r for r in m.roles if not r.is_default()]) > 0:
            continue
        candidates.append(m)

    if is_dry:
        return result_json(
            True,
            action="bulk_role_add",
            dry_run=True,
            role=target_role.name,
            matched_count=len(candidates),
            sample=[str(m) for m in candidates[:15]],
            message=f"Dry run: {len(candidates)} members would receive role '{target_role.name}'. Run with dry_run=false to execute.",
        )

    async def _add(m: discord.Member) -> None:
        await m.add_roles(target_role, reason=f"Bulk role add by {requester}")

    if len(candidates) > BULK_INLINE_MAX:
        spawn_background(
            bulk_member_job(
                candidates, _add, label=f"bulk add @{target_role.name}", report_to=current_channel
            ),
            name=f"zeroai-bulk-add-{guild.id}",
        )
        return result_json(
            True,
            action="bulk_role_add",
            role=target_role.name,
            started_in_background=True,
            members=len(candidates),
            hint="running in the background — I'll post in this channel when it's done",
        )

    added, failed = await bulk_member_job(candidates, _add, label="bulk add", delay=0.1)
    return result_json(
        True,
        action="bulk_role_add",
        dry_run=False,
        role=target_role.name,
        added_count=added,
        failed_count=failed,
    )


async def bulk_role_remove(
    guild: discord.Guild,
    role_to_remove: str | None = None,
    dry_run: bool | str = True,
    *,
    requester: discord.Member | None = None,
    current_channel: Any = None,
    **_: Any,
) -> str:
    """Remove a role from all members who currently have it."""
    if requester is None:
        return refuse("internal: missing requester")
    target_role = resolve_role(guild, role_to_remove)
    if target_role is None:
        return refuse("role_to_remove not found")

    ok, why = can_manage_role(guild, target_role)
    if not ok:
        return refuse(why)
    if target_role >= requester.top_role and guild.owner_id != requester.id:
        return refuse("your top role must be above the target role")

    is_dry = parse_bool(dry_run)
    if is_dry is None:
        is_dry = True

    holders = [m for m in guild.members if target_role in m.roles]

    if is_dry:
        return result_json(
            True,
            action="bulk_role_remove",
            dry_run=True,
            role=target_role.name,
            matched_count=len(holders),
            sample=[str(m) for m in holders[:15]],
            message=f"Dry run: role '{target_role.name}' would be removed from {len(holders)} members. Run with dry_run=false to execute.",
        )

    async def _remove(m: discord.Member) -> None:
        await m.remove_roles(target_role, reason=f"Bulk role remove by {requester}")

    if len(holders) > BULK_INLINE_MAX:
        spawn_background(
            bulk_member_job(
                holders, _remove, label=f"bulk remove @{target_role.name}", report_to=current_channel
            ),
            name=f"zeroai-bulk-remove-{guild.id}",
        )
        return result_json(
            True,
            action="bulk_role_remove",
            role=target_role.name,
            started_in_background=True,
            members=len(holders),
            hint="running in the background — I'll post in this channel when it's done",
        )

    removed, failed = await bulk_member_job(holders, _remove, label="bulk remove", delay=0.1)
    return result_json(
        True,
        action="bulk_role_remove",
        dry_run=False,
        role=target_role.name,
        removed_count=removed,
        failed_count=failed,
    )


