"""Self-assign role menus with real Discord components (buttons or a dropdown).

Menus survive restarts: clicks are handled from the raw interaction (custom_id
"zeroai:rm:<role_id>" for buttons, "zeroai:rms" for the dropdown) in
zeroai.bot.interactions, and every click is checked against the menu stored in SQLite.
"""

from __future__ import annotations

import json
from typing import Any

import discord

from zeroai.storage.db import db
from zeroai.tools.common import messageable, parse_message_ref, result_json
from zeroai.tools.perms import bot_member, can_manage_role, refuse, unsafe_auto_role
from zeroai.utils.resolve import resolve_channel, resolve_role

BUTTON_PREFIX = "zeroai:rm:"
SELECT_ID = "zeroai:rms"
_MAX_ROLES = 25
_STYLES = {
    "blurple": discord.ButtonStyle.primary,
    "primary": discord.ButtonStyle.primary,
    "grey": discord.ButtonStyle.secondary,
    "gray": discord.ButtonStyle.secondary,
    "secondary": discord.ButtonStyle.secondary,
    "green": discord.ButtonStyle.success,
    "success": discord.ButtonStyle.success,
    "red": discord.ButtonStyle.danger,
    "danger": discord.ButtonStyle.danger,
}


def _split(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    return [p.strip() for p in str(raw).replace(";", ",").split(",") if p.strip()]


def _build_view(roles: list[discord.Role], kind: str, color: str | None, placeholder: str | None) -> discord.ui.View:
    view = discord.ui.View(timeout=None, store=False)
    if kind == "dropdown":
        select = discord.ui.Select(
            custom_id=SELECT_ID,
            placeholder=(placeholder or "Pick your roles")[:150],
            min_values=0,
            max_values=len(roles),
            options=[discord.SelectOption(label=r.name[:100], value=str(r.id)) for r in roles],
        )
        view.add_item(select)
        return view
    style = _STYLES.get((color or "").strip().lower(), discord.ButtonStyle.secondary)
    for r in roles:
        view.add_item(discord.ui.Button(label=r.name[:80], custom_id=f"{BUTTON_PREFIX}{r.id}", style=style))
    return view


async def create_button_role_menu(
    guild: discord.Guild,
    roles: str | list[str] | None = None,
    title: str | None = "Pick your roles",
    description: str | None = None,
    channel: str | None = None,
    style: str | None = "buttons",
    color: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: Any = None,
    **_: Any,
) -> str:
    """Post a menu where members click buttons (or use a dropdown) to toggle roles."""
    if requester is None:
        return refuse("internal: missing requester")
    names = list(dict.fromkeys(_split(roles)))
    if not names:
        return refuse("roles required (comma-separated names, e.g. 'Gamer, Artist, Musician')")
    if len(names) > _MAX_ROLES:
        return refuse(f"max {_MAX_ROLES} roles per menu")

    target = messageable(resolve_channel(guild, channel, fallback=current_channel))
    if target is None:
        return refuse("channel not found / not messageable")
    me = bot_member(guild)
    if me is None or not (me.guild_permissions.manage_roles or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Roles")

    picked: list[discord.Role] = []
    for name in names:
        r = resolve_role(guild, name)
        if r is None:
            return refuse(f"role not found: {name}")
        unsafe = unsafe_auto_role(r)
        if unsafe:
            return refuse(unsafe)
        ok, why = can_manage_role(guild, r, requester)
        if not ok:
            return refuse(why)
        if r not in picked:
            picked.append(r)

    kind = "dropdown" if str(style or "").strip().lower() in {"dropdown", "select", "menu"} else "buttons"
    embed = discord.Embed(
        title=(title or "Pick your roles")[:256],
        description=(description or ("Click a button to add or remove a role." if kind == "buttons" else "Use the menu below to choose your roles."))[:4000],
        colour=discord.Colour.blurple(),
    )
    view = _build_view(picked, kind, color, title)
    try:
        msg = await target.send(embed=embed, view=view)
    except discord.Forbidden:
        return refuse("bot forbidden from posting in that channel")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")
    # store=False: clicks are handled from raw interactions (so they keep working after restarts)

    menu_id = await db.a_add_role_menu(
        guild_id=guild.id,
        channel_id=msg.channel.id,
        message_id=msg.id,
        style=kind,
        role_ids=[r.id for r in picked],
        created_by=requester.id,
    )
    return result_json(
        True,
        action="create_button_role_menu",
        menu_id=menu_id,
        style=kind,
        roles=[r.name for r in picked],
        channel_id=str(msg.channel.id),
        message_id=str(msg.id),
        jump_url=msg.jump_url,
    )


async def list_role_menus(guild: discord.Guild, **_: Any) -> str:
    rows = await db.a_list_role_menus(guild.id)
    out = []
    for r in rows:
        ids = json.loads(r.get("role_ids_json") or "[]")
        out.append(
            {
                "menu_id": r["id"],
                "style": r["style"],
                "channel_id": str(r["channel_id"]),
                "message_id": str(r["message_id"]),
                "roles": [getattr(guild.get_role(int(i)), "name", str(i)) for i in ids],
            }
        )
    return result_json(True, action="list_role_menus", count=len(out), menus=out)


async def delete_role_menu(
    guild: discord.Guild,
    menu_id: int | str | None = None,
    message_id: str | None = None,
    **_: Any,
) -> str:
    """Delete a role menu (its message too, when the bot can)."""
    row = None
    if menu_id is not None and str(menu_id).strip().isdigit():
        row = await db.a_get_role_menu(guild.id, int(str(menu_id).strip()))
    elif message_id:
        mid, _ch = parse_message_ref(message_id)
        if mid:
            row = await db.a_get_role_menu_by_message(guild.id, mid)
    if row is None:
        return refuse("role menu not found — pass menu_id (see list_role_menus) or the menu's message id/link")
    ch = guild.get_channel(int(row["channel_id"])) or guild.get_thread(int(row["channel_id"]))
    deleted_message = False
    if ch is not None and hasattr(ch, "fetch_message"):
        try:
            msg = await ch.fetch_message(int(row["message_id"]))
            await msg.delete()
            deleted_message = True
        except discord.HTTPException:
            pass
    await db.a_delete_role_menu(guild.id, int(row["id"]))
    return result_json(True, action="delete_role_menu", menu_id=row["id"], deleted_message=deleted_message)


async def handle_role_menu_click(interaction: discord.Interaction) -> bool:
    """Toggle roles for a role-menu click. Returns True if the interaction was ours."""
    data = interaction.data if isinstance(interaction.data, dict) else {}
    custom_id = str(data.get("custom_id") or "")
    if not (custom_id.startswith(BUTTON_PREFIX) or custom_id == SELECT_ID):
        return False
    guild = interaction.guild
    member = interaction.user if isinstance(interaction.user, discord.Member) else None
    if guild is None or member is None or interaction.message is None:
        return True

    row = await db.a_get_role_menu_by_message(guild.id, interaction.message.id)
    if row is None:
        await _ephemeral(interaction, "this role menu is no longer active")
        return True
    menu_ids = {int(i) for i in json.loads(row.get("role_ids_json") or "[]")}

    if custom_id == SELECT_ID:
        wanted = {int(v) for v in data.get("values") or [] if str(v).isdigit()} & menu_ids
        add = [guild.get_role(i) for i in wanted if guild.get_role(i) not in member.roles]
        remove = [guild.get_role(i) for i in menu_ids - wanted if guild.get_role(i) in member.roles]
    else:
        rid = int(custom_id[len(BUTTON_PREFIX):]) if custom_id[len(BUTTON_PREFIX):].isdigit() else 0
        if rid not in menu_ids:
            await _ephemeral(interaction, "that button isn't part of this menu anymore")
            return True
        role = guild.get_role(rid)
        add, remove = ([role], []) if role not in member.roles else ([], [role])

    # Re-check safety at click time: a role may have gained staff perms since the menu was made
    me = bot_member(guild)
    safe_add = [r for r in add if r is not None and unsafe_auto_role(r) is None and me and r < me.top_role]
    safe_remove = [r for r in remove if r is not None and me and r < me.top_role]
    try:
        if safe_add:
            await member.add_roles(*safe_add, reason="ZeroX role menu")
        if safe_remove:
            await member.remove_roles(*safe_remove, reason="ZeroX role menu")
    except discord.HTTPException:
        await _ephemeral(interaction, "I couldn't change your roles — ask staff to check my role position")
        return True

    parts = []
    if safe_add:
        parts.append("added " + ", ".join(r.name for r in safe_add))
    if safe_remove:
        parts.append("removed " + ", ".join(r.name for r in safe_remove))
    skipped = len(add) + len(remove) - len(safe_add) - len(safe_remove)
    if skipped:
        parts.append(f"{skipped} role(s) skipped (no longer self-assignable)")
    await _ephemeral(interaction, ("✅ " + " · ".join(parts)) if parts else "no changes")
    return True


async def _ephemeral(interaction: discord.Interaction, text: str) -> None:
    try:
        if interaction.response.is_done():
            await interaction.followup.send(text, ephemeral=True)
        else:
            await interaction.response.send_message(text, ephemeral=True)
    except discord.HTTPException:
        pass
