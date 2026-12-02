"""Keyword auto-responses — canned replies that run without the AI (zero token cost).

Matched in zeroai.bot.automations on every member message. Placeholders in the
response: {user} {mention} {server} {channel}.
"""

from __future__ import annotations

import re
from typing import Any

import discord

from zeroai.bot import features
from zeroai.storage.db import db
from zeroai.tools.common import parse_bool, result_json
from zeroai.tools.perms import refuse
from zeroai.utils.resolve import resolve_channel

_MAX_RESPONSES = 60
_MATCH_TYPES = {"contains", "exact", "starts", "word", "regex"}
# Nested quantifiers like (a+)+ can hang the regex engine on crafted input
_NESTED_QUANTIFIER = re.compile(r"\((?:[^()\\]|\\.)*[+*](?:[^()\\]|\\.)*\)\s*[+*{]")


def validate_regex(pattern: str) -> str | None:
    if len(pattern) > 200:
        return "regex too long (max 200 chars)"
    if _NESTED_QUANTIFIER.search(pattern):
        return "regex has a nested quantifier like (a+)+ — that can freeze the bot; simplify it"
    try:
        re.compile(pattern)
    except re.error as exc:
        return f"invalid regex: {exc}"
    return None


async def add_auto_response(
    guild: discord.Guild,
    trigger: str | None = None,
    response: str | None = None,
    match: str | None = "contains",
    channel: str | None = None,
    reply: bool | str | None = True,
    delete_trigger: bool | str | None = False,
    cooldown_seconds: int | str | None = 10,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Reply automatically (no AI) when a member's message matches `trigger`."""
    if requester is None:
        return refuse("internal: missing requester")
    trig = (trigger or "").strip()
    text = (response or "").strip()
    if not trig or not text:
        return refuse("trigger and response are required")
    if len(text) > 2000:
        return refuse("response too long (max 2000 chars)")
    mt = (match or "contains").strip().lower()
    if mt not in _MATCH_TYPES:
        return refuse("match must be contains, exact, starts, word, or regex")
    if mt == "regex":
        err = validate_regex(trig)
        if err:
            return refuse(err)
    channel_id = 0
    if channel and str(channel).strip().lower() not in {"all", "any", "everywhere", "none"}:
        ch = resolve_channel(guild, channel)
        if ch is None:
            return refuse("channel not found (or omit it to respond everywhere)")
        channel_id = ch.id
    existing = await db.a_list_auto_responses(guild.id)
    if len(existing) >= _MAX_RESPONSES:
        return refuse(f"max {_MAX_RESPONSES} auto-responses per server")
    try:
        cooldown = max(0, min(int(cooldown_seconds or 0), 3600))
    except (TypeError, ValueError):
        cooldown = 10

    rid = await db.a_add_auto_response(
        guild_id=guild.id,
        trigger=trig,
        response=text,
        match_type=mt,
        channel_id=channel_id,
        reply=bool(parse_bool(reply, True)),
        delete_trigger=bool(parse_bool(delete_trigger, False)),
        cooldown_seconds=cooldown,
        created_by=requester.id,
    )
    features.invalidate(guild.id)
    return result_json(
        True,
        action="add_auto_response",
        id=rid,
        trigger=trig,
        match=mt,
        channel_id=str(channel_id) if channel_id else None,
        placeholders=["{user}", "{mention}", "{server}", "{channel}"],
    )


async def list_auto_responses(guild: discord.Guild, **_: Any) -> str:
    rows = await db.a_list_auto_responses(guild.id)
    out = [
        {
            "id": r["id"],
            "trigger": r["trigger"],
            "match": r["match_type"],
            "response": str(r["response"])[:120],
            "channel_id": str(r["channel_id"]) if r["channel_id"] else None,
            "enabled": bool(r["enabled"]),
            "uses": r["uses"],
        }
        for r in rows
    ]
    return result_json(True, action="list_auto_responses", count=len(out), responses=out)


async def remove_auto_response(guild: discord.Guild, id: int | str | None = None, **_: Any) -> str:
    try:
        rid = int(str(id).strip().lstrip("#"))
    except (TypeError, ValueError):
        return refuse("id is required (see list_auto_responses)")
    if not await db.a_delete_auto_response(guild.id, rid):
        return refuse(f"no auto-response #{rid}")
    features.invalidate(guild.id)
    return result_json(True, action="remove_auto_response", id=rid)


async def toggle_auto_response(
    guild: discord.Guild,
    id: int | str | None = None,
    enabled: bool | str | None = None,
    **_: Any,
) -> str:
    try:
        rid = int(str(id).strip().lstrip("#"))
    except (TypeError, ValueError):
        return refuse("id is required (see list_auto_responses)")
    flag = parse_bool(enabled, None)
    if flag is None:
        return refuse("enabled must be true or false")
    if not await db.a_set_auto_response_enabled(guild.id, rid, flag):
        return refuse(f"no auto-response #{rid}")
    features.invalidate(guild.id)
    return result_json(True, action="toggle_auto_response", id=rid, enabled=flag)
