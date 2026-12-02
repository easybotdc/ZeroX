"""Interaction routing: custom slash commands, their autocomplete, and persistent components."""

from __future__ import annotations

import logging
from typing import Any, cast

import discord

from zeroai.core.access import is_admin_or_owner, resolve_guild_member
from zeroai.slash.sync import (
    autocomplete_choices_for,
    extract_option_str,
    load_options_from_row,
    resolve_interaction_options,
)
from zeroai.storage.db import db
from zeroai.utils.text import describe_error, truncate

log = logging.getLogger("zeroai.interactions")


def _data(interaction: discord.Interaction) -> dict[str, Any]:
    if isinstance(interaction.data, dict):
        return cast(dict[str, Any], interaction.data)
    try:
        return dict(interaction.data or {})  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return {}


async def handle(interaction: discord.Interaction) -> None:
    if interaction.type is discord.InteractionType.component:
        await _handle_component(interaction)
    elif interaction.type is discord.InteractionType.auto_complete:
        await _handle_autocomplete(interaction)
    elif interaction.type is discord.InteractionType.application_command:
        await _handle_slash(interaction)


async def _handle_component(interaction: discord.Interaction) -> None:
    from zeroai.tools.community.role_menus import handle_role_menu_click
    from zeroai.tools.community.ticket_panels import handle_ticket_click
    from zeroai.tools.community.verification import handle_verify_click

    for handler in (handle_role_menu_click, handle_verify_click, handle_ticket_click):
        try:
            if await handler(interaction):
                return
        except Exception:
            log.exception("component handler failed")
            return


async def _handle_autocomplete(interaction: discord.Interaction) -> None:
    """Serve static suggestion pools for custom slash autocomplete options."""
    if interaction.guild is None:
        return
    data = _data(interaction)
    name = str(data.get("name") or "").strip().lower()
    row = await db.a_get_slash_command(interaction.guild.id, name) if name else None
    if row is None:
        try:
            await interaction.response.send_autocomplete_result(choices=[])
        except discord.HTTPException:
            pass
        return

    from discord.commands import OptionChoice

    choices = []
    for m in autocomplete_choices_for(load_options_from_row(row), data):
        kwargs: dict[str, Any] = {}
        if m.get("name_localizations"):
            kwargs["name_localizations"] = m["name_localizations"]
        choices.append(OptionChoice(name=str(m["name"])[:100], value=m["value"], **kwargs))
    try:
        await interaction.response.send_autocomplete_result(choices=choices)
    except discord.HTTPException:
        log.exception("autocomplete failed for /%s", name)


async def _handle_slash(interaction: discord.Interaction) -> None:
    """Run custom guild slash commands (stored tool actions and/or sandboxed code — no LLM)."""
    if interaction.guild is None or interaction.user is None:
        return
    data = _data(interaction)
    name = str(data.get("name") or "").strip().lower()
    if not name:
        return
    row = await db.a_get_slash_command(interaction.guild.id, name)
    if row is None:
        return

    member = resolve_guild_member(interaction.guild, interaction.user)
    if member is None or not is_admin_or_owner(member):
        try:
            await interaction.response.send_message(
                "Only the server owner, Administrators and Bot Controllers can use ZeroX slash tools.", ephemeral=True
            )
        except discord.HTTPException:
            pass
        return

    from zeroai.slash.sandbox import run_slash_code
    from zeroai.tools.automation.slash_commands import (
        execute_slash_actions,
        load_actions_from_row,
    )

    actions = load_actions_from_row(row)
    code = (row.get("code") or "").strip()
    if not actions and not code:
        try:
            await interaction.response.send_message(f"/{name} has no stored actions/code — recreate it", ephemeral=True)
        except discord.HTTPException:
            pass
        return

    options = resolve_interaction_options(interaction.guild, data)
    details = str(options.get("details") or "") if "details" in options else extract_option_str(data, "details").strip()

    ephemeral = bool(row.get("ephemeral"))
    try:
        await interaction.response.defer(ephemeral=ephemeral)
    except discord.HTTPException:
        log.exception("could not defer slash interaction /%s", name)
        return

    channel = interaction.channel
    if not isinstance(channel, discord.abc.Messageable):
        try:
            await interaction.followup.send("can't run this command here", ephemeral=True)
        except discord.HTTPException:
            pass
        return
    tool_channel = channel if isinstance(channel, (discord.abc.GuildChannel, discord.Thread)) else None

    parts: list[str] = []
    all_ok = True
    code_sent = 0
    try:
        if actions:
            ok, summary = await execute_slash_actions(
                guild=interaction.guild,
                requester=member,
                current_channel=tool_channel,
                actions=actions,
                details=details,
                options=options,
            )
            all_ok = all_ok and ok
            parts.append(summary)
        if code:
            ok, summary, code_sent = await run_slash_code(
                code,
                guild=interaction.guild,
                channel=channel,
                member=member,
                details=details,
                options=options,
                current_channel=tool_channel,
                interaction=interaction,
            )
            all_ok = all_ok and ok
            parts.append(summary)
    except Exception as exc:
        log.exception("slash command /%s failed", name)
        parts.append(f"error: {describe_error(exc)}")
        all_ok = False

    status = " · ".join(parts) if parts else "done"
    reply = f"/{name}: {status}" if all_ok else f"/{name} (issues): {status}"
    if code_sent > 0 and all_ok and not actions:
        reply = f"✓ /{name}"
    try:
        await interaction.followup.send(
            truncate(reply, 1900), allowed_mentions=discord.AllowedMentions.none(), ephemeral=ephemeral
        )
    except discord.HTTPException:
        log.exception("failed to send slash followup for /%s", name)
