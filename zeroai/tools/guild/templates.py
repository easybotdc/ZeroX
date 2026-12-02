"""Server layout backup and restoration (templates).

A template stores roles (perms, colour, hoist…) and channels (type, category, topic,
slowmode, nsfw, and role permission overwrites) so a restore rebuilds private channels
as private. Restores that create many objects run in the background and report back.
"""

from __future__ import annotations

import json
import logging
from typing import Any

import discord

from zeroai.storage.db import db
from zeroai.tools.common import parse_bool, result_json, spawn_background
from zeroai.tools.perms import bot_member, refuse

log = logging.getLogger("zeroai.tools.guild.templates")

_TEMPLATE_VERSION = 2
# Restores bigger than this run in the background (they'd blow the per-tool timeout)
_INLINE_LIMIT = 8


def _overwrites_dict(c: discord.abc.GuildChannel) -> dict[str, dict[str, list[str]]]:
    """Role overwrites keyed by role name ("@everyone" for the default role). Members are skipped."""
    out: dict[str, dict[str, list[str]]] = {}
    for target, ow in c.overwrites.items():
        if not isinstance(target, discord.Role) or target.managed:
            continue
        allow, deny = ow.pair()
        out["@everyone" if target.is_default() else target.name] = {
            "allow": [p for p, v in allow if v],
            "deny": [p for p, v in deny if v],
        }
    return out


def _channel_dict(c: discord.abc.GuildChannel) -> dict[str, Any]:
    category = getattr(c, "category", None)
    return {
        "name": c.name,
        "type": str(c.type).replace("ChannelType.", ""),
        "category": category.name if category is not None else None,
        "position": c.position,
        "topic": getattr(c, "topic", None),
        "slowmode": getattr(c, "slowmode_delay", 0) or 0,
        "nsfw": bool(getattr(c, "nsfw", False)),
        "user_limit": getattr(c, "user_limit", None),
        "synced": bool(getattr(c, "permissions_synced", False)),
        "overwrites": _overwrites_dict(c),
    }


def _role_dict(r: discord.Role) -> dict[str, Any]:
    return {
        "name": r.name,
        "color": r.color.value if r.color else 0,
        "hoist": r.hoist,
        "mentionable": r.mentionable,
        "position": r.position,
        "permissions": r.permissions.value,
    }


async def save_server_template(
    guild: discord.Guild,
    name: str | None = None,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Save the server's channel and role layout as a named template in SQLite."""
    if requester is None:
        return refuse("internal: missing requester")
    clean_name = (name or "").strip().lower()[:64]
    if not clean_name:
        return refuse("template name is required (e.g. backup_v1, community_base)")

    channels = [_channel_dict(c) for c in sorted(guild.channels, key=lambda c: c.position)]
    roles = [_role_dict(r) for r in guild.roles if not r.managed and not r.is_default()]
    everyone = guild.default_role

    data = {
        "version": _TEMPLATE_VERSION,
        "guild_name": guild.name,
        "everyone_permissions": everyone.permissions.value,
        "channel_count": len(channels),
        "role_count": len(roles),
        "channels": channels,
        "roles": roles,
    }
    await db.a_save_template(guild.id, clean_name, json.dumps(data, ensure_ascii=False), created_by=requester.id)
    return result_json(
        True,
        action="save_server_template",
        name=clean_name,
        channels_saved=len(channels),
        roles_saved=len(roles),
    )


async def list_server_templates(
    guild: discord.Guild,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """List all saved server layout templates."""
    templates = await db.a_list_templates(guild.id)
    return result_json(True, action="list_server_templates", count=len(templates), templates=templates)


def _build_overwrites(
    guild: discord.Guild,
    saved: dict[str, Any] | None,
) -> dict[Any, discord.PermissionOverwrite]:
    out: dict[Any, discord.PermissionOverwrite] = {}
    roles_by_name = {r.name: r for r in guild.roles}
    for role_name, bits in (saved or {}).items():
        role = guild.default_role if role_name == "@everyone" else roles_by_name.get(role_name)
        if role is None or not isinstance(bits, dict):
            continue
        allow = discord.Permissions.none()
        deny = discord.Permissions.none()
        for p in bits.get("allow") or []:
            if hasattr(allow, p):
                setattr(allow, p, True)
        for p in bits.get("deny") or []:
            if hasattr(deny, p):
                setattr(deny, p, True)
        out[role] = discord.PermissionOverwrite.from_pair(allow, deny)
    # Always keep the bot able to see/manage what it creates
    me = bot_member(guild)
    if me is not None and out:
        out[me] = discord.PermissionOverwrite(view_channel=True, manage_channels=True, send_messages=True, connect=True)
    return out


async def _create_channel(
    guild: discord.Guild,
    c: dict[str, Any],
    category: discord.CategoryChannel | None,
    reason: str,
) -> discord.abc.GuildChannel:
    kind = str(c.get("type") or "text").lower()
    overwrites = _build_overwrites(guild, c.get("overwrites"))
    common: dict[str, Any] = {"name": c["name"], "reason": reason}
    if overwrites:
        common["overwrites"] = overwrites
    if kind in {"category", "4"}:
        return await guild.create_category(**common)
    common["category"] = category
    if kind in {"voice", "2"}:
        if c.get("user_limit"):
            common["user_limit"] = int(c["user_limit"])
        return await guild.create_voice_channel(**common)
    if kind in {"stage_voice", "stage", "13"}:
        return await guild.create_stage_channel(**common, topic=c.get("topic") or c["name"])
    if kind in {"forum", "15"}:
        return await guild.create_forum_channel(**common, topic=c.get("topic") or "", nsfw=bool(c.get("nsfw")))
    ch = await guild.create_text_channel(
        **common,
        topic=str(c.get("topic") or ""),
        slowmode_delay=int(c.get("slowmode") or 0),
        nsfw=bool(c.get("nsfw")),
    )
    if kind in {"news", "5"} and "COMMUNITY" in {str(f).upper() for f in guild.features}:
        try:
            ch = await ch.edit(type=discord.ChannelType.news, reason=reason) or ch
        except discord.HTTPException:
            pass
    return ch


async def _restore(
    guild: discord.Guild,
    clean_name: str,
    missing_roles: list[dict[str, Any]],
    missing_channels: list[dict[str, Any]],
    report_to: Any = None,
) -> tuple[list[str], list[str], list[str]]:
    reason = f"ZeroX restore_template {clean_name}"
    me = bot_member(guild)
    created_roles: list[str] = []
    created_channels: list[str] = []
    errors: list[str] = []

    for r in missing_roles:
        perms = discord.Permissions(int(r.get("permissions") or 0))
        if perms.administrator and (me is None or not me.guild_permissions.administrator):
            errors.append(f"@{r['name']}: needs Administrator (bot doesn't have it)")
            continue
        try:
            new_r = await guild.create_role(
                name=r["name"],
                colour=discord.Colour(int(r.get("color") or 0)),
                hoist=bool(r.get("hoist")),
                mentionable=bool(r.get("mentionable")),
                permissions=perms,
                reason=reason,
            )
            created_roles.append(new_r.name)
        except discord.HTTPException as exc:
            errors.append(f"@{r['name']}: {exc}")

    category_map: dict[str, discord.CategoryChannel] = {c.name.lower(): c for c in guild.categories}
    cats = [c for c in missing_channels if str(c.get("type")) in {"category", "4"}]
    rest = [c for c in missing_channels if str(c.get("type")) not in {"category", "4"}]
    for c in cats + rest:
        target_cat = category_map.get((c.get("category") or "").lower())
        try:
            new_ch = await _create_channel(guild, c, target_cat, reason)
            if isinstance(new_ch, discord.CategoryChannel):
                category_map[new_ch.name.lower()] = new_ch
            created_channels.append(new_ch.name)
        except discord.HTTPException as exc:
            errors.append(f"#{c['name']}: {exc}")

    if report_to is not None and hasattr(report_to, "send"):
        text = f"🧱 template `{clean_name}` restored: {len(created_roles)} role(s), {len(created_channels)} channel(s)"
        if errors:
            text += f" · {len(errors)} error(s): " + "; ".join(errors[:3])
        try:
            await report_to.send(text[:2000], allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            pass
    return created_roles, created_channels, errors


async def restore_server_template(
    guild: discord.Guild,
    name: str | None = None,
    dry_run: bool | str | None = True,
    *,
    requester: discord.Member | None = None,
    current_channel: Any = None,
    **_: Any,
) -> str:
    """Recreate missing roles and channels from a template. Defaults to dry_run=true for safety."""
    if requester is None:
        return refuse("internal: missing requester")
    clean_name = (name or "").strip().lower()
    if not clean_name:
        return refuse("template name is required")

    row = await db.a_get_template(guild.id, clean_name)
    if not row:
        return refuse(f"template {clean_name!r} not found")
    try:
        data = json.loads(row["data_json"])
    except (json.JSONDecodeError, TypeError):
        return refuse("template data was corrupted")

    current_role_names = {r.name.lower() for r in guild.roles}
    current_channel_keys = {(c.name.lower(), str(c.type).replace("ChannelType.", "")) for c in guild.channels}
    missing_roles = [r for r in data.get("roles", []) if r["name"].lower() not in current_role_names]
    missing_channels = [
        c
        for c in data.get("channels", [])
        if (c["name"].lower(), str(c.get("type") or "text")) not in current_channel_keys
    ]

    if bool(parse_bool(dry_run, True)):
        return result_json(
            True,
            action="restore_server_template",
            dry_run=True,
            template=clean_name,
            missing_roles=[r["name"] for r in missing_roles][:50],
            missing_channels=[c["name"] for c in missing_channels][:50],
            note="Set dry_run=false to actually create the missing roles and channels.",
        )

    me = bot_member(guild)
    if me is None or not (
        me.guild_permissions.administrator
        or (me.guild_permissions.manage_roles and me.guild_permissions.manage_channels)
    ):
        return refuse("bot lacks Manage Roles and Manage Channels permissions to restore template")

    total = len(missing_roles) + len(missing_channels)
    if total == 0:
        return result_json(True, action="restore_server_template", template=clean_name, nothing_missing=True)
    if total > _INLINE_LIMIT:
        spawn_background(
            _restore(guild, clean_name, missing_roles, missing_channels, report_to=current_channel),
            name=f"zeroai-template-{guild.id}",
        )
        return result_json(
            True,
            action="restore_server_template",
            template=clean_name,
            started_in_background=True,
            roles_to_create=len(missing_roles),
            channels_to_create=len(missing_channels),
            hint="restoring in the background — I'll post here when it's done",
        )

    created_roles, created_channels, errors = await _restore(guild, clean_name, missing_roles, missing_channels)
    return result_json(
        True,
        action="restore_server_template",
        dry_run=False,
        template=clean_name,
        created_roles=created_roles,
        created_channels=created_channels,
        errors=errors[:10] or None,
    )


async def delete_server_template(
    guild: discord.Guild,
    name: str | None = None,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Delete a saved template."""
    if requester is None:
        return refuse("internal: missing requester")
    clean_name = (name or "").strip().lower()
    if not clean_name:
        return refuse("template name is required")

    deleted = await db.a_delete_template(guild.id, clean_name)
    if not deleted:
        return refuse(f"template {clean_name!r} not found")
    return result_json(True, action="delete_server_template", name=clean_name)


async def diff_server_template(guild: discord.Guild, name: str | None = None, **_: Any) -> str:
    """Compare the server right now with a saved template: what's missing, what's new."""
    row = await db.a_get_template(guild.id, (name or "").strip().lower())
    if not row:
        return refuse("template not found (see list_server_templates)")
    data = json.loads(row["data_json"])
    t_roles = {r["name"].lower() for r in data.get("roles", [])}
    t_chans = {c["name"].lower() for c in data.get("channels", [])}
    now_roles = {r.name.lower() for r in guild.roles if not r.is_default() and not r.managed}
    now_chans = {c.name.lower() for c in guild.channels}
    perm_changed = []
    for r in data.get("roles", []):
        live = discord.utils.get(guild.roles, name=r["name"])
        if live is not None and int(r.get("permissions", 0)) != live.permissions.value:
            perm_changed.append(r["name"])
    return result_json(
        True,
        action="diff_server_template",
        template=row["name"],
        missing_roles=sorted(t_roles - now_roles)[:40],
        new_roles=sorted(now_roles - t_roles)[:40],
        missing_channels=sorted(t_chans - now_chans)[:40],
        new_channels=sorted(now_chans - t_chans)[:40],
        roles_with_changed_permissions=perm_changed[:40],
    )
