"""Automatic anti-raid: watch the join rate and new-account joins, act without waiting for an admin.

Runtime lives in zeroai.bot.antiraid (called on every member join).
"""

from __future__ import annotations

from typing import Any

import discord

from zeroai.bot import features
from zeroai.storage.db import db
from zeroai.tools.common import parse_bool, result_json
from zeroai.tools.perms import refuse

_RAID_ACTIONS = {"alert", "raid_mode", "lockdown", "pause_invites"}
_NEW_ACCOUNT_ACTIONS = {"none", "alert", "timeout", "kick", "quarantine"}


async def set_antiraid(
    guild: discord.Guild,
    enabled: bool | str | None = True,
    joins: int | str | None = 10,
    seconds: int | str | None = 30,
    action: str | None = "alert",
    min_account_age_days: int | str | None = 0,
    new_account_action: str | None = "none",
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Configure auto anti-raid.

    - joins/seconds: trigger when `joins` members join within `seconds`
    - action on trigger: alert | raid_mode (lock public channels) | lockdown | pause_invites
    - min_account_age_days + new_account_action: handle brand-new accounts on join
      (none | alert | timeout | kick | quarantine)
    Alerts go to the modlog channel (set_modlog_channel) or the log channel.
    """
    if requester is None:
        return refuse("internal: missing requester")
    on = parse_bool(enabled, True)
    if on is False:
        await db.a_set_json_setting(guild.id, features.ANTIRAID_KEY, None)
        features.invalidate(guild.id)
        return result_json(True, action="set_antiraid", enabled=False)
    try:
        n_joins = max(3, min(int(joins or 10), 200))
        window = max(5, min(int(seconds or 30), 3600))
        min_age = max(0, min(int(min_account_age_days or 0), 365))
    except (TypeError, ValueError):
        return refuse("joins, seconds and min_account_age_days must be integers")
    act = (action or "alert").strip().lower().replace(" ", "_")
    if act not in _RAID_ACTIONS:
        return refuse(f"action must be one of: {', '.join(sorted(_RAID_ACTIONS))}")
    new_act = (new_account_action or "none").strip().lower()
    if new_act not in _NEW_ACCOUNT_ACTIONS:
        return refuse(f"new_account_action must be one of: {', '.join(sorted(_NEW_ACCOUNT_ACTIONS))}")
    if new_act != "none" and min_age == 0:
        return refuse("set min_account_age_days (e.g. 3) for new_account_action to do anything")

    cfg = {
        "joins": n_joins,
        "seconds": window,
        "action": act,
        "min_account_age_days": min_age,
        "new_account_action": new_act,
        "set_by": requester.id,
    }
    await db.a_set_json_setting(guild.id, features.ANTIRAID_KEY, cfg, updated_by=requester.id)
    features.invalidate(guild.id)
    modlog = await db.a_get_setting(guild.id, "modlog_channel_id")
    return result_json(
        True,
        action="set_antiraid",
        enabled=True,
        trigger=f"{n_joins} joins in {window}s → {act}",
        new_accounts=f"younger than {min_age}d → {new_act}" if min_age else None,
        hint=None if modlog else "set_modlog_channel so anti-raid alerts have somewhere to go",
    )


async def get_antiraid(guild: discord.Guild, **_: Any) -> str:
    cfg = await db.a_get_json_setting(guild.id, features.ANTIRAID_KEY, {}) or {}
    return result_json(True, action="get_antiraid", enabled=bool(cfg), **{k: v for k, v in cfg.items() if k != "set_by"})
