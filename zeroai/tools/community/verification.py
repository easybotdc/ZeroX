"""Verification gate: members click a button to get the verified role.

Optionally new joiners get an "unverified" role on join (see zeroai.bot.events), which is
swapped for the verified role on click. Button clicks are handled in zeroai.bot.interactions
(custom_id "zeroai:verify"), so the button keeps working after restarts.
"""

from __future__ import annotations

from typing import Any

import discord

from zeroai.bot import features
from zeroai.storage.db import db
from zeroai.tools.common import messageable, result_json
from zeroai.tools.perms import bot_member, can_manage_role, refuse, unsafe_auto_role
from zeroai.utils.resolve import resolve_channel, resolve_role

VERIFY_ID = "zeroai:verify"


async def setup_verification(
    guild: discord.Guild,
    channel: str | None = None,
    verified_role: str | None = None,
    unverified_role: str | None = None,
    message: str | None = None,
    button_label: str | None = "Verify",
    *,
    requester: discord.Member | None = None,
    current_channel: Any = None,
    **_: Any,
) -> str:
    """Post a verify button. Clicking gives `verified_role` (and removes `unverified_role`)."""
    if requester is None:
        return refuse("internal: missing requester")
    target = messageable(resolve_channel(guild, channel, fallback=current_channel))
    if target is None:
        return refuse("channel not found / not messageable")
    me = bot_member(guild)
    if me is None or not (me.guild_permissions.manage_roles or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Roles")

    vrole = resolve_role(guild, verified_role)
    if vrole is None:
        return refuse("verified_role not found")
    roles = [vrole]
    urole = None
    if unverified_role:
        urole = resolve_role(guild, unverified_role)
        if urole is None:
            return refuse("unverified_role not found")
        roles.append(urole)
    for r in roles:
        unsafe = unsafe_auto_role(r)
        if unsafe:
            return refuse(unsafe)
        ok, why = can_manage_role(guild, r, requester)
        if not ok:
            return refuse(why)

    embed = discord.Embed(
        title="Verification",
        description=(message or f"Click **{button_label or 'Verify'}** below to get access to the server.")[:4000],
        colour=discord.Colour.green(),
    )
    view = discord.ui.View(timeout=None, store=False)
    view.add_item(
        discord.ui.Button(label=(button_label or "Verify")[:80], style=discord.ButtonStyle.success, custom_id=VERIFY_ID)
    )
    try:
        msg = await target.send(embed=embed, view=view)
    except discord.HTTPException as exc:
        return refuse(f"could not post the verify message: {exc}")

    cfg = {
        "channel_id": str(msg.channel.id),
        "message_id": str(msg.id),
        "verified_role_id": str(vrole.id),
        "unverified_role_id": str(urole.id) if urole else None,
    }
    await db.a_set_json_setting(guild.id, features.VERIFY_KEY, cfg, updated_by=requester.id)
    features.invalidate(guild.id)
    return result_json(
        True,
        action="setup_verification",
        verified_role=vrole.name,
        unverified_role=urole.name if urole else None,
        message_id=str(msg.id),
        jump_url=msg.jump_url,
        hint=(
            "new joiners now get the unverified role automatically — lock your channels to it as needed"
            if urole
            else "tip: hide channels from @everyone and allow the verified role to complete the gate"
        ),
    )


async def disable_verification(guild: discord.Guild, **_: Any) -> str:
    await db.a_set_json_setting(guild.id, features.VERIFY_KEY, None)
    features.invalidate(guild.id)
    return result_json(True, action="disable_verification")


async def handle_verify_click(interaction: discord.Interaction) -> bool:
    data = interaction.data if isinstance(interaction.data, dict) else {}
    if str(data.get("custom_id") or "") != VERIFY_ID:
        return False
    guild = interaction.guild
    member = interaction.user if isinstance(interaction.user, discord.Member) else None
    if guild is None or member is None:
        return True
    cfg = (await features.get(guild.id)).verification
    vrole = guild.get_role(int(cfg.get("verified_role_id") or 0)) if cfg else None
    if vrole is None:
        return await _reply(interaction, "verification isn't set up anymore — ask staff")
    if unsafe_auto_role(vrole):
        return await _reply(interaction, "the verified role has staff permissions now, so I won't hand it out — ask staff")
    urole = guild.get_role(int(cfg.get("unverified_role_id") or 0)) if cfg.get("unverified_role_id") else None
    if vrole in member.roles and (urole is None or urole not in member.roles):
        return await _reply(interaction, "you're already verified ✅")
    try:
        await member.add_roles(vrole, reason="ZeroX verification")
        if urole is not None and urole in member.roles:
            await member.remove_roles(urole, reason="ZeroX verification")
    except discord.HTTPException:
        return await _reply(interaction, "I couldn't give you the role — ask staff to check my role position")
    return await _reply(interaction, "verified ✅ welcome in!")


async def _reply(interaction: discord.Interaction, text: str) -> bool:
    try:
        await interaction.response.send_message(text, ephemeral=True)
    except discord.HTTPException:
        pass
    return True
