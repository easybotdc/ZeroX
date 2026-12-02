"""Extra moderation: warnings, member notes, purge-by-user, mass timeout."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import discord

from zeroai.core.config import PURGE_MAX
from zeroai.storage.db import db
from zeroai.tools.common import parse_bool, result_json
from zeroai.tools.perms import can_moderate, refuse
from zeroai.utils.resolve import (
    parse_duration_seconds,
    resolve_channel,
    resolve_member,
)


def _split_names(raw: str | list[str] | None) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    return [p.strip() for p in str(raw).replace(";", ",").split(",") if p.strip()]


async def warn_member(
    guild: discord.Guild,
    member: str | None = None,
    reason: str | None = None,
    dm: bool | str | None = False,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    if requester is None:
        return refuse("internal: missing requester")
    target = await resolve_member(guild, member)
    if target is None:
        return refuse("member not found")
    ok, why = can_moderate(guild, requester, target)
    if not ok:
        return refuse(why)
    note = (reason or "warned").strip()[:1000] or "warned"
    wid = await db.a_add_warning(
        guild_id=guild.id,
        member_id=target.id,
        member_name=getattr(target, "display_name", None) or target.name,
        reason=note,
        created_by=requester.id,
        created_by_name=getattr(requester, "display_name", None) or requester.name,
    )
    count = await db.a_warning_count(guild.id, target.id)

    dm_sent = None
    if parse_bool(dm, False):
        try:
            await target.send(f"⚠️ You were warned in **{guild.name}**: {note}"[:2000])
            dm_sent = True
        except discord.HTTPException:
            dm_sent = False

    escalation = await _apply_policy(guild, requester, target, count)
    return result_json(
        True,
        action="warn_member",
        warning_id=wid,
        member=str(target),
        member_id=str(target.id),
        reason=note,
        total_warnings=count,
        dm_sent=dm_sent,
        escalation=escalation,
    )


# --- automatic escalation (set_warning_policy) ---

_POLICY_ACTIONS = {"timeout", "kick", "ban"}


def _parse_policy(raw: str) -> tuple[list[dict[str, Any]] | None, str | None]:
    """'3:timeout:1h, 5:kick, 7:ban' → [{count, action, duration}]"""
    rules: list[dict[str, Any]] = []
    for chunk in str(raw).replace(";", ",").split(","):
        bits = [b.strip().lower() for b in chunk.split(":") if b.strip()]
        if not bits:
            continue
        if len(bits) < 2 or not bits[0].isdigit():
            return None, f"bad rule {chunk.strip()!r} — use count:action[:duration] like 3:timeout:1h"
        count, action = int(bits[0]), bits[1]
        if action not in _POLICY_ACTIONS:
            return None, f"action must be timeout, kick, or ban (got {action!r})"
        rule: dict[str, Any] = {"count": max(1, min(count, 100)), "action": action}
        if action == "timeout":
            secs = parse_duration_seconds(bits[2]) if len(bits) > 2 else 3600
            if not secs:
                return None, f"bad timeout duration in {chunk.strip()!r}"
            rule["seconds"] = min(secs, 28 * 86400)
        rules.append(rule)
    rules.sort(key=lambda r: r["count"])
    return rules, None


async def _apply_policy(guild: discord.Guild, requester: discord.Member, target: discord.Member, count: int) -> str | None:
    rules = await db.a_get_json_setting(guild.id, "_warn_policy", []) or []
    rule = next((r for r in rules if int(r.get("count") or 0) == count), None)
    if rule is None:
        return None
    reason = f"ZeroX: reached {count} warnings"
    try:
        if rule["action"] == "timeout":
            await target.timeout_for(timedelta(seconds=int(rule.get("seconds") or 3600)), reason=reason)
        elif rule["action"] == "kick":
            await target.kick(reason=reason)
        elif rule["action"] == "ban":
            await target.ban(reason=reason, delete_message_seconds=0)
    except discord.HTTPException as exc:
        return f"policy {rule['action']} failed: {exc}"
    return f"auto-{rule['action']} at {count} warnings"


async def set_warning_policy(
    guild: discord.Guild,
    rules: str | None = None,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Auto-punish on warning counts, e.g. '3:timeout:1h, 5:kick, 7:ban'. 'off' clears it."""
    if requester is None:
        return refuse("internal: missing requester")
    text = (rules or "").strip()
    if not text or text.lower() in {"off", "none", "clear", "disable"}:
        await db.a_set_json_setting(guild.id, "_warn_policy", None)
        return result_json(True, action="set_warning_policy", rules=[], enabled=False)
    parsed, err = _parse_policy(text)
    if err or not parsed:
        return refuse(err or "no rules given")
    await db.a_set_json_setting(guild.id, "_warn_policy", parsed, updated_by=requester.id)
    return result_json(True, action="set_warning_policy", rules=parsed, enabled=True)


async def get_warning_policy(guild: discord.Guild, **_: Any) -> str:
    rules = await db.a_get_json_setting(guild.id, "_warn_policy", []) or []
    return result_json(True, action="get_warning_policy", enabled=bool(rules), rules=rules)


async def list_warnings(
    guild: discord.Guild,
    member: str | None = None,
    limit: int | str | None = 20,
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
    rows = await db.a_list_warnings(guild.id, member_id=member_id, limit=lim)
    out = [
        {
            "id": r["id"],
            "member": r["member_name"],
            "member_id": str(r["member_id"]),
            "reason": r["reason"],
            "by": r["created_by_name"],
            "at": r["created_at"],
        }
        for r in rows
    ]
    return result_json(True, action="list_warnings", member=name, count=len(out), warnings=out)


async def remove_warning(
    guild: discord.Guild,
    warning_id: int | str | None = None,
    **_: Any,
) -> str:
    if warning_id is None:
        return refuse("warning_id is required")
    try:
        wid = int(warning_id)
    except (TypeError, ValueError):
        return refuse("warning_id must be an integer")
    ok = await db.a_delete_warning(guild.id, wid)
    if not ok:
        return refuse(f"no warning #{wid} on this server")
    return result_json(True, action="remove_warning", warning_id=wid)


async def clear_warnings(
    guild: discord.Guild,
    member: str | None = None,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    if requester is None:
        return refuse("internal: missing requester")
    target = await resolve_member(guild, member)
    if target is None:
        return refuse("member not found")
    n = await db.a_clear_warnings(guild.id, target.id)
    return result_json(True, action="clear_warnings", member=str(target), deleted=n)


async def note_member(
    guild: discord.Guild,
    member: str | None = None,
    note: str | None = None,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    if requester is None:
        return refuse("internal: missing requester")
    target = await resolve_member(guild, member)
    if target is None:
        return refuse("member not found")
    text = (note or "").strip()
    if not text:
        return refuse("note is required")
    nid = await db.a_add_member_note(
        guild_id=guild.id,
        member_id=target.id,
        member_name=getattr(target, "display_name", None) or target.name,
        note=text,
        created_by=requester.id,
        created_by_name=getattr(requester, "display_name", None) or requester.name,
    )
    return result_json(True, action="note_member", note_id=nid, member=str(target), note=text[:400])


async def list_member_notes(
    guild: discord.Guild,
    member: str | None = None,
    limit: int | str | None = 15,
    **_: Any,
) -> str:
    target = await resolve_member(guild, member)
    if target is None:
        return refuse("member not found")
    try:
        lim = max(1, min(int(limit or 15), 40))
    except (TypeError, ValueError):
        lim = 15
    rows = await db.a_list_member_notes(guild.id, target.id, limit=lim)
    out = [{"id": r["id"], "note": r["note"], "by": r["created_by_name"], "at": r["created_at"]} for r in rows]
    return result_json(True, action="list_member_notes", member=str(target), count=len(out), notes=out)


async def clear_member_notes(
    guild: discord.Guild,
    member: str | None = None,
    note_id: int | str | None = None,
    **_: Any,
) -> str:
    target = await resolve_member(guild, member)
    if target is None:
        return refuse("member not found")
    if note_id is not None:
        try:
            nid = int(note_id)
        except (TypeError, ValueError):
            return refuse("note_id must be an integer")
        ok = await db.a_delete_member_note(guild.id, nid)
        if not ok:
            return refuse(f"no note #{nid}")
        return result_json(True, action="clear_member_notes", deleted_id=nid)
    n = await db.a_clear_member_notes(guild.id, target.id)
    return result_json(True, action="clear_member_notes", member=str(target), deleted=n)


async def purge_user_messages(
    guild: discord.Guild,
    member: str | None = None,
    amount: int | str | None = 20,
    channel: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    """Delete recent messages from one member in a channel (scan cap 200, delete cap PURGE_MAX)."""
    if requester is None:
        return refuse("internal: missing requester")
    target = await resolve_member(guild, member)
    if target is not None:
        ok, why = can_moderate(guild, requester, target)
        if not ok:
            return refuse(why)
        target_id, target_name = target.id, str(target)
    else:
        # Raiders often leave before cleanup — accept a raw user id / mention too
        raw = str(member or "").strip().strip("<@!>")
        if not raw.isdigit():
            return refuse("member not found (pass a user id if they already left)")
        target_id, target_name = int(raw), raw

    ch = resolve_channel(guild, channel, fallback=current_channel)
    if not isinstance(ch, (discord.TextChannel, discord.Thread)):
        return refuse("can only purge text channels or threads")
    me = guild.me
    if me is None:
        return refuse("bot member not available")
    perms = ch.permissions_for(me)
    if not (perms.manage_messages or perms.administrator):
        return refuse("bot lacks Manage Messages")

    try:
        cap = max(1, min(int(amount or 20), PURGE_MAX))
    except (TypeError, ValueError):
        return refuse("amount must be an integer")

    to_delete: list[discord.Message] = []
    try:
        async for msg in ch.history(limit=200):
            if msg.author.id == target_id:
                to_delete.append(msg)
                if len(to_delete) >= cap:
                    break
    except discord.Forbidden:
        return refuse("bot forbidden from reading that channel")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    if not to_delete:
        return refuse("no recent messages from that member in the last 200")

    try:
        if hasattr(ch, "delete_messages") and len(to_delete) > 1:
            await ch.delete_messages(to_delete)  # type: ignore[union-attr]
        else:
            for msg in to_delete:
                await msg.delete(reason=f"ZeroX purge_user by {requester}")
    except discord.Forbidden:
        return refuse("bot forbidden from deleting those messages")
    except discord.HTTPException:
        deleted = 0
        for msg in to_delete:
            try:
                await msg.delete(reason=f"ZeroX purge_user by {requester}")
                deleted += 1
            except (discord.Forbidden, discord.HTTPException):
                continue
        if not deleted:
            return refuse("could not delete any of those messages")
        return result_json(
            True,
            action="purge_user_messages",
            channel=getattr(ch, "name", str(ch.id)),
            member=target_name,
            deleted=deleted,
            requested=cap,
            scanned_up_to=200,
        )

    return result_json(
        True,
        action="purge_user_messages",
        channel=getattr(ch, "name", str(ch.id)),
        member=target_name,
        deleted=len(to_delete),
        requested=cap,
        scanned_up_to=200,
    )


async def mass_timeout(
    guild: discord.Guild,
    members: str | list[str] | None = None,
    duration: str | int | None = None,
    reason: str | None = None,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    if requester is None:
        return refuse("internal: missing requester")
    names = list(dict.fromkeys(_split_names(members)))
    if not names:
        return refuse("members required (comma-separated, max 10)")
    if len(names) > 10:
        return refuse("max 10 members per mass_timeout")
    seconds = parse_duration_seconds(duration)
    if seconds is None or seconds <= 0:
        return refuse("need a duration like 10m, 1h")
    seconds = min(seconds, 28 * 86400)

    me = guild.me
    if me is None or not (me.guild_permissions.moderate_members or me.guild_permissions.administrator):
        return refuse("bot lacks Timeout Members")

    reason_text = reason or f"ZeroX mass_timeout by {requester}"
    done: list[str] = []
    errors: list[str] = []
    for name in names:
        target = await resolve_member(guild, name)
        if target is None:
            errors.append(f"{name}: not found")
            continue
        ok, why = can_moderate(guild, requester, target)
        if not ok:
            errors.append(f"{name}: {why}")
            continue
        try:
            await target.timeout_for(timedelta(seconds=seconds), reason=reason_text)
            done.append(str(target))
        except (discord.Forbidden, discord.HTTPException) as exc:
            errors.append(f"{name}: {exc}")
    if not done:
        return refuse("timed out nobody: " + "; ".join(errors[:5]))
    return result_json(
        True,
        action="mass_timeout",
        seconds=seconds,
        timed_out=done,
        count=len(done),
        errors=errors or None,
    )
