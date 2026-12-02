"""Tool catalog: categories, the compact prompt index, TOOLS.txt, and load_tools/list_tools.

The system prompt only carries tool NAMES grouped by category (~1.5k tokens instead of
~6k with descriptions). Full schemas — with descriptions — are attached on demand by
keyword selection or load_tools, so the model sees details exactly when it needs them.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import discord

from zeroai import __version__
from zeroai.core.config import PROJECT_ROOT
from zeroai.tools.common import result_json

_GROUPS: dict[str, tuple[str, ...]] = {
    "info": (
        "list_channels",
        "list_roles",
        "get_server_info",
        "get_channel_info",
        "list_channel_permissions",
        "get_member_info",
        "list_members",
        "list_role_members",
        "list_boosters",
        "list_tools",
        "bot_stats",
        "get_effective_permissions",
        "list_who_can_see",
        "list_empty_roles",
        "list_quiet_channels",
        "list_timed_out_members",
        "list_dangerous_roles",
        "compare_member_roles",
        "get_member_avatar",
        "get_role_info",
        "export_members",
        "export_channel_transcript",
        "member_profile",
        "ai_scan_messages",
        "ai_review_member",
    ),
    "channels": (
        "create_channel",
        "create_text_channel",
        "create_voice_channel",
        "create_announcement_channel",
        "create_forum_channel",
        "create_category",
        "edit_channel",
        "delete_channel",
        "clone_channel",
        "set_slowmode",
        "set_nsfw",
        "hide_channel",
        "unhide_channel",
        "lock_channel",
        "unlock_channel",
        "restrict_perms_below_role",
        "set_channel_permissions",
        "clear_channel_permission_overwrites",
        "sync_channel_permissions",
        "follow_announcement",
        "bulk_create_channels",
        "set_category_slowmode",
        "clone_channel_permissions",
        "archive_channel",
        "set_channel_topic",
        "sync_all_channels_in_category",
        "slowmode_raid_mode",
        "nuke_channel",
        "sort_channels",
        "set_channel_automation",
        "list_channel_automation",
    ),
    "roles": (
        "create_role",
        "delete_role",
        "edit_role",
        "rank",
        "unrank",
        "move_role",
        "set_role_permissions",
        "copy_role",
        "mass_rank",
        "clean_empty_roles",
        "compare_roles",
        "clone_role_permissions",
        "bulk_role_add",
        "bulk_role_remove",
    ),
    "moderation": (
        "timeout_member",
        "remove_timeout",
        "kick_member",
        "ban_member",
        "unban_member",
        "softban_member",
        "change_nickname",
        "purge_messages",
        "purge_user_messages",
        "delete_message",
        "warn_member",
        "list_warnings",
        "remove_warning",
        "clear_warnings",
        "mass_timeout",
        "note_member",
        "list_member_notes",
        "clear_member_notes",
        "open_mod_case",
        "list_mod_cases",
        "get_mod_case",
        "close_mod_case",
        "tempban_member",
        "temprole_member",
        "set_warning_policy",
        "get_warning_policy",
    ),
    "chat": (
        "send_message",
        "send_embed",
        "pin_message",
        "unpin_message",
        "list_pins",
        "add_reaction",
        "remove_reaction",
        "get_message",
        "search_messages",
        "crosspost_message",
        "edit_bot_message",
        "clear_reactions",
        "send_link_buttons",
    ),
    "threads_forums": (
        "create_thread",
        "create_private_thread",
        "create_forum_post",
        "list_threads",
        "archive_thread",
        "lock_thread",
        "edit_thread",
        "add_thread_member",
        "remove_thread_member",
        "list_forum_tags",
        "add_forum_tag",
        "delete_forum_tag",
        "set_forum_post_tags",
    ),
    "voice_stage": (
        "list_voice_members",
        "move_member",
        "disconnect_member",
        "server_mute_member",
        "server_deafen_member",
        "set_voice_status",
        "move_all_voice",
        "disconnect_all_voice",
        "start_stage",
        "end_stage",
        "setup_join_to_create",
        "disable_join_to_create",
    ),
    "server": (
        "edit_server",
        "list_bans",
        "get_audit_log",
        "prune_members",
        "list_scheduled_events",
        "create_scheduled_event",
        "delete_scheduled_event",
        "list_automod_rules",
        "create_keyword_automod",
        "delete_automod_rule",
        "create_automod_preset",
        "create_regex_automod",
        "toggle_automod_rule",
        "export_server_data",
        "create_stats_channel",
        "list_stats_channels",
        "remove_stats_channel",
    ),
    "memory": (
        "remember",
        "forget",
        "list_memories",
        "set_setting",
        "get_setting",
        "list_settings",
        "delete_setting",
        "set_alias",
        "list_aliases",
        "remove_alias",
        "list_actions",
        "create_reminder",
        "list_reminders",
        "cancel_reminder",
        "create_macro",
        "run_macro",
        "list_macros",
        "delete_macro",
        "schedule_tool",
        "list_scheduled_tools",
        "cancel_scheduled_tool",
        "save_snippet",
        "post_snippet",
        "list_snippets",
        "delete_snippet",
        "search_memories",
        "export_server_config",
        "import_server_config",
        "schedule_message",
    ),
    "community": (
        "create_poll",
        "close_poll",
        "setup_ticket_category",
        "open_staff_ticket",
        "close_staff_ticket",
        "list_staff_tickets",
        "start_giveaway",
        "draw_giveaway",
        "reroll_giveaway",
        "pin_sticky",
        "clear_sticky",
        "list_stickies",
        "set_goodbye_channel",
        "set_goodbye_text",
        "set_autorole",
        "get_autorole",
        "list_lifecycle_config",
        "add_reaction_role",
        "remove_reaction_role",
        "list_reaction_roles",
        "setup_starboard",
        "disable_starboard",
        "get_starboard_config",
        "watch_member",
        "unwatch_member",
        "list_watched_members",
        "set_modlog_channel",
        "get_community_config",
        "enable_raid_mode",
        "disable_raid_mode",
        "pause_invites",
        "freeze_dms",
        "lock_category",
        "unlock_category",
        "create_role_menu",
        "create_button_role_menu",
        "list_role_menus",
        "delete_role_menu",
        "add_auto_response",
        "list_auto_responses",
        "remove_auto_response",
        "toggle_auto_response",
        "setup_verification",
        "disable_verification",
        "setup_leveling",
        "get_leveling_config",
        "set_level_role",
        "remove_level_role",
        "get_rank",
        "xp_leaderboard",
        "set_member_xp",
        "reset_xp",
        "create_ticket_panel",
        "disable_ticket_panel",
        "setup_modmail",
        "disable_modmail",
        "list_modmail",
        "close_modmail",
        "get_poll_results",
        "list_giveaways",
    ),
    "members": (
        "search_members",
        "list_bots",
        "list_new_members",
        "list_members_without_role",
        "send_dm",
        "add_roles",
        "strip_roles",
        "list_inactive_members",
        "pick_random_member",
        "dehoist_members",
    ),
    "guildplus": (
        "get_vanity_url",
        "set_vanity_url",
        "set_premium_progress_bar",
        "set_default_notifications",
        "set_preferred_locale",
        "bulk_delete_invites",
        "get_ban",
        "edit_scheduled_event",
        "list_event_users",
        "get_server_widget",
        "set_server_widget",
        "list_soundboard_sounds",
        "delete_soundboard_sound",
        "set_rules_channel",
        "set_updates_channel",
        "list_integrations",
    ),
    "slash": (
        "create_slash_command",
        "list_slash_commands",
        "edit_slash_command",
        "delete_slash_command",
    ),
    "invites": ("create_invite", "list_invites", "delete_invite"),
    "webhooks": (
        "list_webhooks",
        "create_webhook",
        "delete_webhook",
        "send_webhook_message",
        "edit_webhook",
        "enable_invite_tracking",
        "get_invite_stats",
        "invite_leaderboard",
    ),
    "emoji": (
        "list_emojis",
        "delete_emoji",
        "rename_emoji",
        "list_stickers",
        "delete_sticker",
        "rename_sticker",
    ),
    "ai": (
        "get_ai_config",
        "set_model",
        "set_personality",
        "usage_report",
        "set_usage_budget",
    ),
    "safety": ("undo_last_action", "list_undoable_actions"),
    "creative": (
        "create_html_game",
        "create_html_page",
        "edit_html_game",
        "list_html_games",
        "list_game_templates",
        "post_html_game",
        "revert_html_game",
        "delete_html_game",
        "generate_image",
        "generate_video",
        "list_video_models",
    ),
    "templates": (
        "save_server_template",
        "list_server_templates",
        "restore_server_template",
        "delete_server_template",
        "setup_server_blueprint",
        "list_blueprints",
        "diff_server_template",
    ),
    "analytics": (
        "server_stats",
        "member_growth",
        "channel_activity",
        "summarize_channel",
        "audit_log_summary",
        "modlog_digest",
        "diff_roles",
        "diff_channel_permissions",
        "server_health_audit",
        "find_inactive_channels",
    ),
    "scheduling": (
        "create_recurring_announcement",
        "list_recurring_announcements",
        "cancel_recurring_announcement",
        "set_birthday",
        "remove_birthday",
        "list_birthdays",
        "set_birthday_channel",
    ),
    "security": (
        "quarantine_member",
        "unquarantine_member",
        "list_quarantined_members",
        "lockdown_server",
        "unlockdown_server",
        "audit_permissions",
        "mass_kick_recent_joins",
        "mass_ban_recent_joins",
        "scan_suspicious_accounts",
        "anti_invite_scanner",
        "set_antiraid",
        "get_antiraid",
        "set_log_channel",
        "disable_logging",
        "get_log_config",
    ),
    "engagement": (
        "create_suggestion",
        "create_faq",
        "get_faq",
        "list_faqs",
        "delete_faq",
        "send_advanced_embed",
        "create_countdown",
        "create_announcement_draft",
        "quick_poll",
    ),
    "power": (
        "delegate_tasks",
        "create_color_roles",
        "bulk_rename_channels",
        "role_stats",
        "post_server_stats_card",
        "delete_empty_categories",
        "move_messages",
        "clone_category",
        "find_duplicate_roles",
        "archive_inactive_threads",
        "bulk_nickname",
    ),
}

_LOADER_SKIP = frozenset({"list_tools", "load_tools"})


def tools_txt_path() -> Path:
    """Project-root TOOLS.txt (next to bot.py)."""
    return PROJECT_ROOT / "TOOLS.txt"


def _schema_descriptions() -> dict[str, str]:
    from zeroai.tools.registry.schemas import TOOL_SCHEMAS

    out: dict[str, str] = {}
    for schema in TOOL_SCHEMAS:
        fn = schema.get("function") or {}
        name = str(fn.get("name") or "").strip()
        if not name:
            continue
        out[name] = str(fn.get("description") or "").strip()
    return out


def render_prompt_index() -> str:
    """Compact name-only index for the system prompt (descriptions come with the schemas)."""
    from zeroai.tools.registry.dispatch import HANDLERS

    lines = ["Tool index (call load_tools names=… or category=… to attach any you need):"]
    seen: set[str] = set()
    for cat, names in _GROUPS.items():
        usable = [n for n in names if n in HANDLERS and n not in _LOADER_SKIP]
        seen.update(usable)
        lines.append(f"{cat}: {', '.join(usable)}")
    extras = [n for n in HANDLERS if n not in seen and n not in _LOADER_SKIP]
    if extras:
        lines.append(f"other: {', '.join(extras)}")
    return "\n".join(lines)


def render_tools_catalog() -> str:
    """Human-readable catalog of every tool with descriptions (TOOLS.txt)."""
    descs = _schema_descriptions()
    lines: list[str] = [
        "ZeroX tool catalog.",
        'To use a tool: call load_tools with names="tool_a,tool_b" (and/or category=).',
        "Those schemas attach on the next round — then call them.",
        "Do not invent tool names. Prefer the exact names below.",
        "",
    ]
    seen: set[str] = set()
    for cat, names in _GROUPS.items():
        lines.append(f"## {cat}")
        for name in names:
            if name in _LOADER_SKIP:
                continue
            desc = descs.get(name, "")
            lines.append(f"{name} — {desc}" if desc else name)
            seen.add(name)
        lines.append("")
    extras = [n for n in descs if n not in seen and n not in _LOADER_SKIP]
    if extras:
        lines.append("## other")
        for name in extras:
            desc = descs.get(name, "")
            lines.append(f"{name} — {desc}" if desc else name)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def write_tools_txt() -> Path:
    path = tools_txt_path()
    path.write_text(render_tools_catalog(), encoding="utf-8")
    return path


def _parse_name_list(raw: str | None) -> list[str]:
    text = (raw or "").strip()
    if not text:
        return []
    for sep in (";", "|"):
        text = text.replace(sep, ",")
    parts: list[str] = []
    for chunk in text.split(","):
        for bit in chunk.split():
            name = bit.strip().strip("`").strip()
            if name:
                parts.append(name)
    return parts


def resolve_category(needle: str) -> str | None:
    cat = (needle or "").strip().lower()
    if not cat:
        return None
    if cat in _GROUPS:
        return cat
    matches = [k for k in _GROUPS if cat in k or k in cat]
    if len(matches) == 1:
        return matches[0]
    return None


async def load_tools(
    guild: discord.Guild,
    names: str | None = None,
    name: str | None = None,
    tools: str | None = None,
    category: str | None = None,
    **_: Any,
) -> str:
    """Mark which tools should be attached next round (schemas are selected in OpenRouter)."""
    from zeroai.tools.registry.dispatch import HANDLERS

    requested = _parse_name_list(names) + _parse_name_list(name) + _parse_name_list(tools)
    cat = resolve_category(category or "")
    known = set(HANDLERS)
    loaded: list[str] = []
    unknown: list[str] = []
    seen: set[str] = set()

    if cat:
        for n in _GROUPS[cat]:
            if n in _LOADER_SKIP or n in seen:
                continue
            if n in known:
                loaded.append(n)
                seen.add(n)
            else:
                unknown.append(n)

    for n in requested:
        key = n.strip()
        if not key or key in _LOADER_SKIP or key in seen:
            continue
        if key in known:
            loaded.append(key)
            seen.add(key)
        else:
            alt = key.replace("-", "_").replace(" ", "_")
            if alt in known and alt not in seen:
                loaded.append(alt)
                seen.add(alt)
            else:
                unknown.append(key)

    if not loaded:
        return result_json(
            False,
            error="pass names= (comma-separated from TOOLS.txt) and/or category=",
            categories=list(_GROUPS),
            unknown=unknown,
        )
    return result_json(
        True,
        action="load_tools",
        version=__version__,
        guild=guild.name,
        loaded=loaded,
        unknown=unknown or None,
        hint="those tools are attached now — call them this next round",
    )


async def list_tools(
    guild: discord.Guild,
    category: str | None = None,
    names: str | None = None,
    **_: Any,
) -> str:
    from zeroai.tools.registry.dispatch import HANDLERS

    # names= is an alias for load_tools so either meta-tool can unlock schemas
    if (names or "").strip():
        return await load_tools(guild, names=names, category=category)

    needle = (category or "").strip().lower()
    groups = _GROUPS
    if needle and needle not in groups:
        resolved = resolve_category(needle)
        if resolved:
            needle = resolved
        else:
            return result_json(
                False,
                error="unknown category — use one of: " + ", ".join(groups),
                categories=list(groups),
            )

    known = set(HANDLERS)
    if not needle:
        return result_json(
            True,
            action="list_tools",
            hint="Call load_tools with names= or category= to attach those schemas, then call them.",
            categories={
                cat: [n for n in names_ if n in known and n not in _LOADER_SKIP]
                for cat, names_ in groups.items()
            },
        )

    selected = {needle: groups[needle]}
    out: dict[str, list[str]] = {}
    for cat, names_ in selected.items():
        out[cat] = [n for n in names_ if n in known and n not in _LOADER_SKIP]
    return result_json(
        True,
        action="list_tools",
        version=__version__,
        guild=guild.name,
        total_registered=len(HANDLERS),
        categories=out,
        hint="those tools are attached now — call them this next round",
    )
