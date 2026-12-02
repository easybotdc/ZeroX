"""Server security tools: member quarantine, server lockdown, and permission auditing."""

from __future__ import annotations

import asyncio
import datetime
import logging
import re
from typing import Any

import discord

from zeroai.storage.db import db
from zeroai.tools.common import (
    BULK_INLINE_MAX,
    bulk_member_job,
    gather_limited,
    lock_overwrite_bits,
    merge_overwrite,
    parse_bool,
    result_json,
    spawn_background,
)
from zeroai.tools.perms import (
    bot_member,
    can_moderate,
    refuse,
)
from zeroai.utils.resolve import resolve_member

log = logging.getLogger("zeroai.tools.moderation.security")

_QUARANTINE_ROLE_NAME = "Quarantined"


def _as_utc(dt: datetime.datetime | None) -> datetime.datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=datetime.timezone.utc)
    return dt


async def _get_or_create_quarantine_role(guild: discord.Guild) -> discord.Role | None:
    role = discord.utils.get(guild.roles, name=_QUARANTINE_ROLE_NAME)
    if role is not None:
        return role

    me = bot_member(guild)
    if me is None or not (me.guild_permissions.manage_roles or me.guild_permissions.administrator):
        return None

    try:
        role = await guild.create_role(
            name=_QUARANTINE_ROLE_NAME,
            color=discord.Color.dark_gray(),
            permissions=discord.Permissions.none(),
            reason="ZeroX: quarantine role for suspicious/compromised accounts",
        )
    except (discord.Forbidden, discord.HTTPException):
        return None

    await _isolate_quarantine_role(guild, role)
    return role


async def _isolate_quarantine_role(guild: discord.Guild, role: discord.Role) -> int:
    """Deny view/send/connect for the quarantine role on every channel (text, voice, forum, categories).

    Runs in parallel — Discord rate-limits overwrite edits per channel.
    """
    deny = discord.PermissionOverwrite(
        view_channel=False,
        send_messages=False,
        connect=False,
        add_reactions=False,
        create_public_threads=False,
        create_private_threads=False,
        send_messages_in_threads=False,
    )
    targets = [c for c in guild.channels if c.overwrites_for(role) != deny]
    results = await gather_limited(
        c.set_permissions(role, overwrite=deny, reason="ZeroX quarantine role isolation") for c in targets
    )
    return sum(1 for r in results if not isinstance(r, Exception))


async def quarantine_member(
    guild: discord.Guild,
    member: str | None = None,
    reason: str | None = None,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Strip all roles from a compromised or suspicious user and assign a Quarantined role.

    Their original roles are saved in SQLite so they can be restored later via unquarantine_member.
    """
    if requester is None:
        return refuse("internal: missing requester")

    target = await resolve_member(guild, member)
    if target is None:
        return refuse("member not found")

    ok, why = can_moderate(guild, requester, target)
    if not ok:
        return refuse(why)

    me = bot_member(guild)
    if me is None or not (me.guild_permissions.manage_roles or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Roles")

    if await db.a_get_quarantine(guild.id, target.id):
        # Re-quarantining would overwrite the saved roles with just [Quarantined]
        return refuse(f"{target} is already quarantined — unquarantine_member first")

    q_role = await _get_or_create_quarantine_role(guild)
    if q_role is None:
        return refuse("could not find or create the Quarantined role (check Manage Roles permission)")
    if q_role >= me.top_role and guild.owner_id != me.id:
        return refuse("the Quarantined role is above ZeroX's top role — move ZeroX higher")

    # Save original non-default roles
    original_roles = [r for r in target.roles if not r.is_default() and not r.managed and r != q_role]
    original_role_ids = [r.id for r in original_roles]

    await db.a_save_quarantine(
        guild_id=guild.id,
        member_id=target.id,
        role_ids=original_role_ids,
        reason=reason or "Quarantined by staff",
        quarantined_by=requester.id,
    )

    try:
        # Strip current roles and add quarantine role
        roles_to_keep: list[Any] = [r for r in target.roles if r.is_default() or r.managed]
        roles_to_keep.append(q_role)
        await target.edit(roles=roles_to_keep, reason=f"Quarantined by {requester}: {reason or 'no reason'}")
    except discord.Forbidden:
        await db.a_delete_quarantine(guild.id, target.id)
        return refuse("forbidden: could not update member roles")
    except discord.HTTPException as exc:
        await db.a_delete_quarantine(guild.id, target.id)
        return refuse(f"discord error: {exc}")

    return result_json(
        True,
        action="quarantine_member",
        member=str(target),
        member_id=str(target.id),
        roles_stripped=len(original_roles),
        quarantine_role=q_role.name,
        reason=reason,
    )


async def unquarantine_member(
    guild: discord.Guild,
    member: str | None = None,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Remove quarantine from a member and automatically restore their original roles."""
    if requester is None:
        return refuse("internal: missing requester")

    target = await resolve_member(guild, member)
    if target is None:
        return refuse("member not found")

    record = await db.a_get_quarantine(guild.id, target.id)
    if not record:
        return refuse(f"{target.mention} is not recorded as quarantined")

    me = bot_member(guild)
    if me is None or not (me.guild_permissions.manage_roles or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Roles")

    q_role = discord.utils.get(guild.roles, name=_QUARANTINE_ROLE_NAME)
    saved_role_ids = record.get("role_ids", [])
    restored_roles = []
    for rid in saved_role_ids:
        r = guild.get_role(rid)
        if r and not r.managed and not r.is_default() and r < me.top_role:
            restored_roles.append(r)

    # Build new role list
    new_roles: list[Any] = [r for r in target.roles if r != q_role]
    for r in restored_roles:
        if r not in new_roles:
            new_roles.append(r)

    try:
        await target.edit(roles=new_roles, reason=f"Unquarantined by {requester}")
        await db.a_delete_quarantine(guild.id, target.id)
    except discord.Forbidden:
        return refuse("forbidden: could not restore roles")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    return result_json(
        True,
        action="unquarantine_member",
        member=str(target),
        member_id=str(target.id),
        roles_restored=[r.name for r in restored_roles],
    )


async def list_quarantined_members(guild: discord.Guild, **_: Any) -> str:
    """List all members currently under quarantine."""
    records = await db.a_list_quarantined(guild.id)
    out = []
    for r in records:
        mem = guild.get_member(r["member_id"])
        out.append({
            "member_id": str(r["member_id"]),
            "member_name": str(mem) if mem else "Left Server",
            "reason": r.get("reason"),
            "quarantined_at": r.get("quarantined_at"),
            "saved_role_count": len(r.get("role_ids", [])),
        })

    return result_json(True, action="list_quarantined_members", count=len(out), quarantined=out)


async def lockdown_server(
    guild: discord.Guild,
    reason: str | None = None,
    dry_run: bool | str | None = False,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Emergency lockdown: sets @everyone Send Messages to False across all public text channels.

    Records modified channels in SQLite so unlockdown_server can restore them.
    Supports dry_run=true to preview affected channels.
    """
    if requester is None:
        return refuse("internal: missing requester")

    is_dry = bool(parse_bool(dry_run, False))
    me = bot_member(guild)
    if me is None or not (me.guild_permissions.manage_channels or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Channels")

    existing_lock = await db.a_get_lockdown(guild.id)
    if existing_lock and not is_dry:
        return refuse("server is already locked down; use unlockdown_server first")

    everyone = guild.default_role
    affected: list[Any] = []
    for ch in guild.channels:
        if isinstance(ch, (discord.CategoryChannel, discord.StageChannel)):
            continue
        if not hasattr(ch, "send") and not isinstance(ch, discord.ForumChannel):
            continue
        effective = ch.permissions_for(everyone)
        # Only channels the public can actually see and post in
        if effective.view_channel and (effective.send_messages or effective.send_messages_in_threads):
            affected.append(ch)

    if is_dry:
        return result_json(
            True,
            action="lockdown_server",
            dry_run=True,
            channels_to_lock=[c.name for c in affected][:50],
            count=len(affected),
            hint="pass dry_run=false to execute the lockdown",
        )

    # Remember each channel's previous @everyone bits so unlockdown restores them exactly
    saved: list[dict[str, Any]] = []
    for ch in affected:
        ow = ch.overwrites_for(everyone)
        saved.append({"id": ch.id, "prev": {b: getattr(ow, b, None) for b in lock_overwrite_bits(ch)}})
    # Save BEFORE editing: if anything dies midway, unlockdown_server can still undo it
    await db.a_save_lockdown(
        guild_id=guild.id,
        channel_ids=saved,
        reason=reason or "Emergency lockdown",
        locked_by=requester.id,
    )

    why = f"Emergency server lockdown by {requester}: {reason or 'security event'}"
    # Merge (never replace) so hidden channels stay hidden
    results = await gather_limited(
        ch.set_permissions(
            everyone,
            overwrite=merge_overwrite(ch.overwrites_for(everyone), deny=lock_overwrite_bits(ch)),
            reason=why,
        )
        for ch in affected
    )
    failed = sum(1 for r in results if isinstance(r, Exception))

    return result_json(
        True,
        action="lockdown_server",
        locked_channels_count=len(affected) - failed,
        failed_count=failed,
        reason=reason,
        hint="use unlockdown_server when the event is resolved",
    )


async def unlockdown_server(
    guild: discord.Guild,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Restore channel send permissions after an emergency lockdown."""
    if requester is None:
        return refuse("internal: missing requester")

    me = bot_member(guild)
    if me is None or not (me.guild_permissions.manage_channels or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Channels")

    record = await db.a_get_lockdown(guild.id)
    if not record:
        return refuse("no active server lockdown record found")

    everyone = guild.default_role
    jobs = []
    for entry in record.get("channel_ids", []):
        # New records: {"id", "prev": {bit: True/False/None}}; old records: bare channel ids
        if isinstance(entry, dict):
            cid, prev = int(entry.get("id") or 0), dict(entry.get("prev") or {})
        else:
            cid, prev = int(entry), {"send_messages": None}
        ch = guild.get_channel(cid)
        if ch is None or not hasattr(ch, "set_permissions"):
            continue
        ow = ch.overwrites_for(everyone)
        for bit, value in prev.items():
            if hasattr(ow, bit):
                setattr(ow, bit, value)
        jobs.append(
            ch.set_permissions(
                everyone,
                overwrite=None if ow.is_empty() else ow,
                reason=f"Server lockdown lifted by {requester}",
            )
        )
    results = await gather_limited(jobs)
    failed = sum(1 for r in results if isinstance(r, Exception))

    await db.a_delete_lockdown(guild.id)

    return result_json(
        True,
        action="unlockdown_server",
        unlocked_channels_count=len(jobs) - failed,
        failed_count=failed,
    )


async def audit_permissions(guild: discord.Guild, **_: Any) -> str:
    """Scan the server for dangerous permission leakage and security risks.

    Checks @everyone role permissions, administrator assignments, and public channels.
    """
    everyone = guild.default_role
    risks: list[str] = []
    notices: list[str] = []

    # 1. Check @everyone risky permissions
    if everyone.permissions.administrator:
        risks.append("CRITICAL: @everyone has the Administrator permission!")
    if everyone.permissions.manage_guild:
        risks.append("CRITICAL: @everyone has Manage Server permission!")
    if everyone.permissions.manage_roles:
        risks.append("CRITICAL: @everyone has Manage Roles permission!")
    if everyone.permissions.manage_channels:
        risks.append("HIGH: @everyone has Manage Channels permission!")
    if everyone.permissions.ban_members:
        risks.append("HIGH: @everyone has Ban Members permission!")
    if everyone.permissions.kick_members:
        risks.append("HIGH: @everyone has Kick Members permission!")
    if everyone.permissions.mention_everyone:
        notices.append("@everyone has Mention Everyone enabled.")
    if everyone.permissions.manage_messages:
        risks.append("HIGH: @everyone has Manage Messages permission!")

    # 2. Count admin roles
    admin_roles = [r.name for r in guild.roles if r.permissions.administrator and not r.managed]
    if len(admin_roles) > 5:
        notices.append(f"{len(admin_roles)} roles have Administrator: {', '.join(admin_roles[:5])}...")

    # 3. Scan public channels where everyone can mention @everyone
    mention_chans = []
    for ch in guild.text_channels:
        ov = ch.overwrites_for(everyone)
        if ov.mention_everyone is True:
            mention_chans.append(ch.name)
    if mention_chans:
        notices.append(f"Channels where @everyone can ping @everyone: {', '.join(mention_chans[:5])}")

    return result_json(
        True,
        action="audit_permissions",
        risk_level="HIGH" if risks else ("MODERATE" if notices else "LOW"),
        risks=risks,
        notices=notices,
        admin_roles=admin_roles,
        server_name=guild.name,
        member_count=guild.member_count,
    )


async def mass_kick_recent_joins(
    guild: discord.Guild,
    minutes: int | str = 15,
    account_age_hours: int | str | None = None,
    dry_run: bool | str = True,
    reason: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: Any = None,
    **_: Any,
) -> str:
    """Anti-raid tool: mass kicks members who joined in the last N minutes."""
    if requester is None:
        return refuse("internal: missing requester")
    me = bot_member(guild)
    if me is None or not (me.guild_permissions.kick_members or me.guild_permissions.administrator):
        return refuse("bot lacks Kick Members")

    try:
        mins = max(1, int(minutes))
    except (TypeError, ValueError):
        mins = 15

    age_hours_cutoff = None
    if account_age_hours is not None:
        try:
            age_hours_cutoff = max(1, int(account_age_hours))
        except (TypeError, ValueError):
            pass

    is_dry = parse_bool(dry_run)
    if is_dry is None:
        is_dry = True

    now = discord.utils.utcnow()
    cutoff_time = now - datetime.timedelta(minutes=mins)

    candidates: list[discord.Member] = []
    for m in guild.members:
        if m.id == requester.id or m.id == guild.owner_id or m.bot:
            continue
        m_joined = _as_utc(m.joined_at)
        if m_joined and m_joined >= cutoff_time:
            ok, _why = can_moderate(guild, requester, m)
            if not ok:
                continue
            if age_hours_cutoff is not None:
                m_created = _as_utc(m.created_at)
                if m_created:
                    acc_age = (now - m_created).total_seconds() / 3600.0
                    if acc_age > age_hours_cutoff:
                        continue
            candidates.append(m)

    if is_dry:
        sample_list = []
        for cand in candidates[:20]:
            mj = _as_utc(cand.joined_at)
            sample_list.append(
                {
                    "id": str(cand.id),
                    "name": str(cand),
                    "joined_ago_seconds": int((now - mj).total_seconds()) if mj else 0,
                }
            )
        return result_json(
            True,
            action="mass_kick_recent_joins",
            dry_run=True,
            matched_count=len(candidates),
            sample=sample_list,
            message=f"Dry run: {len(candidates)} recent joiners would be kicked. Re-run with dry_run=false to execute.",
        )

    kick_reason = f"Anti-raid mass kick by {requester}: {reason or 'joined in last ' + str(mins) + 'm'}"

    async def _kick(m: discord.Member) -> None:
        await m.kick(reason=kick_reason)

    if len(candidates) > BULK_INLINE_MAX:
        spawn_background(
            bulk_member_job(candidates, _kick, label="anti-raid mass kick", report_to=current_channel, delay=0.1),
            name=f"zeroai-masskick-{guild.id}",
        )
        return result_json(
            True,
            action="mass_kick_recent_joins",
            started_in_background=True,
            members=len(candidates),
            hint="kicking in the background — I'll post here when done",
        )

    kicked, failed = await bulk_member_job(candidates, _kick, label="mass kick", delay=0.1)
    return result_json(
        True,
        action="mass_kick_recent_joins",
        dry_run=False,
        kicked_count=kicked,
        failed_count=failed,
        kicked=[str(m) for m in candidates[:25]],
        reason=reason,
    )


async def mass_ban_recent_joins(
    guild: discord.Guild,
    minutes: int | str = 15,
    delete_message_days: int | str = 1,
    dry_run: bool | str = True,
    reason: str | None = None,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Anti-raid tool: mass bans members who joined in the last N minutes and purges their recent messages."""
    if requester is None:
        return refuse("internal: missing requester")
    me = bot_member(guild)
    if me is None or not (me.guild_permissions.ban_members or me.guild_permissions.administrator):
        return refuse("bot lacks Ban Members")

    try:
        mins = max(1, int(minutes))
    except (TypeError, ValueError):
        mins = 15

    try:
        del_days = min(max(0, int(delete_message_days)), 7)
    except (TypeError, ValueError):
        del_days = 1

    is_dry = parse_bool(dry_run)
    if is_dry is None:
        is_dry = True

    now = discord.utils.utcnow()
    cutoff_time = now - datetime.timedelta(minutes=mins)

    candidates: list[discord.Member] = []
    for m in guild.members:
        if m.id == requester.id or m.id == guild.owner_id or m.bot:
            continue
        m_joined = _as_utc(m.joined_at)
        if m_joined and m_joined >= cutoff_time:
            ok, _why = can_moderate(guild, requester, m)
            if not ok:
                continue
            candidates.append(m)

    if is_dry:
        sample_list = []
        for cand in candidates[:20]:
            mj = _as_utc(cand.joined_at)
            sample_list.append(
                {
                    "id": str(cand.id),
                    "name": str(cand),
                    "joined_ago_seconds": int((now - mj).total_seconds()) if mj else 0,
                }
            )
        return result_json(
            True,
            action="mass_ban_recent_joins",
            dry_run=True,
            matched_count=len(candidates),
            sample=sample_list,
            message=f"Dry run: {len(candidates)} raiders would be banned. Re-run with dry_run=false to execute.",
        )

    ban_reason = f"Anti-raid mass ban by {requester}: {reason or 'joined in last ' + str(mins) + 'm'}"
    del_secs = del_days * 86400
    banned: list[str] = []
    failed = 0
    bulk_ban = getattr(guild, "bulk_ban", None)
    if bulk_ban is not None:
        # One API call per 200 users instead of one per user
        for i in range(0, len(candidates), 200):
            chunk = candidates[i : i + 200]
            try:
                await bulk_ban(*chunk, delete_message_seconds=del_secs, reason=ban_reason)
                banned.extend(str(m) for m in chunk)
            except discord.HTTPException:
                failed += len(chunk)
    else:
        for m in candidates:
            try:
                await guild.ban(m, reason=ban_reason, delete_message_seconds=del_secs)
                banned.append(str(m))
                await asyncio.sleep(0.1)
            except discord.HTTPException:
                failed += 1

    return result_json(
        True,
        action="mass_ban_recent_joins",
        dry_run=False,
        banned_count=len(banned),
        failed_count=failed,
        banned=banned[:25],
        reason=reason,
    )


async def scan_suspicious_accounts(
    guild: discord.Guild,
    hours_joined: int | str = 24,
    max_account_age_days: int | str = 3,
    **_: Any,
) -> str:
    """Audit recent joins for burner/bot accounts (created < X days before joining, default avatars)."""
    try:
        h_joined = max(1, int(hours_joined))
    except (TypeError, ValueError):
        h_joined = 24

    try:
        max_age_days = max(1, int(max_account_age_days))
    except (TypeError, ValueError):
        max_age_days = 3

    now = discord.utils.utcnow()
    join_cutoff = now - datetime.timedelta(hours=h_joined)

    suspicious: list[dict[str, Any]] = []
    for m in guild.members:
        if m.bot:
            continue
        m_joined = _as_utc(m.joined_at)
        if m_joined and m_joined >= join_cutoff:
            flags = []
            m_created = _as_utc(m.created_at)
            age_days = (now - m_created).total_seconds() / 86400.0 if m_created else 999.0
            if age_days <= max_age_days:
                flags.append(f"new_account_{age_days:.1f}d_old")
            if m.avatar is None:
                flags.append("default_avatar")
            if len(m.roles) <= 1:
                flags.append("no_roles")

            if flags:
                suspicious.append(
                    {
                        "id": str(m.id),
                        "name": str(m),
                        "account_age_days": round(age_days, 1),
                        "joined_hours_ago": round((now - m_joined).total_seconds() / 3600.0, 1),
                        "flags": flags,
                    }
                )

    return result_json(
        True,
        action="scan_suspicious_accounts",
        scanned_period_hours=h_joined,
        suspicious_found=len(suspicious),
        accounts=suspicious[:30],
    )


async def anti_invite_scanner(
    guild: discord.Guild,
    limit_per_channel: int | str = 50,
    scan_channels_count: int | str = 10,
    **_: Any,
) -> str:
    """Scan recent messages across text channels for unauthorized Discord server invite links."""
    try:
        lim = min(max(10, int(limit_per_channel)), 100)
    except (TypeError, ValueError):
        lim = 50

    try:
        chan_count = min(max(1, int(scan_channels_count)), 25)
    except (TypeError, ValueError):
        chan_count = 10

    me = bot_member(guild)
    if me is None:
        return refuse("internal: missing bot member")

    invite_pattern = re.compile(
        r"(?:https?://)?(?:www\.)?(?:discord\.(?:gg|io|me|li)|discord(?:app)?\.com/invite)/[a-zA-Z0-9_-]+",
        re.IGNORECASE,
    )

    channels_to_scan = [
        ch
        for ch in guild.text_channels
        if ch.permissions_for(me).read_messages and ch.permissions_for(me).read_message_history
    ][:chan_count]

    hits: list[dict[str, Any]] = []
    scanned_channels = 0

    for ch in channels_to_scan:
        scanned_channels += 1
        try:
            async for msg in ch.history(limit=lim):
                if msg.author.bot:
                    continue
                found_links = invite_pattern.findall(msg.content or "")
                if found_links:
                    hits.append(
                        {
                            "channel": ch.name,
                            "channel_id": str(ch.id),
                            "author": str(msg.author),
                            "author_id": str(msg.author.id),
                            "message_id": str(msg.id),
                            "jump_url": msg.jump_url,
                            "invites": found_links[:5],
                        }
                    )
                    if len(hits) >= 40:
                        break
        except (discord.Forbidden, discord.HTTPException):
            pass
        if len(hits) >= 40:
            break

    return result_json(
        True,
        action="anti_invite_scanner",
        channels_scanned=scanned_channels,
        invite_messages_found=len(hits),
        hits=hits,
    )

