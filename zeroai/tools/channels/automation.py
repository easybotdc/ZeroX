"""Per-channel automation (runs without the AI): auto-threads, auto-publish, content rules.

- auto_thread: open a thread on every new message (great for suggestion / showcase channels)
- auto_publish: crosspost every message in an announcement channel to following servers
- media_only: delete messages that have no attachment/link (staff are exempt)
- links_blocked: delete messages containing links (staff are exempt)
"""

from __future__ import annotations

from typing import Any

import discord

from zeroai.bot import features
from zeroai.storage.db import db
from zeroai.tools.common import parse_bool, result_json
from zeroai.tools.perms import bot_member, refuse
from zeroai.utils.resolve import resolve_channel

_FLAGS = ("auto_thread", "auto_publish", "media_only", "links_blocked", "counting")


async def set_channel_automation(
    guild: discord.Guild,
    channel: str | None = None,
    auto_thread: bool | str | None = None,
    auto_publish: bool | str | None = None,
    media_only: bool | str | None = None,
    links_blocked: bool | str | None = None,
    counting: bool | str | None = None,
    auto_react: str | None = None,
    thread_name: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: Any = None,
    **_: Any,
) -> str:
    """Turn channel automations on/off. Only the flags you pass change."""
    if requester is None:
        return refuse("internal: missing requester")
    ch = resolve_channel(guild, channel, fallback=current_channel)
    if not isinstance(ch, discord.TextChannel):
        return refuse("channel automation needs a text or announcement channel")

    me = bot_member(guild)
    perms = ch.permissions_for(me) if me else None
    config: dict[str, Any] = await db.a_get_json_setting(guild.id, features.CHANNEL_AUTO_KEY, {}) or {}
    current = dict(config.get(str(ch.id)) or {})
    requested = {
        "auto_thread": parse_bool(auto_thread, None),
        "auto_publish": parse_bool(auto_publish, None),
        "media_only": parse_bool(media_only, None),
        "links_blocked": parse_bool(links_blocked, None),
        "counting": parse_bool(counting, None),
    }
    if all(v is None for v in requested.values()) and thread_name is None and auto_react is None:
        return refuse("pass at least one of auto_thread, auto_publish, media_only, links_blocked, counting, auto_react")
    if auto_react is not None:
        emojis = [e.strip() for e in str(auto_react).replace(",", " ").split() if e.strip()]
        if str(auto_react).strip().lower() in {"off", "none", "clear", ""}:
            current.pop("auto_react", None)
        else:
            current["auto_react"] = emojis[:5]

    for flag, value in requested.items():
        if value is not None:
            current[flag] = value
    if thread_name is not None:
        current["thread_name"] = str(thread_name).strip()[:80]

    if current.get("auto_publish") and not ch.is_news():
        return refuse("auto_publish only works in announcement channels")
    if current.get("auto_thread") and perms and not (perms.create_public_threads or perms.administrator):
        return refuse("bot lacks Create Public Threads in that channel")
    if (current.get("media_only") or current.get("links_blocked")) and perms and not (
        perms.manage_messages or perms.administrator
    ):
        return refuse("bot lacks Manage Messages in that channel (needed to delete off-topic posts)")

    if requested["counting"]:
        current.setdefault("count", 0)
        current.setdefault("last_counter", 0)
    if (current.get("media_only") or current.get("counting")) and perms and not (perms.manage_messages or perms.administrator):
        return refuse("bot lacks Manage Messages in that channel")
    if any(current.get(f) for f in _FLAGS) or current.get("auto_react"):
        config[str(ch.id)] = current
    else:
        config.pop(str(ch.id), None)
    await db.a_set_json_setting(guild.id, features.CHANNEL_AUTO_KEY, config or None, updated_by=requester.id)
    features.invalidate(guild.id)
    return result_json(
        True,
        action="set_channel_automation",
        channel=ch.name,
        channel_id=str(ch.id),
        **{f: bool(current.get(f)) for f in _FLAGS},
        auto_react=current.get("auto_react"),
        counting_at=current.get("count") if current.get("counting") else None,
    )


async def list_channel_automation(guild: discord.Guild, **_: Any) -> str:
    config: dict[str, Any] = await db.a_get_json_setting(guild.id, features.CHANNEL_AUTO_KEY, {}) or {}
    rows = []
    for cid, flags in config.items():
        ch = guild.get_channel(int(cid)) if str(cid).isdigit() else None
        rows.append({"channel": getattr(ch, "name", None), "channel_id": cid, **{f: bool(flags.get(f)) for f in _FLAGS}})
    return result_json(True, action="list_channel_automation", count=len(rows), channels=rows)
