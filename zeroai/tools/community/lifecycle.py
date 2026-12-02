"""Join/leave automation settings. Events are wired by the parent — tools only store config.

Welcome setters live in engagement.py; this module READs welcome_* if present.
"""

from __future__ import annotations

from typing import Any

import discord

from zeroai.core.config import DISCORD_MAX_CHARS
from zeroai.storage.db import db
from zeroai.tools.common import result_json
from zeroai.tools.perms import bot_member, can_manage_role, refuse, unsafe_auto_role
from zeroai.utils.resolve import resolve_channel, resolve_role

_NONE = frozenset({"none", "null", "clear", "0", "off"})
_AUTOROLE = "autorole_id"
_GOODBYE_CH = "goodbye_channel_id"
_GOODBYE_TEXT = "goodbye_text"
_PLACEHOLDERS = "{user} {server} {mention}"


def _is_none(raw: Any) -> bool:
    return raw is not None and str(raw).strip().lower() in _NONE


def _channel_brief(guild: discord.Guild, raw: str | None) -> dict[str, Any] | None:
    if not raw or not str(raw).isdigit():
        return None
    ch = guild.get_channel(int(raw))
    return {"id": str(raw), "name": getattr(ch, "name", None)}


def _role_brief(guild: discord.Guild, raw: str | None) -> dict[str, Any] | None:
    if not raw or not str(raw).isdigit():
        return None
    role = guild.get_role(int(raw))
    return {"id": str(raw), "name": role.name if role else None}


async def set_autorole(
    guild: discord.Guild,
    role: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    if requester is None:
        return refuse("internal: missing requester")
    if role is None or not str(role).strip():
        return refuse("role is required (or 'none' to clear)")

    if _is_none(role):
        await db.a_delete_setting(guild.id, _AUTOROLE)
        return result_json(True, action="set_autorole", autorole=None, cleared=True)

    r = resolve_role(guild, role)
    if r is None:
        return refuse("role not found")
    if r.is_default():
        return refuse("@everyone is already given on join")
    # Every new joiner (including raiders) gets this role — never a staff role
    unsafe = unsafe_auto_role(r)
    if unsafe:
        return refuse(unsafe)

    ok, why = can_manage_role(guild, r)
    if not ok:
        return refuse(why)

    await db.a_set_setting(guild.id, _AUTOROLE, str(r.id), updated_by=requester.id)
    return result_json(
        True,
        action="set_autorole",
        role=r.name,
        role_id=str(r.id),
    )


async def get_autorole(
    guild: discord.Guild,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    raw = await db.a_get_setting(guild.id, _AUTOROLE)
    return result_json(True, action="get_autorole", autorole=_role_brief(guild, raw))


async def set_goodbye_channel(
    guild: discord.Guild,
    channel: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    if requester is None:
        return refuse("internal: missing requester")
    if channel is None or not str(channel).strip():
        return refuse("channel is required (or 'none' to clear)")

    if _is_none(channel):
        await db.a_delete_setting(guild.id, _GOODBYE_CH)
        return result_json(True, action="set_goodbye_channel", channel=None, cleared=True)

    ch = resolve_channel(guild, channel, fallback=current_channel)
    if not isinstance(ch, discord.TextChannel):
        return refuse("goodbye channel must be a text channel or 'none'")

    me = bot_member(guild)
    if me is None:
        return refuse("bot member not available")
    perms = ch.permissions_for(me)
    if not (perms.send_messages or perms.administrator):
        return refuse("bot lacks Send Messages in that channel")

    await db.a_set_setting(guild.id, _GOODBYE_CH, str(ch.id), updated_by=requester.id)
    return result_json(
        True,
        action="set_goodbye_channel",
        channel=ch.name,
        channel_id=str(ch.id),
    )


async def set_goodbye_text(
    guild: discord.Guild,
    text: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    if requester is None:
        return refuse("internal: missing requester")
    if text is None:
        return refuse(f"text is required — placeholders: {_PLACEHOLDERS}")
    body = str(text).strip()
    if not body:
        return refuse(f"text is required — placeholders: {_PLACEHOLDERS}")
    if len(body) > DISCORD_MAX_CHARS:
        return refuse(f"text too long (max {DISCORD_MAX_CHARS})")

    await db.a_set_setting(guild.id, _GOODBYE_TEXT, body, updated_by=requester.id)
    return result_json(
        True,
        action="set_goodbye_text",
        text=body[:400],
        placeholders=["{user}", "{server}", "{mention}"],
    )


async def list_lifecycle_config(
    guild: discord.Guild,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    """Autorole + goodbye_* plus any welcome_* settings written by engagement.py."""
    rows = await db.a_list_settings(guild.id)
    wanted = {
        r["key"]: r["value"]
        for r in rows
        if str(r.get("key") or "").startswith(("welcome_", "goodbye_", "autorole"))
    }

    from zeroai.tools.community.engagement import welcome_setup

    welcome_ch, welcome_text = welcome_setup(guild.id)
    goodbye_ch = wanted.get(_GOODBYE_CH)
    return result_json(
        True,
        action="list_lifecycle_config",
        autorole=_role_brief(guild, wanted.get(_AUTOROLE)),
        welcome_channel=_channel_brief(guild, welcome_ch),
        welcome_text=welcome_text,
        welcome_note="Set by Bot Admins with !welcome (not the AI).",
        goodbye_channel=_channel_brief(guild, goodbye_ch),
        goodbye_text=wanted.get(_GOODBYE_TEXT),
        extra={k: v for k, v in wanted.items() if k.startswith("welcome_") and k not in {"welcome_channel_id", "welcome_text"}},
    )


__all__ = [
    "set_autorole",
    "get_autorole",
    "set_goodbye_channel",
    "set_goodbye_text",
    "list_lifecycle_config",
]
