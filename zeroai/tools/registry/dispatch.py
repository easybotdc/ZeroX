"""Tool registry + dispatcher: maps tool names to async handlers and runs them safely.

Every tool call — from the AI agent, slash commands, macros, scheduled jobs, or undo —
goes through `run_tool`, which re-checks that the requester is an owner/Administrator,
exposes the requester to permission gates (CURRENT_REQUESTER), applies the per-tool
timeout policy, and writes mutating calls to the audit log.
"""

from __future__ import annotations

import inspect as py_inspect
import json
import logging
from typing import Any, Awaitable, Callable

import discord

from zeroai.core.access import is_admin_or_owner
from zeroai.core.config import TOOL_TIMEOUT_SECONDS
from zeroai.tools.ai import config as ai_tools
from zeroai.tools.ai import delegate
from zeroai.tools.automation import jobs, macros, memory, reminders
from zeroai.tools.automation import slash_commands as slash_cmds
from zeroai.tools.channels import automation, channels, temp_voice, threads
from zeroai.tools.channels import extras as ops
from zeroai.tools.channels import forums as forum
from zeroai.tools.channels import voice as voice_admin
from zeroai.tools.common import result_json
from zeroai.tools.community import (
    autoresponders,
    engagement,
    giveaways,
    leveling,
    lifecycle,
    modmail,
    polls,
    reaction_roles,
    role_menus,
    scheduling,
    starboard,
    ticket_panels,
    tickets,
    verification,
)
from zeroai.tools.community import content as engagement_plus
from zeroai.tools.community import settings as community
from zeroai.tools.creative import games, images, videos
from zeroai.tools.guild import housekeeping, power
from zeroai.tools.guild import blueprints, invite_tracking, invites, server, stats_channels, templates
from zeroai.tools.guild import expressions as emoji_stickers
from zeroai.tools.guild import extras as guildplus
from zeroai.tools.insight import ai_review, analytics, exports, info
from zeroai.tools.insight import inspection as inspect
from zeroai.tools.messaging import messages as chat
from zeroai.tools.messaging import snippets, webhooks
from zeroai.tools.moderation import actions as moderation
from zeroai.tools.moderation import antiraid, automod, cases, security, server_logs
from zeroai.tools.moderation import temporary as tempmod
from zeroai.tools.moderation import undo as safety
from zeroai.tools.moderation import warnings as modplus
from zeroai.tools.perms import CURRENT_REQUESTER
from zeroai.tools.registry import catalog
from zeroai.tools.roles import members as membersplus
from zeroai.tools.roles import roles
from zeroai.utils.resolve import AmbiguousResolve

log = logging.getLogger("zeroai.tools")

ToolHandler = Callable[..., Awaitable[str]]

_RESERVED = frozenset({"guild", "requester", "current_channel", "source_message"})

HANDLERS: dict[str, ToolHandler] = {
    # info
    "list_channels": info.list_channels,
    "list_roles": info.list_roles,
    "get_server_info": info.get_server_info,
    "get_channel_info": info.get_channel_info,
    "list_channel_permissions": info.list_channel_permissions,
    "get_member_info": info.get_member_info,
    "list_members": info.list_members,
    "list_role_members": server.list_role_members,
    "list_boosters": server.list_boosters,
    "list_tools": catalog.list_tools,
    "load_tools": catalog.load_tools,
    "get_effective_permissions": inspect.get_effective_permissions,
    "list_who_can_see": inspect.list_who_can_see,
    "list_empty_roles": inspect.list_empty_roles,
    "list_quiet_channels": inspect.list_quiet_channels,
    "list_timed_out_members": inspect.list_timed_out_members,
    "list_dangerous_roles": inspect.list_dangerous_roles,
    "compare_member_roles": inspect.compare_member_roles,
    # channel perms
    "restrict_perms_below_role": channels.restrict_perms_below_role,
    "set_channel_permissions": channels.set_channel_permissions,
    "clear_channel_permission_overwrites": channels.clear_channel_permission_overwrites,
    "sync_channel_permissions": channels.sync_channel_permissions,
    "lock_channel": channels.lock_channel,
    "unlock_channel": channels.unlock_channel,
    "hide_channel": ops.hide_channel,
    "unhide_channel": ops.unhide_channel,
    "set_nsfw": ops.set_nsfw,
    # channel management
    "create_channel": channels.create_channel,
    "create_text_channel": channels.create_text_channel,
    "create_voice_channel": channels.create_voice_channel,
    "create_announcement_channel": channels.create_announcement_channel,
    "create_forum_channel": channels.create_forum_channel,
    "create_category": channels.create_category,
    "edit_channel": channels.edit_channel,
    "delete_channel": channels.delete_channel,
    "clone_channel": channels.clone_channel,
    "set_slowmode": channels.set_slowmode,
    # roles
    "create_role": roles.create_role,
    "delete_role": roles.delete_role,
    "edit_role": roles.edit_role,
    "rank": roles.rank,
    "unrank": roles.unrank,
    "move_role": roles.move_role,
    "set_role_permissions": roles.set_role_permissions,
    "copy_role": roles.copy_role,
    "mass_rank": roles.mass_rank,
    # moderation
    "timeout_member": moderation.timeout_member,
    "remove_timeout": moderation.remove_timeout,
    "kick_member": moderation.kick_member,
    "ban_member": moderation.ban_member,
    "unban_member": moderation.unban_member,
    "softban_member": server.softban_member,
    "change_nickname": moderation.change_nickname,
    "purge_messages": moderation.purge_messages,
    "send_message": moderation.send_message,
    "delete_message": moderation.delete_message,
    "warn_member": modplus.warn_member,
    "list_warnings": modplus.list_warnings,
    "remove_warning": modplus.remove_warning,
    "clear_warnings": modplus.clear_warnings,
    "purge_user_messages": modplus.purge_user_messages,
    "mass_timeout": modplus.mass_timeout,
    "note_member": modplus.note_member,
    "list_member_notes": modplus.list_member_notes,
    "clear_member_notes": modplus.clear_member_notes,
    "open_mod_case": cases.open_mod_case,
    "list_mod_cases": cases.list_mod_cases,
    "get_mod_case": cases.get_mod_case,
    "close_mod_case": cases.close_mod_case,
    "tempban_member": tempmod.tempban_member,
    "temprole_member": tempmod.temprole_member,
    # chat / messages
    "pin_message": chat.pin_message,
    "unpin_message": chat.unpin_message,
    "list_pins": chat.list_pins,
    "add_reaction": chat.add_reaction,
    "remove_reaction": chat.remove_reaction,
    "get_message": chat.get_message,
    "search_messages": chat.search_messages,
    "crosspost_message": chat.crosspost_message,
    "edit_bot_message": chat.edit_bot_message,
    "send_embed": ops.send_embed,
    # threads
    "create_thread": threads.create_thread,
    "create_forum_post": threads.create_forum_post,
    "list_threads": threads.list_threads,
    "archive_thread": threads.archive_thread,
    "lock_thread": threads.lock_thread,
    "edit_thread": threads.edit_thread,
    "create_private_thread": forum.create_private_thread,
    "add_thread_member": forum.add_thread_member,
    "remove_thread_member": forum.remove_thread_member,
    "list_forum_tags": forum.list_forum_tags,
    "add_forum_tag": forum.add_forum_tag,
    "delete_forum_tag": forum.delete_forum_tag,
    "set_forum_post_tags": forum.set_forum_post_tags,
    # emoji / stickers
    "list_emojis": emoji_stickers.list_emojis,
    "delete_emoji": emoji_stickers.delete_emoji,
    "list_stickers": emoji_stickers.list_stickers,
    "delete_sticker": emoji_stickers.delete_sticker,
    "rename_emoji": ops.rename_emoji,
    "rename_sticker": ops.rename_sticker,
    # voice admin (never joins VC)
    "list_voice_members": voice_admin.list_voice_members,
    "move_member": voice_admin.move_member,
    "disconnect_member": voice_admin.disconnect_member,
    "server_mute_member": voice_admin.server_mute_member,
    "server_deafen_member": voice_admin.server_deafen_member,
    "set_voice_status": ops.set_voice_status,
    "move_all_voice": ops.move_all_voice,
    "disconnect_all_voice": ops.disconnect_all_voice,
    "start_stage": ops.start_stage,
    "end_stage": ops.end_stage,
    # webhooks
    "list_webhooks": webhooks.list_webhooks,
    "create_webhook": webhooks.create_webhook,
    "delete_webhook": webhooks.delete_webhook,
    "send_webhook_message": webhooks.send_webhook_message,
    "edit_webhook": ops.edit_webhook,
    # server / guild
    "edit_server": server.edit_server,
    "list_bans": server.list_bans,
    "get_audit_log": server.get_audit_log,
    "prune_members": server.prune_members,
    "list_scheduled_events": server.list_scheduled_events,
    "create_scheduled_event": server.create_scheduled_event,
    "delete_scheduled_event": server.delete_scheduled_event,
    "list_automod_rules": automod.list_automod_rules,
    "create_keyword_automod": automod.create_keyword_automod,
    "delete_automod_rule": automod.delete_automod_rule,
    "follow_announcement": ops.follow_announcement,
    # invites
    "create_invite": invites.create_invite,
    "list_invites": invites.list_invites,
    "delete_invite": invites.delete_invite,
    # memory / store
    "remember": memory.remember,
    "forget": memory.forget,
    "list_memories": memory.list_memories,
    "set_setting": memory.set_setting,
    "get_setting": memory.get_setting,
    "list_settings": memory.list_settings,
    "delete_setting": memory.delete_setting,
    "set_alias": memory.set_alias,
    "list_aliases": memory.list_aliases,
    "remove_alias": memory.remove_alias,
    "list_actions": memory.list_actions,
    "bot_stats": memory.bot_stats,
    "create_reminder": reminders.create_reminder,
    "list_reminders": reminders.list_reminders,
    "cancel_reminder": reminders.cancel_reminder,
    "create_macro": macros.create_macro,
    "run_macro": macros.run_macro,
    "list_macros": macros.list_macros,
    "delete_macro": macros.delete_macro,
    # custom guild slash commands
    "create_slash_command": slash_cmds.create_slash_command,
    "list_slash_commands": slash_cmds.list_slash_commands,
    "delete_slash_command": slash_cmds.delete_slash_command,
    "edit_slash_command": slash_cmds.edit_slash_command,
    "create_poll": polls.create_poll,
    "close_poll": polls.close_poll,
    "save_snippet": snippets.save_snippet,
    "post_snippet": snippets.post_snippet,
    "list_snippets": snippets.list_snippets,
    "delete_snippet": snippets.delete_snippet,
    "setup_ticket_category": tickets.setup_ticket_category,
    "open_staff_ticket": tickets.open_staff_ticket,
    "close_staff_ticket": tickets.close_staff_ticket,
    "list_staff_tickets": tickets.list_staff_tickets,
    "start_giveaway": giveaways.start_giveaway,
    "draw_giveaway": giveaways.draw_giveaway,
    "reroll_giveaway": giveaways.reroll_giveaway,
    "search_members": membersplus.search_members,
    "list_bots": membersplus.list_bots,
    "list_new_members": membersplus.list_new_members,
    "list_members_without_role": membersplus.list_members_without_role,
    "send_dm": membersplus.send_dm,
    "add_roles": membersplus.add_roles,
    "strip_roles": membersplus.strip_roles,
    "get_vanity_url": guildplus.get_vanity_url,
    "set_vanity_url": guildplus.set_vanity_url,
    "set_premium_progress_bar": guildplus.set_premium_progress_bar,
    "set_default_notifications": guildplus.set_default_notifications,
    "set_preferred_locale": guildplus.set_preferred_locale,
    "bulk_delete_invites": guildplus.bulk_delete_invites,
    "get_ban": guildplus.get_ban,
    "edit_scheduled_event": guildplus.edit_scheduled_event,
    "list_event_users": guildplus.list_event_users,
    "set_autorole": lifecycle.set_autorole,
    "get_autorole": lifecycle.get_autorole,
    "set_goodbye_channel": lifecycle.set_goodbye_channel,
    "set_goodbye_text": lifecycle.set_goodbye_text,
    "list_lifecycle_config": lifecycle.list_lifecycle_config,
    "add_reaction_role": reaction_roles.add_reaction_role,
    "remove_reaction_role": reaction_roles.remove_reaction_role,
    "list_reaction_roles": reaction_roles.list_reaction_roles,
    "setup_starboard": starboard.setup_starboard,
    "disable_starboard": starboard.disable_starboard,
    "get_starboard_config": starboard.get_starboard_config,
    "schedule_tool": jobs.schedule_tool,
    "list_scheduled_tools": jobs.list_scheduled_tools,
    "cancel_scheduled_tool": jobs.cancel_scheduled_tool,
    "pause_invites": community.pause_invites,
    "freeze_dms": community.freeze_dms,
    "get_server_widget": community.get_server_widget,
    "set_server_widget": community.set_server_widget,
    "list_soundboard_sounds": community.list_soundboard_sounds,
    "delete_soundboard_sound": community.delete_soundboard_sound,
    "lock_category": community.lock_category,
    "unlock_category": community.unlock_category,
    "set_rules_channel": community.set_rules_channel,
    "set_updates_channel": community.set_updates_channel,
    "list_integrations": community.list_integrations,
    "pin_sticky": engagement.pin_sticky,
    "clear_sticky": engagement.clear_sticky,
    "list_stickies": engagement.list_stickies,
    "watch_member": engagement.watch_member,
    "unwatch_member": engagement.unwatch_member,
    "list_watched_members": engagement.list_watched_members,
    "set_modlog_channel": engagement.set_modlog_channel,
    "get_community_config": engagement.get_community_config,
    "enable_raid_mode": engagement.enable_raid_mode,
    "disable_raid_mode": engagement.disable_raid_mode,
    # new channels
    "bulk_create_channels": channels.bulk_create_channels,
    "set_category_slowmode": channels.set_category_slowmode,
    # new automod
    "create_automod_preset": automod.create_automod_preset,
    "create_regex_automod": automod.create_regex_automod,
    "toggle_automod_rule": automod.toggle_automod_rule,
    # new server
    "export_server_data": server.export_server_data,
    # new community
    "create_role_menu": community.create_role_menu,
    # ai & usage
    "get_ai_config": ai_tools.get_ai_config,
    "set_model": ai_tools.set_model,
    "set_personality": ai_tools.set_personality,
    "usage_report": ai_tools.usage_report,
    "set_usage_budget": ai_tools.set_usage_budget,
    # safety
    "undo_last_action": safety.undo_last_action,
    # templates
    "save_server_template": templates.save_server_template,
    "list_server_templates": templates.list_server_templates,
    "restore_server_template": templates.restore_server_template,
    "delete_server_template": templates.delete_server_template,
    # analytics
    "server_stats": analytics.server_stats,
    "member_growth": analytics.member_growth,
    "channel_activity": analytics.channel_activity,
    "summarize_channel": analytics.summarize_channel,
    "audit_log_summary": analytics.audit_log_summary,
    "modlog_digest": analytics.modlog_digest,
    "diff_roles": analytics.diff_roles,
    "diff_channel_permissions": analytics.diff_channel_permissions,
    # scheduling
    "create_recurring_announcement": scheduling.create_recurring_announcement,
    "list_recurring_announcements": scheduling.list_recurring_announcements,
    "cancel_recurring_announcement": scheduling.cancel_recurring_announcement,
    "set_birthday": scheduling.set_birthday,
    "remove_birthday": scheduling.remove_birthday,
    "list_birthdays": scheduling.list_birthdays,
    "set_birthday_channel": scheduling.set_birthday_channel,
    # new channels & roles tools
    "clone_channel_permissions": channels.clone_channel_permissions,
    "archive_channel": channels.archive_channel,
    "set_channel_topic": channels.set_channel_topic,
    "sync_all_channels_in_category": channels.sync_all_channels_in_category,
    "clean_empty_roles": roles.clean_empty_roles,
    "compare_roles": roles.compare_roles,
    # new members & memory tools
    "list_inactive_members": membersplus.list_inactive_members,
    "search_memories": memory.search_memories,
    "export_server_config": memory.export_server_config,
    "import_server_config": memory.import_server_config,
    # security
    "quarantine_member": security.quarantine_member,
    "unquarantine_member": security.unquarantine_member,
    "list_quarantined_members": security.list_quarantined_members,
    "lockdown_server": security.lockdown_server,
    "unlockdown_server": security.unlockdown_server,
    "audit_permissions": security.audit_permissions,
    # engagement
    "create_suggestion": engagement_plus.create_suggestion,
    "create_faq": engagement_plus.create_faq,
    "get_faq": engagement_plus.get_faq,
    "list_faqs": engagement_plus.list_faqs,
    "delete_faq": engagement_plus.delete_faq,
    "send_advanced_embed": engagement_plus.send_advanced_embed,
    "create_countdown": engagement_plus.create_countdown,
    # new channels & roles tools
    "slowmode_raid_mode": channels.slowmode_raid_mode,
    "clone_role_permissions": roles.clone_role_permissions,
    "bulk_role_add": roles.bulk_role_add,
    "bulk_role_remove": roles.bulk_role_remove,
    # new analytics & security tools
    "server_health_audit": analytics.server_health_audit,
    "find_inactive_channels": analytics.find_inactive_channels,
    "mass_kick_recent_joins": security.mass_kick_recent_joins,
    "mass_ban_recent_joins": security.mass_ban_recent_joins,
    "scan_suspicious_accounts": security.scan_suspicious_accounts,
    "anti_invite_scanner": security.anti_invite_scanner,
    # new engagement tools
    "create_announcement_draft": engagement_plus.create_announcement_draft,
    "quick_poll": engagement_plus.quick_poll,
}

# --- added after V2 ---
HANDLERS.update(
    {
        "list_undoable_actions": safety.list_undoable_actions,
        "create_button_role_menu": role_menus.create_button_role_menu,
        "list_role_menus": role_menus.list_role_menus,
        "delete_role_menu": role_menus.delete_role_menu,
        "add_auto_response": autoresponders.add_auto_response,
        "list_auto_responses": autoresponders.list_auto_responses,
        "remove_auto_response": autoresponders.remove_auto_response,
        "toggle_auto_response": autoresponders.toggle_auto_response,
        "set_channel_automation": automation.set_channel_automation,
        "list_channel_automation": automation.list_channel_automation,
        "set_log_channel": server_logs.set_log_channel,
        "disable_logging": server_logs.disable_logging,
        "get_log_config": server_logs.get_log_config,
        "set_antiraid": antiraid.set_antiraid,
        "get_antiraid": antiraid.get_antiraid,
        "setup_verification": verification.setup_verification,
        "disable_verification": verification.disable_verification,
        "set_warning_policy": modplus.set_warning_policy,
        "get_warning_policy": modplus.get_warning_policy,
        "create_stats_channel": stats_channels.create_stats_channel,
        "list_stats_channels": stats_channels.list_stats_channels,
        "remove_stats_channel": stats_channels.remove_stats_channel,
        "export_members": exports.export_members,
        "export_channel_transcript": exports.export_channel_transcript,
        "nuke_channel": channels.nuke_channel,
        "sort_channels": channels.sort_channels,
        "clear_reactions": chat.clear_reactions,
        "get_member_avatar": info.get_member_avatar,
        "get_role_info": info.get_role_info,
    }
)

# --- post-V2: creative, leveling, tickets, modmail, invites, blueprints ---
HANDLERS.update(
    {
        "create_html_game": games.create_html_game,
        "create_html_page": games.create_html_page,
        "edit_html_game": games.edit_html_game,
        "list_html_games": games.list_html_games,
        "list_game_templates": games.list_game_templates,
        "post_html_game": games.post_html_game,
        "revert_html_game": games.revert_html_game,
        "delete_html_game": games.delete_html_game,
        "generate_image": images.generate_image,
        "generate_video": videos.generate_video,
        "list_video_models": videos.list_video_models,
        "ai_scan_messages": ai_review.ai_scan_messages,
        "ai_review_member": ai_review.ai_review_member,
        "member_profile": info.member_profile,
        "setup_leveling": leveling.setup_leveling,
        "get_leveling_config": leveling.get_leveling_config,
        "set_level_role": leveling.set_level_role,
        "remove_level_role": leveling.remove_level_role,
        "get_rank": leveling.get_rank,
        "xp_leaderboard": leveling.xp_leaderboard,
        "set_member_xp": leveling.set_member_xp,
        "reset_xp": leveling.reset_xp,
        "create_ticket_panel": ticket_panels.create_ticket_panel,
        "disable_ticket_panel": ticket_panels.disable_ticket_panel,
        "setup_join_to_create": temp_voice.setup_join_to_create,
        "disable_join_to_create": temp_voice.disable_join_to_create,
        "enable_invite_tracking": invite_tracking.enable_invite_tracking,
        "get_invite_stats": invite_tracking.get_invite_stats,
        "invite_leaderboard": invite_tracking.invite_leaderboard,
        "setup_modmail": modmail.setup_modmail,
        "disable_modmail": modmail.disable_modmail,
        "list_modmail": modmail.list_modmail,
        "close_modmail": modmail.close_modmail,
        "setup_server_blueprint": blueprints.setup_server_blueprint,
        "list_blueprints": blueprints.list_blueprints,
        "schedule_message": jobs.schedule_message,
        "send_link_buttons": chat.send_link_buttons,
        "pick_random_member": membersplus.pick_random_member,
        "dehoist_members": membersplus.dehoist_members,
        "get_poll_results": polls.get_poll_results,
        "list_giveaways": giveaways.list_giveaways,
        "diff_server_template": templates.diff_server_template,
        "create_color_roles": power.create_color_roles,
        "bulk_rename_channels": power.bulk_rename_channels,
        "role_stats": power.role_stats,
        "post_server_stats_card": power.post_server_stats_card,
        "delete_empty_categories": power.delete_empty_categories,
        "move_messages": power.move_messages,
        "delegate_tasks": delegate.delegate_tasks,
        "clone_category": housekeeping.clone_category,
        "find_duplicate_roles": housekeeping.find_duplicate_roles,
        "archive_inactive_threads": housekeeping.archive_inactive_threads,
        "bulk_nickname": housekeeping.bulk_nickname,
    }
)

# Tools that never change anything: cached within a turn and not written to the audit log
_READ_PREFIXES = ("list_", "get_", "search_", "compare_", "diff_", "scan_", "find_")
_READ_EXTRA = frozenset(
    {
        "server_stats",
        "member_growth",
        "channel_activity",
        "audit_log_summary",
        "modlog_digest",
        "server_health_audit",
        "audit_permissions",
        "anti_invite_scanner",
        "summarize_channel",
        "usage_report",
        "bot_stats",
        "load_tools",
        "export_members",
        "export_channel_transcript",
        "ai_scan_messages",
        "ai_review_member",
        "member_profile",
        "invite_leaderboard",
        "pick_random_member",
        "role_stats",
    }
)
READ_ONLY_TOOLS: frozenset[str] = frozenset(
    n for n in HANDLERS if n.startswith(_READ_PREFIXES) or n in _READ_EXTRA
)

# Slow tools get more than the default per-call timeout (they touch many objects)
TOOL_TIMEOUTS: dict[str, float] = {
    "delegate_tasks": 150,
    "clone_category": 90,
    "archive_inactive_threads": 60,
    "bulk_nickname": 90,
    "move_messages": 90,
    "bulk_rename_channels": 90,
    "run_macro": 90,
    "restore_server_template": 60,
    "summarize_channel": 60,
    "purge_messages": 60,
    "purge_user_messages": 60,
    "anti_invite_scanner": 60,
    "lockdown_server": 60,
    "unlockdown_server": 60,
    "enable_raid_mode": 60,
    "disable_raid_mode": 60,
    "mass_ban_recent_joins": 90,
    "mass_kick_recent_joins": 45,
    "bulk_role_add": 45,
    "bulk_role_remove": 45,
    "mass_rank": 45,
    "mass_timeout": 45,
    "lock_category": 45,
    "unlock_category": 45,
    "clean_empty_roles": 60,
    "prune_members": 60,
    "sync_all_channels_in_category": 60,
    "bulk_create_channels": 60,
    "set_category_slowmode": 45,
    "slowmode_raid_mode": 60,
    "channel_activity": 40,
    "close_staff_ticket": 40,
    "export_server_data": 40,
    "bulk_delete_invites": 60,
    "quarantine_member": 45,
    "export_members": 40,
    "export_channel_transcript": 60,
    "nuke_channel": 30,
    "setup_verification": 30,
    "ai_scan_messages": 100,
    "ai_review_member": 100,
    "dehoist_members": 90,
    "create_ticket_panel": 30,
    "generate_video": 60,
    "enable_invite_tracking": 30,
}


def _parse_arguments(raw: str | dict[str, Any] | None) -> dict[str, Any]:
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return dict(raw)
    raw = str(raw).strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        log.warning("tool arguments were not valid JSON: %r", raw[:200])
        return {}


def _signature_filter(handler: ToolHandler, args: dict[str, Any]) -> dict[str, Any]:
    """Drop kwargs the handler doesn't accept (models sometimes invent extra fields)."""
    sig = py_inspect.signature(handler)
    if any(p.kind == py_inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()):
        return args
    allowed = {
        k
        for k, p in sig.parameters.items()
        if p.kind in (py_inspect.Parameter.POSITIONAL_OR_KEYWORD, py_inspect.Parameter.KEYWORD_ONLY)
        and k not in _RESERVED
    }
    return {k: v for k, v in args.items() if k in allowed}


def _result_ok(result: str) -> bool:
    try:
        parsed = json.loads(result) if isinstance(result, str) else {}
    except (json.JSONDecodeError, TypeError):
        return True
    return not (isinstance(parsed, dict) and parsed.get("ok") is False)


def tool_timeout(name: str) -> float:
    return float(TOOL_TIMEOUTS.get(name, TOOL_TIMEOUT_SECONDS))


async def run_tool(
    name: str,
    arguments: str | dict[str, Any] | None,
    *,
    guild: discord.Guild,
    requester: discord.Member,
    current_channel: discord.abc.GuildChannel | discord.Thread | None,
    source_message: discord.Message | None = None,
    as_undo: bool = False,
) -> str:
    """Run one tool as `requester` (re-checked here — every entry point goes through this).

    as_undo=True marks the logged action as already undone so "undo" never re-reverses
    the reversal itself.
    """
    if not isinstance(requester, discord.Member) or not is_admin_or_owner(requester):
        log.warning("blocked tool %s for non-admin requester %s", name, getattr(requester, "id", "?"))
        return result_json(False, error="refused: requester is not the owner, an Administrator or a Bot Controller")

    if requester.guild is None or requester.guild.id != guild.id:
        return result_json(False, error="refused: requester is not in this guild")

    handler = HANDLERS.get(name)
    if handler is None:
        from zeroai.tools.registry.selection import resolve_tool_name

        resolved = resolve_tool_name(name)
        if resolved and resolved in HANDLERS:
            log.info("resolved unknown tool %r → %s", name, resolved)
            name = resolved
            handler = HANDLERS[name]
    if handler is None:
        return result_json(False, error=f"unknown tool: {name}")

    args = _parse_arguments(arguments)
    for reserved in _RESERVED:
        args.pop(reserved, None)
    log.info("tool call: %s(%s)", name, {k: args[k] for k in list(args)[:8]})

    token = CURRENT_REQUESTER.set(requester)
    try:
        result = await handler(
            guild=guild,
            requester=requester,
            current_channel=current_channel,
            source_message=source_message,
            **_signature_filter(handler, args),
        )
    except AmbiguousResolve as exc:
        result = result_json(False, error=exc.message)
    except discord.Forbidden:
        result = result_json(False, error="Discord says the bot lacks permission for that (check role order / perms)")
    except discord.HTTPException as exc:
        result = result_json(False, error=f"discord error: {exc}")
    except Exception as exc:
        log.exception("tool %s failed", name)
        result = result_json(False, error=f"tool error: {exc}")
    finally:
        CURRENT_REQUESTER.reset(token)

    if not isinstance(result, str):
        result = result_json(True, result=result)

    # Read-only tools are not worth an audit row (keeps action_log small and undo fast)
    if name not in READ_ONLY_TOOLS:
        try:
            from zeroai.storage.db import db

            await db.a_log_action(
                guild_id=guild.id,
                channel_id=getattr(current_channel, "id", None),
                actor_id=requester.id,
                actor_name=getattr(requester, "display_name", None) or requester.name,
                tool=name,
                arguments=args,
                result=result,
                ok=_result_ok(result),
                undone=as_undo,
            )
        except Exception:
            log.exception("failed to write action_log")

    return result
