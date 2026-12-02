"""Per-guild feature config cache for event handlers that run on EVERY message / join.

Auto-responders, channel automation, logging, anti-raid and verification are checked on
hot paths (each message, each join). Reading SQLite each time would be wasteful, so the
config is cached per guild and invalidated whenever a tool changes it.
"""

from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass, field
from typing import Any

from zeroai.storage.db import db

_TTL = 300.0

# Internal settings keys (prefixed "_" so set_setting can't clobber them and prompts skip them)
LOG_KEY = "_log_config"
ANTIRAID_KEY = "_antiraid"
VERIFY_KEY = "_verification"
CHANNEL_AUTO_KEY = "_channel_automation"
STATS_KEY = "_stats_channels"
WARN_POLICY_KEY = "_warn_policy"
LEVELING_KEY = "_leveling"
JOIN_TO_CREATE_KEY = "_join_to_create"
MODMAIL_KEY = "_modmail"
INVITE_TRACKING_KEY = "_invite_tracking"
TICKET_PANEL_KEY = "_ticket_panels"


@dataclass
class AutoResponse:
    id: int
    trigger: str
    response: str
    match_type: str
    channel_id: int
    reply: bool
    delete_trigger: bool
    cooldown: int
    pattern: re.Pattern[str] | None = None


@dataclass
class GuildFeatures:
    loaded_at: float
    auto_responses: list[AutoResponse] = field(default_factory=list)
    channel_automation: dict[int, dict[str, Any]] = field(default_factory=dict)
    sticky_channels: set[int] = field(default_factory=set)
    log_config: dict[str, Any] = field(default_factory=dict)
    antiraid: dict[str, Any] = field(default_factory=dict)
    verification: dict[str, Any] = field(default_factory=dict)
    leveling: dict[str, Any] = field(default_factory=dict)
    join_to_create: dict[str, Any] = field(default_factory=dict)
    modmail: dict[str, Any] = field(default_factory=dict)
    invite_tracking: bool = False


_cache: dict[int, GuildFeatures] = {}
_locks: dict[int, asyncio.Lock] = {}


def _compile(trigger: str, match_type: str) -> re.Pattern[str] | None:
    try:
        if match_type == "regex":
            return re.compile(trigger, re.IGNORECASE)
        if match_type == "word":
            return re.compile(rf"(?<!\w){re.escape(trigger)}(?!\w)", re.IGNORECASE)
    except re.error:
        return None
    return None


async def _load(guild_id: int) -> GuildFeatures:
    rows = await db.a_list_auto_responses(guild_id, enabled_only=True)
    responses = []
    for r in rows:
        mt = str(r.get("match_type") or "contains")
        responses.append(
            AutoResponse(
                id=int(r["id"]),
                trigger=str(r["trigger"]),
                response=str(r["response"]),
                match_type=mt,
                channel_id=int(r.get("channel_id") or 0),
                reply=bool(r.get("reply")),
                delete_trigger=bool(r.get("delete_trigger")),
                cooldown=int(r.get("cooldown_seconds") or 0),
                pattern=_compile(str(r["trigger"]), mt),
            )
        )
    automation_raw = await db.a_get_json_setting(guild_id, CHANNEL_AUTO_KEY, {}) or {}
    stickies = await db.a_list_stickies(guild_id)
    return GuildFeatures(
        loaded_at=time.monotonic(),
        auto_responses=responses,
        channel_automation={int(k): v for k, v in automation_raw.items() if str(k).isdigit()},
        sticky_channels={int(s["channel_id"]) for s in stickies if s.get("repost")},
        log_config=await db.a_get_json_setting(guild_id, LOG_KEY, {}) or {},
        antiraid=await db.a_get_json_setting(guild_id, ANTIRAID_KEY, {}) or {},
        verification=await db.a_get_json_setting(guild_id, VERIFY_KEY, {}) or {},
        leveling=await db.a_get_json_setting(guild_id, LEVELING_KEY, {}) or {},
        join_to_create=await db.a_get_json_setting(guild_id, JOIN_TO_CREATE_KEY, {}) or {},
        modmail=await db.a_get_json_setting(guild_id, MODMAIL_KEY, {}) or {},
        invite_tracking=bool(await db.a_get_json_setting(guild_id, INVITE_TRACKING_KEY, False)),
    )


async def get(guild_id: int) -> GuildFeatures:
    cached = _cache.get(guild_id)
    if cached is not None and time.monotonic() - cached.loaded_at < _TTL:
        return cached
    lock = _locks.setdefault(guild_id, asyncio.Lock())
    async with lock:
        cached = _cache.get(guild_id)
        if cached is not None and time.monotonic() - cached.loaded_at < _TTL:
            return cached
        fresh = await _load(guild_id)
        _cache[guild_id] = fresh
        return fresh


def invalidate(guild_id: int) -> None:
    """Call after any tool changes a cached feature config."""
    _cache.pop(guild_id, None)
