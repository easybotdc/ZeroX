"""Reaction-role mappings. Parent wires on_raw_reaction_add — these tools only store + react.

Never download emoji images. Unicode or custom emoji name/id only. Cap 50 per guild.
"""

from __future__ import annotations

import re
from typing import Any

import discord

from zeroai.storage.db import db
from zeroai.tools.common import (
    fetch_target_message,
    result_json,
)
from zeroai.tools.perms import bot_member, can_manage_role, refuse, unsafe_auto_role
from zeroai.utils.resolve import resolve_role

_MAX_MAPPINGS = 50
_CUSTOM_RE = re.compile(r"^<a?:(?P<name>\w+):(?P<id>\d+)>$")








def _resolve_react_emoji(
    guild: discord.Guild,
    raw: str | None,
) -> tuple[discord.Emoji | str | None, str | None, str | None]:
    """Return (react_target, storage_key, error). Never fetches/downloads images."""
    if not raw or not str(raw).strip():
        return None, None, "emoji is required (unicode or custom name/id)"
    text = str(raw).strip()
    if "://" in text or text.lower().startswith("http"):
        return None, None, "never download emoji images — pass unicode or a custom emoji name/id"

    custom = _CUSTOM_RE.match(text)
    if custom:
        eid = int(custom.group("id"))
        em = guild.get_emoji(eid)
        key = f"{custom.group('name')}:{eid}"
        return (em if em is not None else text), key, None

    if text.isdigit():
        em = guild.get_emoji(int(text))
        if em is None:
            return None, None, "custom emoji id not found in this server"
        return em, f"{em.name}:{em.id}", None

    name = text.strip(":").lower()
    exact = [e for e in guild.emojis if e.name.lower() == name]
    if len(exact) == 1:
        e = exact[0]
        return e, f"{e.name}:{e.id}", None
    if exact:
        e = exact[0]
        return e, f"{e.name}:{e.id}", None
    partial = [e for e in guild.emojis if name in e.name.lower()]
    if len(partial) == 1:
        e = partial[0]
        return e, f"{e.name}:{e.id}", None

    # Unicode / default emoji (including ZWJ sequences)
    if 1 <= len(text) <= 64 and not text.startswith("<"):
        return text, text, None
    return None, None, "emoji not found — use unicode or a custom emoji name/id"





async def add_reaction_role(
    guild: discord.Guild,
    message_id: str | int | None = None,
    emoji: str | None = None,
    role: str | None = None,
    channel: str | None = None,
    use_replied_message: bool | str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    source_message: discord.Message | None = None,
    **_: Any,
) -> str:
    if requester is None:
        return refuse("internal: missing requester")

    r = resolve_role(guild, role)
    if r is None:
        return refuse("role not found")
    unsafe = unsafe_auto_role(r)
    if unsafe:
        return refuse(unsafe)
    ok, why = can_manage_role(guild, r)
    if not ok:
        return refuse(why)
    me = bot_member(guild)

    react, key, err = _resolve_react_emoji(guild, emoji)
    if err or react is None or key is None:
        return refuse(err or "emoji not found")

    msg, fetch_err = await fetch_target_message(
        guild,
        message_id=message_id,
        channel=channel,
        current_channel=current_channel,
        source_message=source_message,
        use_replied_message=use_replied_message,
    )
    if fetch_err:
        return fetch_err
    assert msg is not None

    if me is None:
        return refuse("bot member not available")
    perms = msg.channel.permissions_for(me)  # type: ignore[arg-type]
    if not (perms.add_reactions or perms.administrator):
        return refuse("bot lacks Add Reactions")

    existing = await db.a_list_reaction_roles(guild_id=guild.id) or []
    if len(existing) >= _MAX_MAPPINGS:
        return refuse(f"this server already has {_MAX_MAPPINGS} reaction-role mappings")
    for row in existing:
        if (
            int(row.get("message_id") or 0) == msg.id
            and str(row.get("emoji") or "") == key
            and int(row.get("role_id") or 0) == r.id
        ):
            return refuse("that emoji already grants that role on this message")

    try:
        await msg.add_reaction(react)
    except discord.Forbidden:
        return refuse("bot forbidden from reacting (or invalid emoji)")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    rid = await db.a_add_reaction_role(
        guild_id=guild.id,
        channel_id=msg.channel.id,
        message_id=msg.id,
        emoji=key,
        role_id=r.id,
        created_by=requester.id,
    )
    payload: dict[str, Any] = {
        "action": "add_reaction_role",
        "message_id": str(msg.id),
        "channel_id": str(msg.channel.id),
        "emoji": key,
        "role": r.name,
        "role_id": str(r.id),
    }
    if isinstance(rid, int) and rid:
        payload["id"] = rid
    return result_json(True, **payload)


async def remove_reaction_role(
    guild: discord.Guild,
    message_id: str | int | None = None,
    emoji: str | None = None,
    role: str | None = None,
    channel: str | None = None,
    use_replied_message: bool | str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    source_message: discord.Message | None = None,
    **_: Any,
) -> str:
    if requester is None:
        return refuse("internal: missing requester")

    r = resolve_role(guild, role)
    if r is None:
        return refuse("role not found")

    react, key, err = _resolve_react_emoji(guild, emoji)
    if err or key is None:
        return refuse(err or "emoji not found")

    msg, fetch_err = await fetch_target_message(
        guild,
        message_id=message_id,
        channel=channel,
        current_channel=current_channel,
        source_message=source_message,
        use_replied_message=use_replied_message,
    )
    if fetch_err:
        return fetch_err
    assert msg is not None

    ok = await db.a_remove_reaction_role(
        guild_id=guild.id,
        message_id=msg.id,
        emoji=key,
        role_id=r.id,
    )
    if ok is False:
        return refuse("no reaction-role mapping matched that message/emoji/role")

    me = bot_member(guild)
    if me is not None and react is not None:
        try:
            await msg.remove_reaction(react, me)
        except (discord.Forbidden, discord.HTTPException):
            pass

    return result_json(
        True,
        action="remove_reaction_role",
        message_id=str(msg.id),
        emoji=key,
        role=r.name,
        role_id=str(r.id),
    )


async def list_reaction_roles(
    guild: discord.Guild,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    rows = await db.a_list_reaction_roles(guild_id=guild.id) or []
    out: list[dict[str, Any]] = []
    for row in rows[:_MAX_MAPPINGS]:
        rid = int(row.get("role_id") or 0)
        role = guild.get_role(rid) if rid else None
        out.append(
            {
                "id": row.get("id"),
                "channel_id": str(row.get("channel_id") or ""),
                "message_id": str(row.get("message_id") or ""),
                "emoji": row.get("emoji"),
                "role_id": str(rid) if rid else None,
                "role": role.name if role else None,
            }
        )
    return result_json(
        True,
        action="list_reaction_roles",
        count=len(out),
        cap=_MAX_MAPPINGS,
        mappings=out,
    )


__all__ = [
    "add_reaction_role",
    "remove_reaction_role",
    "list_reaction_roles",
]
