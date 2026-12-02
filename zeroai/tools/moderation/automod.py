"""Discord AutoMod helpers — keyword rules only (no downloads)."""

from __future__ import annotations

import re
from datetime import timedelta
from typing import Any

import discord

from zeroai.tools.common import parse_bool, result_json
from zeroai.tools.perms import bot_member, refuse
from zeroai.utils.resolve import parse_duration_seconds, resolve_channel


def _build_actions(
    guild: discord.Guild,
    action: str | None,
    alert_channel: str | None,
    custom_message: str | None = None,
) -> tuple[list[discord.AutoModAction], str | None]:
    """Parse "block", "alert", "block+alert", "timeout 10m", "block+alert+timeout:1h"…"""
    kind = (action or "block").strip().lower()
    acts: list[discord.AutoModAction] = []
    if "block" in kind or "filter" in kind or "delete" in kind:
        meta = discord.AutoModActionMetadata()
        if custom_message and str(custom_message).strip():
            meta = discord.AutoModActionMetadata(custom_message=str(custom_message).strip()[:150])
        acts.append(discord.AutoModAction(discord.AutoModActionType.block_message, meta))
    if "alert" in kind:
        ch = resolve_channel(guild, alert_channel)
        if not isinstance(ch, discord.TextChannel):
            return [], "alert action needs alert_channel (a text channel)"
        acts.append(
            discord.AutoModAction(
                discord.AutoModActionType.send_alert_message,
                discord.AutoModActionMetadata(channel_id=ch.id),
            )
        )
    if "timeout" in kind or "mute" in kind:
        m = re.search(r"(?:timeout|mute)[\s:=]*([0-9]+\s*[smhdw]?)", kind)
        secs = parse_duration_seconds(m.group(1)) if m else 600
        secs = max(60, min(secs or 600, 28 * 86400))  # Discord AutoMod timeout cap: 4 weeks
        acts.append(
            discord.AutoModAction(
                discord.AutoModActionType.timeout,
                discord.AutoModActionMetadata(timeout_duration=timedelta(seconds=secs)),
            )
        )
    if not acts:
        return [], "action must include block, alert, and/or timeout (e.g. 'block+alert' or 'timeout 10m')"
    return acts, None


def _rule_row(rule: discord.AutoModRule) -> dict[str, Any]:
    return {
        "id": str(rule.id),
        "name": rule.name,
        "enabled": rule.enabled,
        "trigger": str(rule.trigger_type).replace("AutoModTriggerType.", ""),
        "actions": [str(a.type).replace("AutoModActionType.", "") for a in (rule.actions or [])],
    }


async def list_automod_rules(guild: discord.Guild, **_: Any) -> str:
    me = bot_member(guild)
    if me is None or not (me.guild_permissions.manage_guild or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Server")
    try:
        rules = await guild.fetch_auto_moderation_rules()
    except discord.Forbidden:
        return refuse("bot forbidden from reading AutoMod")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")
    rows = [_rule_row(r) for r in rules]
    return result_json(True, action="list_automod_rules", count=len(rows), rules=rows)


async def create_keyword_automod(
    guild: discord.Guild,
    name: str | None = None,
    keywords: str | list[str] | None = None,
    action: str | None = "block",
    enabled: bool | str | None = True,
    alert_channel: str | None = None,
    custom_message: str | None = None,
    **_: Any,
) -> str:
    """
    Create an AutoMod keyword rule.
    action: block | alert | block+alert
    """
    me = bot_member(guild)
    if me is None or not (me.guild_permissions.manage_guild or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Server")
    label = (name or "").strip()[:100]
    if not label:
        return refuse("rule name is required")
    if isinstance(keywords, str):
        words = [p.strip() for p in keywords.replace(";", ",").split(",") if p.strip()]
    elif isinstance(keywords, list):
        words = [str(p).strip() for p in keywords if str(p).strip()]
    else:
        words = []
    if not words:
        return refuse("keywords required (comma-separated, e.g. 'scam,nitro free')")
    words = [w[:60] for w in words[:30]]

    acts, err = _build_actions(guild, action, alert_channel, custom_message)
    if err:
        return refuse(err)

    try:
        rule = await guild.create_auto_moderation_rule(
            name=label,
            event_type=discord.AutoModEventType.message_send,
            trigger_type=discord.AutoModTriggerType.keyword,
            trigger_metadata=discord.AutoModTriggerMetadata(keyword_filter=words),
            actions=acts,
            enabled=bool(parse_bool(enabled, True)),
            reason="ZeroX create_keyword_automod",
        )
    except discord.Forbidden:
        return refuse("bot forbidden from creating AutoMod rules")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")
    return result_json(True, action="create_keyword_automod", keywords=words, **_rule_row(rule))


async def delete_automod_rule(
    guild: discord.Guild,
    rule: str | None = None,
    **_: Any,
) -> str:
    if not rule or not str(rule).strip():
        return refuse("rule id or name required")
    me = bot_member(guild)
    if me is None or not (me.guild_permissions.manage_guild or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Server")
    try:
        rules = await guild.fetch_auto_moderation_rules()
    except discord.Forbidden:
        return refuse("bot forbidden from reading AutoMod")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")
    raw = str(rule).strip()
    target = None
    if raw.isdigit():
        target = discord.utils.get(rules, id=int(raw))
    if target is None:
        needle = raw.lower()
        matches = [r for r in rules if r.name.lower() == needle]
        target = matches[0] if len(matches) == 1 else None
    if target is None:
        return refuse("AutoMod rule not found")
    payload = _rule_row(target)
    try:
        await target.delete(reason="ZeroX delete_automod_rule")
    except discord.Forbidden:
        return refuse("bot forbidden from deleting that rule")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")
    return result_json(True, action="delete_automod_rule", **payload)


async def toggle_automod_rule(
    guild: discord.Guild,
    rule: str | None = None,
    enabled: bool | str | None = None,
    **_: Any,
) -> str:
    """Enable or disable an AutoMod rule without deleting it."""
    if not rule or not str(rule).strip():
        return refuse("rule id or name required")
    me = bot_member(guild)
    if me is None or not (me.guild_permissions.manage_guild or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Server")
    try:
        rules = await guild.fetch_auto_moderation_rules()
    except discord.Forbidden:
        return refuse("bot forbidden from reading AutoMod")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    raw = str(rule).strip()
    target = None
    if raw.isdigit():
        target = discord.utils.get(rules, id=int(raw))
    if target is None:
        needle = raw.lower()
        matches = [r for r in rules if r.name.lower() == needle]
        target = matches[0] if len(matches) == 1 else None
    if target is None:
        return refuse("AutoMod rule not found")

    new_state = not target.enabled if enabled is None else bool(parse_bool(enabled, True))
    try:
        updated = await target.edit(enabled=new_state, reason="ZeroX toggle_automod_rule")
    except discord.Forbidden:
        return refuse("bot forbidden from editing that rule")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    return result_json(True, action="toggle_automod_rule", **_rule_row(updated or target))


async def create_regex_automod(
    guild: discord.Guild,
    name: str | None = None,
    patterns: str | list[str] | None = None,
    action: str | None = "block",
    alert_channel: str | None = None,
    custom_message: str | None = None,
    **_: Any,
) -> str:
    """Create an AutoMod rule matching one or more regular expressions (max 10)."""
    me = bot_member(guild)
    if me is None or not (me.guild_permissions.manage_guild or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Server")

    label = (name or "").strip()[:100]
    if not label:
        return refuse("rule name is required")

    if isinstance(patterns, str):
        pat_list = [p.strip() for p in patterns.replace(";", "\n").splitlines() if p.strip()]
    elif isinstance(patterns, list):
        pat_list = [str(p).strip() for p in patterns if str(p).strip()]
    else:
        pat_list = []

    if not pat_list:
        return refuse("patterns required (one or more regex strings)")
    pat_list = pat_list[:10]
    too_long = [p for p in pat_list if len(p) > 260]
    if too_long:
        return refuse("each regex pattern must be at most 260 characters (Discord limit)")
    bad = []
    for p in pat_list:
        try:
            re.compile(p)
        except re.error as exc:
            bad.append(f"{p!r}: {exc}")
    if bad:
        return refuse("invalid regex: " + "; ".join(bad[:3]))

    acts, err = _build_actions(guild, action, alert_channel, custom_message)
    if err:
        return refuse(err)

    try:
        rule = await guild.create_auto_moderation_rule(
            name=label,
            event_type=discord.AutoModEventType.message_send,
            trigger_type=discord.AutoModTriggerType.keyword,
            trigger_metadata=discord.AutoModTriggerMetadata(regex_patterns=pat_list),
            actions=acts,
            enabled=True,
            reason="ZeroX create_regex_automod",
        )
    except discord.Forbidden:
        return refuse("bot forbidden from creating AutoMod rules")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    return result_json(True, action="create_regex_automod", patterns=pat_list, **_rule_row(rule))


async def create_automod_preset(
    guild: discord.Guild,
    preset: str | None = None,
    action: str | None = "block",
    alert_channel: str | None = None,
    custom_message: str | None = None,
    **_: Any,
) -> str:
    """
    Create a pre-configured AutoMod rule:
    - anti_scam: blocks common crypto/nitro/gift phishing domains & patterns
    - anti_invite: blocks discord.gg / invite links
    - mention_spam: blocks mass mentions (> 5 mentions)
    - profanity: Discord built-in profanity filter
    """
    me = bot_member(guild)
    if me is None or not (me.guild_permissions.manage_guild or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Server")

    p = (preset or "").strip().lower().replace("-", "_").replace(" ", "_")
    if not p:
        return refuse("preset required: anti_scam | anti_invite | mention_spam | profanity")

    acts, err = _build_actions(guild, action, alert_channel, custom_message)
    if err:
        return refuse(err)

    try:
        if p == "anti_scam":
            scam_keywords = [
                "*free nitro*",
                "*nitro airdrop*",
                "*steamcommunity.com/gift*",
                "*discord-nitro.*",
                "*discorcl.*",
                "*dlscord.*",
                "*gift-nitro.*",
                "*t.me/*airdrop*",
            ]
            rule = await guild.create_auto_moderation_rule(
                name="🛡️ Anti-Scam Filter",
                event_type=discord.AutoModEventType.message_send,
                trigger_type=discord.AutoModTriggerType.keyword,
                trigger_metadata=discord.AutoModTriggerMetadata(keyword_filter=scam_keywords),
                actions=acts,
                enabled=True,
                reason="ZeroX preset anti_scam",
            )
        elif p == "anti_invite":
            invite_keywords = [
                "*discord.gg/*",
                "*discord.com/invite/*",
                "*discordapp.com/invite/*",
            ]
            rule = await guild.create_auto_moderation_rule(
                name="🔗 Anti-Invite Filter",
                event_type=discord.AutoModEventType.message_send,
                trigger_type=discord.AutoModTriggerType.keyword,
                trigger_metadata=discord.AutoModTriggerMetadata(keyword_filter=invite_keywords),
                actions=acts,
                enabled=True,
                reason="ZeroX preset anti_invite",
            )
        elif p == "mention_spam":
            rule = await guild.create_auto_moderation_rule(
                name="📢 Anti-Mention Spam",
                event_type=discord.AutoModEventType.message_send,
                trigger_type=discord.AutoModTriggerType.mention_spam,
                trigger_metadata=discord.AutoModTriggerMetadata(mention_total_limit=5),
                actions=acts,
                enabled=True,
                reason="ZeroX preset mention_spam",
            )
        elif p in {"profanity", "slurs"}:
            preset_types = [discord.AutoModKeywordPresetType.profanity, discord.AutoModKeywordPresetType.slurs]
            rule = await guild.create_auto_moderation_rule(
                name="🚫 Profanity Filter",
                event_type=discord.AutoModEventType.message_send,
                trigger_type=discord.AutoModTriggerType.keyword_preset,
                trigger_metadata=discord.AutoModTriggerMetadata(presets=preset_types),
                actions=acts,
                enabled=True,
                reason="ZeroX preset profanity",
            )
        else:
            return refuse("unknown preset — use anti_scam, anti_invite, mention_spam, or profanity")
    except discord.Forbidden:
        return refuse("bot forbidden from creating AutoMod rules")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    return result_json(True, action="create_automod_preset", preset=p, **_rule_row(rule))

