"""Temporary bans and temporary roles — not Discord timeout, not a permanent ban.

Schedule rows via db.a_add_temp_action. A caller elsewhere polls fire_due_temp_actions.
This file does not start a background loop.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any

import discord

from zeroai.storage.db import db
from zeroai.tools.common import result_json
from zeroai.tools.perms import (
    bot_member,
    can_manage_role,
    can_moderate,
    can_rank_member,
    refuse,
)
from zeroai.utils.resolve import parse_duration_seconds, resolve_member, resolve_role

log = logging.getLogger("zeroai.tempmod")

_MIN_SECONDS = 60
_MAX_SECONDS = 30 * 86400
# Stop retrying an expiry that keeps failing (bot kicked, perms gone) after this long
_GIVE_UP_AFTER = 3 * 86400


def _clamp_duration(duration: str | int | float | None) -> tuple[int | None, str | None]:
    seconds = parse_duration_seconds(duration)
    if seconds is None or seconds <= 0:
        return None, "need a duration like 10m, 1h, 1d"
    if seconds < _MIN_SECONDS:
        return None, "duration must be at least 60 seconds"
    if seconds > _MAX_SECONDS:
        return None, "duration max is 30 days"
    return seconds, None


def _payload_dict(row: dict[str, Any]) -> dict[str, Any]:
    raw = row.get("payload_json", row.get("payload", {}))
    if isinstance(raw, dict):
        return raw
    if raw is None or raw == "":
        return {}
    try:
        data = json.loads(str(raw))
        return data if isinstance(data, dict) else {}
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}


async def tempban_member(
    guild: discord.Guild,
    member: str | None = None,
    duration: str | int | None = None,
    reason: str | None = None,
    delete_message_seconds: int | str | None = 0,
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

    ok, why = can_moderate(guild, requester, target)
    if not ok:
        return refuse(why)

    me = bot_member(guild)
    if me is None or not (me.guild_permissions.ban_members or me.guild_permissions.administrator):
        return refuse("bot lacks Ban Members")

    seconds, err = _clamp_duration(duration)
    if err or seconds is None:
        return refuse(err or "invalid duration")

    del_secs = max(0, min(parse_duration_seconds(delete_message_seconds) or 0, 604800))

    reason_text = reason or f"ZeroX tempban by {requester}"
    member_name = getattr(target, "display_name", None) or target.name
    uid = target.id
    due_at = time.time() + seconds
    payload_json = json.dumps({"member_id": uid, "reason": reason_text}, separators=(",", ":"))
    tid = await db.a_add_temp_action(
        guild.id,
        "tempban",
        uid,
        member_name,
        due_at,
        payload_json,
        requester.id,
        getattr(requester, "display_name", None) or requester.name,
    )

    try:
        await target.ban(reason=reason_text, delete_message_seconds=del_secs)
    except discord.Forbidden:
        await db.a_delete_temp_action(tid)
        return refuse("bot forbidden from banning that member")
    except discord.HTTPException as exc:
        await db.a_delete_temp_action(tid)
        return refuse(f"discord error: {exc}")
    return result_json(
        True,
        action="tempban_member",
        temp_action_id=tid,
        member=f"{member_name} ({uid})",
        member_id=str(uid),
        seconds=seconds,
        due_at=due_at,
        delete_message_seconds=del_secs,
        reason=reason_text[:400],
    )


async def temprole_member(
    guild: discord.Guild,
    member: str | None = None,
    role: str | None = None,
    duration: str | int | None = None,
    reason: str | None = None,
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

    ok, why = can_rank_member(guild, requester, target)
    if not ok:
        return refuse(why)

    r = resolve_role(guild, role)
    if r is None:
        return refuse("role not found")
    if r.is_default():
        return refuse("@everyone is already on everyone")
    if r.managed:
        return refuse("cannot assign managed/integration roles")

    ok, why = can_manage_role(guild, r)
    if not ok:
        return refuse(why)

    me = bot_member(guild)
    if me is None or not (me.guild_permissions.manage_roles or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Roles")

    # Administrator roles ARE allowed when the bot itself has Administrator.
    if r.permissions.administrator and not me.guild_permissions.administrator:
        return refuse("bot needs Administrator itself to assign Administrator roles")

    seconds, err = _clamp_duration(duration)
    if err or seconds is None:
        return refuse(err or "invalid duration")

    if r in target.roles:
        return refuse("member already has that role")

    reason_text = reason or f"ZeroX temprole by {requester}"
    due_at = time.time() + seconds
    payload_json = json.dumps(
        {"role_id": r.id, "member_id": target.id, "reason": reason_text},
        separators=(",", ":"),
    )
    tid = await db.a_add_temp_action(
        guild.id,
        "temprole",
        target.id,
        getattr(target, "display_name", None) or target.name,
        due_at,
        payload_json,
        requester.id,
        getattr(requester, "display_name", None) or requester.name,
    )
    try:
        await target.add_roles(r, reason=reason_text)
    except discord.Forbidden:
        await db.a_delete_temp_action(tid)
        return refuse("bot forbidden from adding that role")
    except discord.HTTPException as exc:
        await db.a_delete_temp_action(tid)
        return refuse(f"discord error: {exc}")
    return result_json(
        True,
        action="temprole_member",
        temp_action_id=tid,
        member=str(target),
        member_id=str(target.id),
        role=r.name,
        role_id=str(r.id),
        seconds=seconds,
        due_at=due_at,
        reason=reason_text[:400],
    )


async def fire_due_temp_actions(bot: discord.Client) -> int:
    """Claim expired rows, apply, unclaim on transient failure so bans/roles are not stuck."""
    rows = await db.a_due_temp_actions(time.time())
    fired = 0
    for row in rows or []:
        rid = row.get("id")
        if rid is None:
            continue
        try:
            marked = await db.a_mark_temp_fired(rid)
        except Exception:
            log.exception("failed to mark temp action %s fired", rid)
            continue
        if marked is False:
            continue
        try:
            ok = await _apply_temp_row(bot, row)
        except Exception:
            log.exception("failed to apply temp action %s after marking fired", rid)
            ok = False
        if ok:
            fired += 1
        elif time.time() - float(row.get("due_at") or 0) > _GIVE_UP_AFTER:
            log.warning("giving up on temp action %s (%s) after repeated failures", rid, row.get("kind"))
        else:
            await db.a_unmark_temp_fired(rid)
    return fired


async def _apply_temp_row(bot: discord.Client, row: dict[str, Any]) -> bool:
    try:
        gid = int(row.get("guild_id") or 0)
        uid = int(row.get("member_id") or 0)
    except (TypeError, ValueError):
        return True

    guild = bot.get_guild(gid)
    if guild is None:
        return False

    kind = str(row.get("kind") or "").strip().lower()
    payload = _payload_dict(row)
    reason = str(payload.get("reason") or "ZeroX temp action expired")[:200]

    if kind == "tempban":
        me = bot_member(guild)
        if me is None or not (me.guild_permissions.ban_members or me.guild_permissions.administrator):
            log.warning("skip tempban unban in %s — bot lacks Ban Members", gid)
            return False
        try:
            await guild.unban(discord.Object(id=uid), reason=reason)
        except discord.NotFound:
            return True
        except (discord.Forbidden, discord.HTTPException) as exc:
            log.warning("tempban unban failed guild=%s user=%s: %s", gid, uid, exc)
            return False
        return True

    if kind == "temprole":
        try:
            role_id = int(payload.get("role_id") or 0)
        except (TypeError, ValueError):
            return True
        role = guild.get_role(role_id)
        if role is None or role.is_default():
            return True
        member = guild.get_member(uid)
        if member is None:
            try:
                member = await guild.fetch_member(uid)
            except discord.NotFound:
                return True
            except discord.HTTPException:
                return False
        if role not in member.roles:
            return True
        try:
            await member.remove_roles(role, reason=reason)
        except (discord.Forbidden, discord.HTTPException) as exc:
            log.warning("temprole remove failed guild=%s user=%s role=%s: %s", gid, uid, role_id, exc)
            return False
        return True

    return True
