"""Automatic anti-raid (configured with set_antiraid): join-rate detection + new-account handling."""

from __future__ import annotations

import collections
import logging
import time
from datetime import datetime, timezone

import discord

from zeroai.bot import features
from zeroai.core.access import is_admin_or_owner
from zeroai.storage.db import db

log = logging.getLogger("zeroai.antiraid")

_joins: dict[int, collections.deque[tuple[float, int]]] = {}
_last_trigger: dict[int, float] = {}
_COOLDOWN = 600.0  # one automatic response per raid wave


def _actor(guild: discord.Guild, cfg: dict) -> discord.Member | None:
    """Act as the admin who configured anti-raid (audit trail + undo), else the owner."""
    m = guild.get_member(int(cfg.get("set_by") or 0))
    if m is not None and is_admin_or_owner(m):
        return m
    return guild.owner


async def _alert(guild: discord.Guild, text: str) -> None:
    for key in ("modlog_channel_id",):
        raw = await db.a_get_setting(guild.id, key)
        ch = guild.get_channel(int(raw)) if raw and str(raw).isdigit() else None
        if ch is not None and hasattr(ch, "send"):
            try:
                await ch.send(text[:2000], allowed_mentions=discord.AllowedMentions.none())
                return
            except discord.HTTPException:
                pass
    log_cfg = (await features.get(guild.id)).log_config
    raw = str(log_cfg.get("channel_id") or "") if log_cfg else ""
    ch = guild.get_channel(int(raw)) if raw.isdigit() else None
    if ch is not None and hasattr(ch, "send"):
        try:
            await ch.send(text[:2000], allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            pass


async def on_member_join(member: discord.Member) -> None:
    guild = member.guild
    cfg = (await features.get(guild.id)).antiraid
    if not cfg or member.bot:
        return
    from zeroai.tools.registry.dispatch import run_tool

    actor = _actor(guild, cfg)

    # 1) brand-new accounts
    min_age = int(cfg.get("min_account_age_days") or 0)
    new_action = str(cfg.get("new_account_action") or "none")
    age_days = (datetime.now(timezone.utc) - member.created_at).total_seconds() / 86400
    if min_age and age_days < min_age and new_action != "none" and actor is not None:
        reason = f"anti-raid: account only {age_days:.1f}d old"
        result = ""
        if new_action == "timeout":
            result = await run_tool("timeout_member", {"member": str(member.id), "duration": "1d", "reason": reason}, guild=guild, requester=actor, current_channel=None)
        elif new_action == "kick":
            result = await run_tool("kick_member", {"member": str(member.id), "reason": reason}, guild=guild, requester=actor, current_channel=None)
        elif new_action == "quarantine":
            result = await run_tool("quarantine_member", {"member": str(member.id), "reason": reason}, guild=guild, requester=actor, current_channel=None)
        ok = '"ok":false' not in result
        await _alert(
            guild,
            f"🛡️ anti-raid: {member} ({member.id}) account is {age_days:.1f}d old → {new_action}"
            + ("" if ok or new_action == "alert" else " (failed — check my role position/permissions)"),
        )

    # 2) join-rate detection
    now = time.monotonic()
    window = float(cfg.get("seconds") or 30)
    threshold = int(cfg.get("joins") or 10)
    q = _joins.setdefault(guild.id, collections.deque(maxlen=500))
    q.append((now, member.id))
    while q and now - q[0][0] > window:
        q.popleft()
    if len(q) < threshold or now - _last_trigger.get(guild.id, -_COOLDOWN) < _COOLDOWN:
        return
    _last_trigger[guild.id] = now
    recent = [uid for _t, uid in q]
    action = str(cfg.get("action") or "alert")
    outcome = "alert only"
    if actor is not None and action != "alert":
        tool, args = {
            "raid_mode": ("enable_raid_mode", {}),
            "lockdown": ("lockdown_server", {"reason": "automatic anti-raid", "dry_run": False}),
            "pause_invites": ("pause_invites", {"duration": "2h"}),
        }[action]
        result = await run_tool(tool, args, guild=guild, requester=actor, current_channel=None)
        outcome = f"{tool}: " + ("done" if '"ok":false' not in result else "failed")
    mentions = " ".join(f"<@{uid}>" for uid in recent[:30])
    await _alert(
        guild,
        f"🚨 **raid detected** — {len(recent)} joins in {int(window)}s → {outcome}.\n"
        f"Recent joiners: {mentions}\n"
        "Ask me to `mass_ban_recent_joins` / `mass_kick_recent_joins` (dry run first) or undo with `undo_last_action`.",
    )
