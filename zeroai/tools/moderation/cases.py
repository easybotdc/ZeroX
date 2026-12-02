"""SQLite moderation case files — distinct from warnings / member notes."""

from __future__ import annotations

from typing import Any

import discord

from zeroai.storage.db import db
from zeroai.tools.common import result_json
from zeroai.tools.perms import can_moderate, refuse
from zeroai.utils.resolve import resolve_member

_KINDS = {
    "warn": "warn",
    "warning": "warn",
    "kick": "kick",
    "ban": "ban",
    "timeout": "timeout",
    "note": "note",
    "other": "other",
}
_PUNITIVE = frozenset({"warn", "kick", "ban", "timeout"})


def _norm_kind(raw: str | None) -> str | None:
    if raw is None or not str(raw).strip():
        return None
    return _KINDS.get(str(raw).strip().lower())


def _case_row(r: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": r.get("id"),
        "member": r.get("member_name"),
        "member_id": str(r.get("member_id", "")),
        "kind": r.get("kind"),
        "reason": r.get("reason"),
        "extra": r.get("extra") or "",
        "by": r.get("created_by_name"),
        "by_id": str(r.get("created_by", "")),
        "at": r.get("created_at"),
        "closed": bool(r.get("closed") or r.get("closed_at") or r.get("closed_by")),
        "closed_by": r.get("closed_by"),
        "closed_note": r.get("closed_note") or r.get("close_note") or "",
        "closed_at": r.get("closed_at"),
    }


async def open_mod_case(
    guild: discord.Guild,
    member: str | None = None,
    kind: str | None = None,
    reason: str | None = None,
    extra: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    if requester is None:
        return refuse("internal: missing requester")
    target = await resolve_member(guild, member)
    if target is None:
        return refuse("member not found")

    canon = _norm_kind(kind)
    if canon is None:
        return refuse("kind must be warn, kick, ban, timeout, note, or other")

    if canon in _PUNITIVE:
        ok, why = can_moderate(guild, requester, target)
        if not ok:
            return refuse(why)

    note = (reason or "").strip()[:1000]
    if not note:
        return refuse("reason is required")

    cid = await db.a_add_case(
        guild_id=guild.id,
        member_id=target.id,
        member_name=getattr(target, "display_name", None) or target.name,
        kind=canon,
        reason=note,
        created_by=requester.id,
        created_by_name=getattr(requester, "display_name", None) or requester.name,
        extra=(extra or "").strip()[:2000],
    )
    total = await db.a_case_count(guild.id, member_id=target.id)
    return result_json(
        True,
        action="open_mod_case",
        case_id=cid,
        member=str(target),
        member_id=str(target.id),
        kind=canon,
        reason=note,
        extra=(extra or "").strip()[:400] or None,
        total_cases=total,
    )


async def list_mod_cases(
    guild: discord.Guild,
    member: str | None = None,
    limit: int | str | None = 20,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    try:
        lim = max(1, min(int(limit or 20), 50))
    except (TypeError, ValueError):
        lim = 20

    member_id = None
    name = None
    if member:
        target = await resolve_member(guild, member)
        if target is None:
            return refuse("member not found")
        member_id = target.id
        name = str(target)

    rows = await db.a_list_cases(guild.id, member_id=member_id, limit=lim)
    out = [_case_row(r) for r in rows]
    total = await db.a_case_count(guild.id, member_id=member_id)
    return result_json(
        True,
        action="list_mod_cases",
        member=name,
        count=len(out),
        total=total,
        cases=out,
    )


async def get_mod_case(
    guild: discord.Guild,
    case_id: int | str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    if case_id is None:
        return refuse("case_id is required")
    try:
        cid = int(case_id)
    except (TypeError, ValueError):
        return refuse("case_id must be an integer")
    row = await db.a_get_case(guild.id, cid)
    if not row:
        return refuse(f"no case #{cid} on this server")
    return result_json(True, action="get_mod_case", case=_case_row(row))


async def close_mod_case(
    guild: discord.Guild,
    case_id: int | str | None = None,
    note: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    if requester is None:
        return refuse("internal: missing requester")
    if case_id is None:
        return refuse("case_id is required")
    try:
        cid = int(case_id)
    except (TypeError, ValueError):
        return refuse("case_id must be an integer")

    existing = await db.a_get_case(guild.id, cid)
    if not existing:
        return refuse(f"no case #{cid} on this server")

    text = (note or "").strip()[:1000]
    ok = await db.a_close_case(guild.id, cid, requester.id, note=text)
    if ok is False:
        return refuse(f"could not close case #{cid}")
    return result_json(
        True,
        action="close_mod_case",
        case_id=cid,
        note=text or None,
        closed_by=str(requester.id),
    )
