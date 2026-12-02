"""Server event logging config: deleted/edited messages, joins/leaves, bans, role & channel changes.

The events themselves are handled in zeroai.bot.server_logs (no AI involved).
"""

from __future__ import annotations

from typing import Any

import discord

from zeroai.bot import features
from zeroai.storage.db import db
from zeroai.tools.common import result_json
from zeroai.tools.perms import bot_member, refuse
from zeroai.utils.resolve import resolve_channel

LOG_EVENTS: dict[str, str] = {
    "message_delete": "deleted messages",
    "message_edit": "edited messages",
    "member_join": "members joining",
    "member_leave": "members leaving / kicked",
    "member_ban": "bans and unbans",
    "member_roles": "member role changes",
    "nickname": "nickname changes",
    "channel": "channels created / deleted / renamed",
    "role": "roles created / deleted / edited",
    "voice": "voice joins / leaves / moves",
}
_PRESETS = {
    "all": list(LOG_EVENTS),
    "moderation": ["message_delete", "message_edit", "member_ban", "member_leave", "member_roles"],
    "members": ["member_join", "member_leave", "member_ban", "nickname", "member_roles"],
    "messages": ["message_delete", "message_edit"],
}


def _parse_events(raw: Any) -> tuple[list[str] | None, str | None]:
    if raw is None or str(raw).strip() == "":
        return list(LOG_EVENTS), None
    parts = raw if isinstance(raw, list) else str(raw).replace(";", ",").split(",")
    out: list[str] = []
    for p in parts:
        key = str(p).strip().lower().replace(" ", "_").replace("-", "_")
        if not key:
            continue
        if key in _PRESETS:
            out.extend(_PRESETS[key])
        elif key in LOG_EVENTS:
            out.append(key)
        elif key.rstrip("s") in LOG_EVENTS:
            out.append(key.rstrip("s"))
        else:
            return None, f"unknown log event {p!r} — use: {', '.join(list(LOG_EVENTS) + list(_PRESETS))}"
    return list(dict.fromkeys(out)), None


async def set_log_channel(
    guild: discord.Guild,
    channel: str | None = None,
    events: str | list[str] | None = None,
    ignore_channels: str | list[str] | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: Any = None,
    **_: Any,
) -> str:
    """Send server event logs to `channel`. events: all | moderation | members | messages | list."""
    if requester is None:
        return refuse("internal: missing requester")
    ch = resolve_channel(guild, channel, fallback=current_channel)
    if not isinstance(ch, discord.TextChannel):
        return refuse("log channel must be a text channel")
    me = bot_member(guild)
    perms = ch.permissions_for(me) if me else None
    if perms is None or not ((perms.send_messages and perms.embed_links) or perms.administrator):
        return refuse("bot needs Send Messages + Embed Links in that channel")
    picked, err = _parse_events(events)
    if err or picked is None:
        return refuse(err or "invalid events")

    ignored: list[str] = []
    raw_ignore = ignore_channels if isinstance(ignore_channels, list) else str(ignore_channels or "").split(",")
    for item in raw_ignore:
        if str(item).strip():
            ich = resolve_channel(guild, str(item).strip())
            if ich is None:
                return refuse(f"ignore channel not found: {item}")
            ignored.append(str(ich.id))

    config = {"channel_id": str(ch.id), "events": picked, "ignore": ignored}
    await db.a_set_json_setting(guild.id, features.LOG_KEY, config, updated_by=requester.id)
    features.invalidate(guild.id)
    return result_json(
        True,
        action="set_log_channel",
        channel=ch.name,
        events=picked,
        ignored_channels=len(ignored),
        note="audit-log details (who did it) need View Audit Log" if not (me and me.guild_permissions.view_audit_log) else None,
    )


async def disable_logging(guild: discord.Guild, *, requester: discord.Member | None = None, **_: Any) -> str:
    await db.a_set_json_setting(guild.id, features.LOG_KEY, None)
    features.invalidate(guild.id)
    return result_json(True, action="disable_logging")


async def get_log_config(guild: discord.Guild, **_: Any) -> str:
    cfg = await db.a_get_json_setting(guild.id, features.LOG_KEY, {}) or {}
    if not cfg:
        return result_json(True, action="get_log_config", enabled=False, available_events=LOG_EVENTS)
    ch = guild.get_channel(int(cfg["channel_id"])) if str(cfg.get("channel_id", "")).isdigit() else None
    return result_json(
        True,
        action="get_log_config",
        enabled=True,
        channel=getattr(ch, "name", None),
        events=cfg.get("events"),
        ignored_channels=len(cfg.get("ignore") or []),
    )
