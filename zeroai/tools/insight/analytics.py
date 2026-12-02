"""Analytics, channel summarization, and permission auditing tools."""

from __future__ import annotations

import collections
import datetime
import logging
import time
from typing import Any

import discord

from zeroai.core.runtime import get_bot
from zeroai.storage.db import db
from zeroai.tools.common import result_json
from zeroai.tools.perms import refuse
from zeroai.utils.resolve import resolve_channel, resolve_role
from zeroai.utils.text import truncate

log = logging.getLogger("zeroai.tools.insight.analytics")


async def server_stats(guild: discord.Guild, **_: Any) -> str:
    """Detailed server stats: member breakdowns, channel types, roles, boost info."""
    total_members = guild.member_count or len(guild.members)
    bots = sum(1 for m in guild.members if m.bot)
    humans = total_members - bots

    text_ch = len(guild.text_channels)
    voice_ch = len(guild.voice_channels)
    stage_ch = len(guild.stage_channels)
    categories = len(guild.categories)
    forums = len(getattr(guild, "forum_channels", []))

    created_str = guild.created_at.strftime("%Y-%m-%d %H:%M:%S UTC") if guild.created_at else "unknown"

    return result_json(
        True,
        action="server_stats",
        guild_name=guild.name,
        guild_id=str(guild.id),
        created_at=created_str,
        owner=str(guild.owner) if guild.owner else str(guild.owner_id),
        members={
            "total": total_members,
            "humans": humans,
            "bots": bots,
        },
        channels={
            "text": text_ch,
            "voice": voice_ch,
            "stage": stage_ch,
            "forum": forums,
            "categories": categories,
            "total": len(guild.channels),
        },
        roles_count=len(guild.roles),
        emojis_count=len(guild.emojis),
        stickers_count=len(guild.stickers),
        boost={
            "tier": guild.premium_tier,
            "subscribers": guild.premium_subscription_count or 0,
        },
    )


async def member_growth(guild: discord.Guild, **_: Any) -> str:
    """Analyze join trends (members joined in last 24h, 7d, 30d, and account ages)."""
    now = datetime.datetime.now(datetime.timezone.utc)
    day_1 = 0
    day_7 = 0
    day_30 = 0
    new_accounts_7d = 0  # joined with account created < 7d ago

    for m in guild.members:
        if m.joined_at:
            delta = now - m.joined_at
            if delta.days < 1:
                day_1 += 1
            if delta.days < 7:
                day_7 += 1
            if delta.days < 30:
                day_30 += 1
        if m.created_at:
            acc_delta = now - m.created_at
            if acc_delta.days < 7:
                new_accounts_7d += 1

    return result_json(
        True,
        action="member_growth",
        guild=guild.name,
        total_members=guild.member_count or len(guild.members),
        joined_last_24h=day_1,
        joined_last_7d=day_7,
        joined_last_30d=day_30,
        recent_accounts_under_7d_old=new_accounts_7d,
    )


async def channel_activity(
    guild: discord.Guild,
    channel: str | None = None,
    limit: int | str | None = 100,
    *,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **_: Any,
) -> str:
    """Analyze recent message velocity, top chatters, and attachments in a channel."""
    ch = resolve_channel(guild, channel, fallback=current_channel)
    if not isinstance(ch, (discord.TextChannel, discord.Thread)):
        return refuse("channel_activity requires a text channel or thread")

    try:
        scan_limit = max(10, min(int(limit or 100), 300))
    except (TypeError, ValueError):
        scan_limit = 100

    author_counts: collections.Counter[str] = collections.Counter()
    attachment_count = 0
    bot_messages = 0
    scanned = 0

    try:
        async for msg in ch.history(limit=scan_limit):
            scanned += 1
            name = getattr(msg.author, "display_name", None) or msg.author.name
            author_counts[name] += 1
            if msg.attachments:
                attachment_count += len(msg.attachments)
            if msg.author.bot:
                bot_messages += 1
    except (discord.Forbidden, discord.HTTPException) as exc:
        return refuse(f"could not scan channel history: {exc}")

    top_authors = [{"name": name, "messages": count} for name, count in author_counts.most_common(10)]

    return result_json(
        True,
        action="channel_activity",
        channel=ch.name,
        messages_scanned=scanned,
        unique_authors=len(author_counts),
        bot_messages=bot_messages,
        total_attachments=attachment_count,
        top_chatters=top_authors,
    )


async def summarize_channel(
    guild: discord.Guild,
    channel: str | None = None,
    limit: int | str | None = 50,
    *,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Use AI to summarize recent chat messages in a channel (up to 200 messages)."""
    if requester is None:
        return refuse("internal: missing requester")

    ch = resolve_channel(guild, channel, fallback=current_channel)
    if not isinstance(ch, (discord.TextChannel, discord.Thread)):
        return refuse("summarize_channel requires a text channel or thread")

    try:
        msg_count = max(10, min(int(limit or 50), 200))
    except (TypeError, ValueError):
        msg_count = 50

    messages: list[str] = []
    try:
        async for msg in ch.history(limit=msg_count):
            if not msg.content and not msg.attachments:
                continue
            name = getattr(msg.author, "display_name", None) or msg.author.name
            body = (msg.content or "").replace("\n", " ")
            if msg.attachments:
                body += f" [{len(msg.attachments)} attachment(s)]"
            messages.append(f"{name}: {truncate(body, 300)}")
    except (discord.Forbidden, discord.HTTPException) as exc:
        return refuse(f"could not fetch channel history: {exc}")

    if not messages:
        return refuse("no messages found to summarize")

    messages.reverse()  # chronological order
    chat_text = "\n".join(messages)

    bot = get_bot()
    client = getattr(bot, "_openrouter", None) if bot else None
    if not client:
        return refuse("AI client not available")

    system_instruction = (
        "You are an assistant summarizing Discord server chat for staff. "
        "Provide a concise, neutral bullet-point summary of what was discussed, "
        "any issues raised, actions taken, or notable events. Do not hallucinate."
    )
    user_prompt = f"Channel: #{ch.name} (last {len(messages)} messages):\n\n{chat_text}"

    model = await client.model_for_guild(guild.id)
    summary = await client.quick_complete(
        system=system_instruction,
        user=user_prompt,
        model=model,
        guild_id=guild.id,
        max_tokens=600,
        kind="summarize_channel",
    )

    if not summary:
        return refuse("failed to generate summary from AI")

    return result_json(
        True,
        action="summarize_channel",
        channel=ch.name,
        messages_analyzed=len(messages),
        summary=summary,
    )


async def audit_log_summary(
    guild: discord.Guild,
    limit: int | str | None = 25,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Summarize recent Discord server audit log entries (kicks, bans, role/channel edits)."""
    if requester is None:
        return refuse("internal: missing requester")

    try:
        entry_limit = max(5, min(int(limit or 25), 100))
    except (TypeError, ValueError):
        entry_limit = 25

    entries_out: list[dict[str, Any]] = []
    try:
        async for entry in guild.audit_logs(limit=entry_limit):
            user = getattr(entry.user, "display_name", None) or getattr(entry.user, "name", "unknown")
            action_name = str(entry.action).replace("AuditLogAction.", "")
            target = str(entry.target) if entry.target else "none"
            entries_out.append({
                "action": action_name,
                "actor": user,
                "target": target,
                "reason": entry.reason or None,
                "created_at": entry.created_at.strftime("%Y-%m-%d %H:%M:%S UTC") if entry.created_at else None,
            })
    except discord.Forbidden:
        return refuse("bot lacks View Audit Log permission")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    return result_json(
        True,
        action="audit_log_summary",
        count=len(entries_out),
        entries=entries_out,
    )


async def modlog_digest(
    guild: discord.Guild,
    days: int | str | None = 7,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Digest of recent moderation activity recorded by ZeroX (warnings, notes, cases)."""
    if requester is None:
        return refuse("internal: missing requester")

    try:
        d = max(1, min(int(days or 7), 90))
    except (TypeError, ValueError):
        d = 7

    since = time.time() - d * 86400
    warnings = [w for w in await db.a_list_warnings(guild.id, limit=100) if float(w["created_at"]) >= since]
    cases = [c for c in await db.a_list_cases(guild.id, limit=50) if float(c["created_at"]) >= since]
    actions = [
        a
        for a in await db.a_recent_actions(guild.id, limit=100)
        if float(a["created_at"]) >= since and a.get("ok")
    ]
    by_tool = collections.Counter(a["tool"] for a in actions)
    mod_tools = {
        "ban_member", "kick_member", "timeout_member", "softban_member", "tempban_member",
        "warn_member", "purge_messages", "purge_user_messages", "quarantine_member",
        "mass_ban_recent_joins", "mass_kick_recent_joins", "lockdown_server",
    }

    return result_json(
        True,
        action="modlog_digest",
        period_days=d,
        warnings_count=len(warnings),
        cases_count=len(cases),
        mod_actions={t: n for t, n in by_tool.most_common() if t in mod_tools},
        warnings=[
            {
                "id": w["id"],
                "member": w["member_name"],
                "member_id": str(w["member_id"]),
                "reason": w["reason"],
                "by": w["created_by_name"],
            }
            for w in warnings[:15]
        ],
        cases=[
            {"id": c["id"], "member": c["member_name"], "kind": c["kind"], "closed": bool(c["closed"])}
            for c in cases[:15]
        ],
    )


async def diff_roles(
    guild: discord.Guild,
    role_a: str | None = None,
    role_b: str | None = None,
    **_: Any,
) -> str:
    """Compare permissions and properties between two roles."""
    if not role_a or not role_b:
        return refuse("both role_a and role_b are required")

    ra = resolve_role(guild, role_a)
    rb = resolve_role(guild, role_b)
    if ra is None:
        return refuse(f"role_a {role_a!r} not found")
    if rb is None:
        return refuse(f"role_b {role_b!r} not found")

    perms_a = {p for p, v in ra.permissions if v}
    perms_b = {p for p, v in rb.permissions if v}

    only_in_a = sorted(perms_a - perms_b)
    only_in_b = sorted(perms_b - perms_a)
    shared = sorted(perms_a & perms_b)

    return result_json(
        True,
        action="diff_roles",
        role_a={"name": ra.name, "position": ra.position, "color": str(ra.color)},
        role_b={"name": rb.name, "position": rb.position, "color": str(rb.color)},
        permissions_only_in_a=only_in_a,
        permissions_only_in_b=only_in_b,
        shared_permissions_count=len(shared),
    )


async def diff_channel_permissions(
    guild: discord.Guild,
    channel_a: str | None = None,
    channel_b: str | None = None,
    **_: Any,
) -> str:
    """Compare permission overwrites between two channels (or a channel and its category)."""
    if not channel_a:
        return refuse("channel_a is required")

    ca = resolve_channel(guild, channel_a)
    if ca is None:
        return refuse(f"channel_a {channel_a!r} not found")

    if isinstance(ca, discord.Thread):
        return refuse("threads do not have permission overwrites")

    if channel_b:
        cb = resolve_channel(guild, channel_b)
        if cb is None:
            return refuse(f"channel_b {channel_b!r} not found")
        if isinstance(cb, discord.Thread):
            return refuse("threads do not have permission overwrites")
        target_name = cb.name
        ow_b = cb.overwrites
    else:
        # Compare with its category
        cat = getattr(ca, "category", None)
        if cat is None:
            return refuse(f"channel #{ca.name} is not in a category; provide channel_b to compare against")
        target_name = f"category #{cat.name}"
        ow_b = cat.overwrites

    ow_a = ca.overwrites

    targets_a = {target.name if hasattr(target, "name") else str(target.id): ow for target, ow in ow_a.items()}
    targets_b = {target.name if hasattr(target, "name") else str(target.id): ow for target, ow in ow_b.items()}

    all_targets = sorted(set(targets_a) | set(targets_b))
    diffs: list[dict[str, Any]] = []

    for t in all_targets:
        in_a = t in targets_a
        in_b = t in targets_b
        if in_a and not in_b:
            diffs.append({"target": t, "status": "only_in_a"})
        elif in_b and not in_a:
            diffs.append({"target": t, "status": "only_in_b"})
        else:
            # Check diff in perms
            allow_a = {p for p, v in targets_a[t] if v is True}
            deny_a = {p for p, v in targets_a[t] if v is False}
            allow_b = {p for p, v in targets_b[t] if v is True}
            deny_b = {p for p, v in targets_b[t] if v is False}
            if allow_a != allow_b or deny_a != deny_b:
                diffs.append({
                    "target": t,
                    "status": "different",
                    "channel_a": {"allow": sorted(allow_a), "deny": sorted(deny_a)},
                    "channel_b": {"allow": sorted(allow_b), "deny": sorted(deny_b)},
                })

    return result_json(
        True,
        action="diff_channel_permissions",
        channel_a=ca.name,
        compared_against=target_name,
        is_synced=len(diffs) == 0,
        differences=diffs,
    )


async def server_health_audit(guild: discord.Guild, **_: Any) -> str:
    """Comprehensive server security, moderation, and configuration health score (0-100)."""
    score = 100
    recommendations: list[str] = []
    checks: dict[str, Any] = {}

    # 1. 2FA Requirement
    mfa = guild.mfa_level
    if int(getattr(mfa, "value", mfa) or 0) >= 1:
        checks["2fa_moderation"] = "Enabled"
    else:
        checks["2fa_moderation"] = "Disabled"
        score -= 15
        recommendations.append("Enable 2FA requirement for moderators in Server Settings > Security.")

    # 2. Verification Level
    vl = guild.verification_level
    checks["verification_level"] = str(vl)
    if vl == discord.VerificationLevel.none:
        score -= 20
        recommendations.append("Verification level is None. Raise it to Low or Medium to prevent self-bot raids.")
    elif vl == discord.VerificationLevel.low:
        score -= 5
        recommendations.append("Consider raising verification level to Medium for stronger anti-raid protection.")

    # 3. Explicit Content Filter
    ecf = guild.explicit_content_filter
    checks["explicit_content_filter"] = str(ecf)
    if ecf == discord.ContentFilter.disabled:
        score -= 15
        recommendations.append("Enable Discord's explicit content filter for all members.")
    elif ecf == discord.ContentFilter.no_role:
        score -= 5
        recommendations.append("Explicit content filter only scans members without roles — consider 'all members'.")

    # 4. Administrator Roles Check
    admin_roles = [r for r in guild.roles if r.permissions.administrator and not r.managed]
    checks["admin_roles_count"] = len(admin_roles)
    if len(admin_roles) > 4:
        score -= 10
        recommendations.append(f"{len(admin_roles)} custom roles have Administrator. Restrict admin perms to senior staff.")

    # 5. @everyone mention permissions
    everyone = guild.default_role
    if everyone.permissions.mention_everyone:
        score -= 15
        recommendations.append("Disable 'Mention @everyone, @here, and All Roles' on the @everyone role.")

    # 6. Unused / 0-member roles
    empty_roles = [r.name for r in guild.roles if len(r.members) == 0 and not r.managed and not r.is_default()]
    checks["empty_roles_count"] = len(empty_roles)
    if len(empty_roles) > 10:
        score -= 5
        recommendations.append(f"Server has {len(empty_roles)} empty roles. Run clean_empty_roles to prune clutter.")

    score = max(0, min(100, score))
    grade = "A" if score >= 90 else ("B" if score >= 75 else ("C" if score >= 60 else "D"))

    return result_json(
        True,
        action="server_health_audit",
        health_score=score,
        grade=grade,
        checks=checks,
        recommendations=recommendations or ["Server configuration follows best practices!"],
    )


async def find_inactive_channels(
    guild: discord.Guild,
    days_inactive: int | str = 30,
    limit: int | str = 30,
    **_: Any,
) -> str:
    """Identify dead or inactive text channels with no messages in the last N days."""
    try:
        days = max(1, int(days_inactive))
    except (TypeError, ValueError):
        days = 30

    try:
        lim = min(max(1, int(limit)), 100)
    except (TypeError, ValueError):
        lim = 30

    now = datetime.datetime.now(datetime.timezone.utc)
    cutoff = now - datetime.timedelta(days=days)

    inactive_channels: list[dict[str, Any]] = []
    # last_message_id comes with the gateway channel payload, so this needs no API calls
    for ch in guild.text_channels:
        last_id = getattr(ch, "last_message_id", None)
        last_at = discord.utils.snowflake_time(int(last_id)) if last_id else None
        if last_at is not None and last_at >= cutoff:
            continue
        inactive_channels.append({
            "channel": ch.name,
            "channel_id": str(ch.id),
            "category": ch.category.name if ch.category else None,
            "last_active": last_at.strftime("%Y-%m-%d") if last_at else "never",
            "days_inactive": (now - last_at).days if last_at else None,
        })
        if len(inactive_channels) >= lim:
            break

    return result_json(
        True,
        action="find_inactive_channels",
        threshold_days=days,
        inactive_count=len(inactive_channels),
        channels=inactive_channels,
    )

