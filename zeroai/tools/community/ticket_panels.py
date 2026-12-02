"""Member self-service tickets: a panel with an "Open ticket" button → private channel with staff.

Buttons are handled from raw interactions (custom_ids below), so panels keep working after
restarts. Closing posts a transcript to the modlog channel, then deletes the ticket channel.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

import discord

from zeroai.bot import features
from zeroai.storage.db import db
from zeroai.tools.common import messageable, resolve_category, result_json
from zeroai.tools.perms import bot_member, refuse
from zeroai.utils.resolve import resolve_channel, resolve_role

OPEN_ID = "zeroai:ticket:open"
CLOSE_ID = "zeroai:ticket:close"
_MAX_OPEN = 50


async def create_ticket_panel(
    guild: discord.Guild,
    channel: str | None = None,
    category: str | None = None,
    staff_role: str | None = None,
    title: str | None = "Need help?",
    message: str | None = None,
    button_label: str | None = "Open ticket",
    *,
    requester: discord.Member | None = None,
    current_channel: Any = None,
    **_: Any,
) -> str:
    """Post a panel where any member can open a private ticket with staff."""
    if requester is None:
        return refuse("internal: missing requester")
    target = messageable(resolve_channel(guild, channel, fallback=current_channel))
    if target is None:
        return refuse("panel channel not found")
    me = bot_member(guild)
    if me is None or not (me.guild_permissions.manage_channels or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Channels")
    cat, cerr = resolve_category(guild, category or "Tickets")
    if cat is None:
        try:
            cat = await guild.create_category("Tickets", reason="ZeroX ticket panel")
        except discord.HTTPException as exc:
            return refuse(cerr or f"could not create a Tickets category: {exc}")
    staff = resolve_role(guild, staff_role) if staff_role else None
    if staff_role and staff is None:
        return refuse("staff_role not found")

    embed = discord.Embed(
        title=(title or "Need help?")[:256],
        description=(message or "Click the button below to open a private ticket with the staff team.")[:4000],
        colour=discord.Colour.blurple(),
    )
    view = discord.ui.View(timeout=None, store=False)
    view.add_item(discord.ui.Button(label=(button_label or "Open ticket")[:80], emoji="🎫", style=discord.ButtonStyle.primary, custom_id=OPEN_ID))
    try:
        msg = await target.send(embed=embed, view=view)
    except discord.HTTPException as exc:
        return refuse(f"could not post the panel: {exc}")
    cfg = {"category_id": str(cat.id), "staff_role_id": str(staff.id) if staff else None, "panel_message_id": str(msg.id)}
    await db.a_set_json_setting(guild.id, features.TICKET_PANEL_KEY, cfg, updated_by=requester.id)
    return result_json(
        True, action="create_ticket_panel", category=cat.name, staff_role=staff.name if staff else "admins only",
        jump_url=msg.jump_url,
    )


async def disable_ticket_panel(guild: discord.Guild, **_: Any) -> str:
    await db.a_set_json_setting(guild.id, features.TICKET_PANEL_KEY, None)
    return result_json(True, action="disable_ticket_panel", note="existing tickets stay open; the button stops working")


def _is_staff(member: discord.Member, staff_role_id: str | None) -> bool:
    if member.guild_permissions.administrator or member.guild_permissions.manage_channels:
        return True
    return bool(staff_role_id and any(str(r.id) == str(staff_role_id) for r in member.roles))


async def _reply(interaction: discord.Interaction, text: str) -> None:
    try:
        if interaction.response.is_done():
            await interaction.followup.send(text, ephemeral=True)
        else:
            await interaction.response.send_message(text, ephemeral=True)
    except discord.HTTPException:
        pass


async def handle_ticket_click(interaction: discord.Interaction) -> bool:
    data = interaction.data if isinstance(interaction.data, dict) else {}
    cid = str(data.get("custom_id") or "")
    if cid not in {OPEN_ID, CLOSE_ID}:
        return False
    guild = interaction.guild
    member = interaction.user if isinstance(interaction.user, discord.Member) else None
    if guild is None or member is None:
        return True
    cfg = await db.a_get_json_setting(guild.id, features.TICKET_PANEL_KEY, {}) or {}
    if cid == OPEN_ID:
        await _open(interaction, guild, member, cfg)
    else:
        await _close(interaction, guild, member, cfg)
    return True


async def _open(interaction: discord.Interaction, guild: discord.Guild, member: discord.Member, cfg: dict[str, Any]) -> None:
    if not cfg:
        return await _reply(interaction, "tickets are closed right now")
    open_rows = await db.a_list_open_tickets(guild.id)
    mine = next((r for r in open_rows if int(r["opener_id"]) == member.id and guild.get_channel(int(r["channel_id"]))), None)
    if mine:
        return await _reply(interaction, f"you already have an open ticket: <#{mine['channel_id']}>")
    if len(open_rows) >= _MAX_OPEN:
        return await _reply(interaction, "too many open tickets right now — try again later")
    cat = guild.get_channel(int(cfg.get("category_id") or 0))
    if not isinstance(cat, discord.CategoryChannel):
        return await _reply(interaction, "the ticket category is gone — ask staff to recreate the panel")
    me = bot_member(guild)
    allow = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, attach_files=True, embed_links=True)
    overwrites: dict[Any, discord.PermissionOverwrite] = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        member: allow,
    }
    if me is not None:
        overwrites[me] = discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True, read_message_history=True)
    staff = guild.get_role(int(cfg["staff_role_id"])) if cfg.get("staff_role_id") else None
    if staff is not None:
        overwrites[staff] = allow
    await interaction.response.defer(ephemeral=True)
    slug = re.sub(r"[^a-z0-9]+", "-", member.name.lower()).strip("-")[:30] or str(member.id)
    try:
        ch = await guild.create_text_channel(
            f"ticket-{slug}", category=cat, overwrites=overwrites, topic=f"Ticket for {member} ({member.id})",
            reason="ZeroX ticket panel",
        )
    except discord.HTTPException as exc:
        return await _reply(interaction, f"couldn't open a ticket: {exc}")
    await db.a_add_ticket(guild_id=guild.id, channel_id=ch.id, opener_id=member.id, opener_name=member.display_name, topic="panel ticket")
    view = discord.ui.View(timeout=None, store=False)
    view.add_item(discord.ui.Button(label="Close ticket", emoji="🔒", style=discord.ButtonStyle.danger, custom_id=CLOSE_ID))
    ping = f"{member.mention}" + (f" {staff.mention}" if staff else "")
    await ch.send(
        f"{ping}\nThanks for reaching out! Describe what you need and staff will be with you shortly.",
        view=view,
        allowed_mentions=discord.AllowedMentions(users=True, roles=[staff] if staff else False),
    )
    await _reply(interaction, f"ticket opened: {ch.mention}")


async def _close(interaction: discord.Interaction, guild: discord.Guild, member: discord.Member, cfg: dict[str, Any]) -> None:
    ch = interaction.channel
    row = await db.a_get_ticket_by_channel(guild.id, getattr(ch, "id", 0))
    if row is None or not isinstance(ch, discord.TextChannel):
        return await _reply(interaction, "this isn't an open ticket")
    if not (_is_staff(member, cfg.get("staff_role_id")) or int(row["opener_id"]) == member.id):
        return await _reply(interaction, "only staff or the ticket owner can close it")
    await _reply(interaction, "closing in 5 seconds — a transcript goes to the mod log")
    from zeroai.tools.community.tickets import _post_transcript

    await _post_transcript(guild, ch, int(row["id"]), row)
    await db.a_close_ticket(guild.id, int(row["id"]))
    await asyncio.sleep(5)
    try:
        await ch.delete(reason=f"Ticket closed by {member}")
    except discord.HTTPException:
        pass
