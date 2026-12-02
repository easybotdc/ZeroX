"""Attach a small everyday tool set, plus anything load_tools / keywords request."""

from __future__ import annotations

import json
import re
from typing import Any

from zeroai.tools.registry.catalog import _GROUPS, resolve_category
from zeroai.tools.registry.schemas import TOOL_SCHEMAS

_SCHEMA_BY_NAME: dict[str, dict[str, Any]] = {
    (s.get("function") or {}).get("name") or "": s for s in TOOL_SCHEMAS
}
_SCHEMA_BY_NAME.pop("", None)

_LOADER_TOOLS = frozenset({"load_tools", "list_tools"})

# Always attached so common admin asks don't need a load_tools round first.
CORE: frozenset[str] = frozenset(
    {
        "load_tools",
        "list_tools",
        "list_channels",
        "list_roles",
        "get_channel_info",
        "get_member_info",
        "create_channel",
        "edit_channel",
        "delete_channel",
        "lock_channel",
        "unlock_channel",
        "timeout_member",
        "kick_member",
        "ban_member",
        "purge_messages",
        "delete_message",
        "send_message",
        "rank",
        "unrank",
        "create_role",
        "warn_member",
        "undo_last_action",
    }
)


def all_tool_names() -> set[str]:
    return set(_SCHEMA_BY_NAME)


def _names_for_group(group: str) -> set[str]:
    return set(_GROUPS.get(group, ()))


def _parse_args(arguments: str | dict[str, Any] | None) -> dict[str, Any]:
    if arguments is None:
        return {}
    if isinstance(arguments, dict):
        return arguments
    try:
        parsed = json.loads(arguments)
        return parsed if isinstance(parsed, dict) else {}
    except (json.JSONDecodeError, TypeError):
        return {}


def resolve_tool_name(raw: str) -> str | None:
    key = (raw or "").strip().strip("`").strip()
    if not key or key in _LOADER_TOOLS:
        return None
    if key in _SCHEMA_BY_NAME:
        return key
    alt = key.replace("-", "_").replace(" ", "_")
    if alt in _SCHEMA_BY_NAME:
        return alt
    lower = alt.lower()
    hits = [n for n in _SCHEMA_BY_NAME if n.lower() == lower]
    if len(hits) == 1:
        return hits[0]
    return None


def _split_names(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, list):
        bits: list[str] = []
        for item in raw:
            bits.extend(_split_names(item))
        return bits
    text = str(raw).strip()
    if not text:
        return []
    for sep in (";", "|"):
        text = text.replace(sep, ",")
    out: list[str] = []
    for chunk in text.split(","):
        for bit in chunk.split():
            name = bit.strip().strip("`").strip()
            if name:
                out.append(name)
    return out


def names_from_loader_args(arguments: str | dict[str, Any] | None) -> set[str]:
    """After load_tools / list_tools, attach those names or that category's schemas."""
    args = _parse_args(arguments)
    names: set[str] = set()
    cat = resolve_category(str(args.get("category") or ""))
    if cat:
        names.update(_names_for_group(cat))
    for key in ("names", "name", "tools", "tool"):
        for item in _split_names(args.get(key)):
            resolved = resolve_tool_name(item)
            if resolved:
                names.add(resolved)
    names.difference_update(_LOADER_TOOLS)
    return names


def names_from_loader_result(raw: str | None) -> set[str]:
    """Parse load_tools / list_tools JSON so schemas attach even if arguments were messy."""
    if not raw:
        return set()
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return set()
    if not isinstance(data, dict):
        return set()
    names: set[str] = set()
    for item in data.get("loaded") or []:
        resolved = resolve_tool_name(str(item))
        if resolved:
            names.add(resolved)
    cats = data.get("categories")
    if isinstance(cats, dict):
        for val in cats.values():
            if isinstance(val, list):
                for item in val:
                    resolved = resolve_tool_name(str(item))
                    if resolved:
                        names.add(resolved)
    names.difference_update(_LOADER_TOOLS)
    return names


# Back-compat alias used by older call sites
names_from_list_tools_args = names_from_loader_args

# keywords → the specific tools they imply. Matched on word boundaries (+ common suffixes).
# Attaching only what a request plausibly needs keeps every round's prompt small; anything
# else is one load_tools call away. (Mapping whole categories used to attach 30-70 schemas.)
_KEYWORDS: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("timeout", "time out", "mute", "untimeout", "unmute"),
     ("timeout_member", "remove_timeout", "mass_timeout", "list_timed_out_members", "server_mute_member")),
    (("kick",), ("kick_member", "mass_kick_recent_joins")),
    (("ban", "unban", "softban", "tempban", "banned", "hackban"),
     ("ban_member", "unban_member", "softban_member", "tempban_member", "list_bans", "get_ban")),
    (("warn", "warning", "strike"),
     ("warn_member", "list_warnings", "remove_warning", "clear_warnings", "set_warning_policy", "get_warning_policy")),
    (("purge", "clear messages", "delete messages", "clean up", "cleanup", "wipe chat"),
     ("purge_messages", "purge_user_messages", "delete_message")),
    (("nuke",), ("nuke_channel",)),
    (("nickname", "nick", "rename member"), ("change_nickname",)),
    (("mod case", "case"), ("open_mod_case", "list_mod_cases", "get_mod_case", "close_mod_case")),
    (("note", "notes"), ("note_member", "list_member_notes", "clear_member_notes")),
    (("temprole", "temp role", "temporary role"), ("temprole_member",)),
    (("slowmode", "slow mode", "slow down"), ("set_slowmode", "set_category_slowmode", "slowmode_raid_mode")),
    (("lock", "unlock", "lockdown", "unlockdown"),
     ("lock_category", "unlock_category", "lockdown_server", "unlockdown_server")),
    (("hide", "unhide", "private", "hidden", "visible"), ("hide_channel", "unhide_channel", "set_channel_permissions")),
    (("permission", "perm", "overwrite", "access", "can see", "cant see", "can't see", "who can"),
     ("set_channel_permissions", "restrict_perms_below_role", "clear_channel_permission_overwrites",
      "list_channel_permissions", "sync_channel_permissions", "get_effective_permissions", "list_who_can_see",
      "clone_channel_permissions", "set_role_permissions")),
    (("nsfw", "age restrict"), ("set_nsfw",)),
    (("category", "categories"),
     ("create_category", "sync_all_channels_in_category", "lock_category", "unlock_category", "sort_channels")),
    (("clone", "copy", "duplicate"), ("clone_channel", "copy_role", "clone_role_permissions", "clone_channel_permissions")),
    (("archive",), ("archive_channel", "archive_thread")),
    (("topic",), ("set_channel_topic",)),
    (("sort", "alphabetical", "reorder"), ("sort_channels", "move_role")),
    (("channels",), ("bulk_create_channels",)),
    (("role", "roles", "promote", "demote", "hoist", "mentionable"),
     ("delete_role", "edit_role", "move_role", "set_role_permissions", "copy_role", "mass_rank", "add_roles",
      "strip_roles", "list_role_members", "get_role_info", "bulk_role_add", "bulk_role_remove", "list_empty_roles")),
    (("empty role", "unused role", "clean roles"), ("list_empty_roles", "clean_empty_roles")),
    (("thread",),
     ("create_thread", "create_private_thread", "list_threads", "archive_thread", "lock_thread", "edit_thread",
      "add_thread_member", "remove_thread_member")),
    (("forum", "tag", "forum post"),
     ("create_forum_post", "list_forum_tags", "add_forum_tag", "delete_forum_tag", "set_forum_post_tags",
      "create_forum_channel")),
    (("voice", "vc", "deafen", "disconnect", "move everyone", "drag"),
     ("list_voice_members", "move_member", "disconnect_member", "server_mute_member", "server_deafen_member",
      "move_all_voice", "disconnect_all_voice", "set_voice_status", "create_voice_channel")),
    (("stage",), ("start_stage", "end_stage")),
    (("automod", "auto mod", "filter", "blocked words", "bad words", "profanity", "swear", "slur", "scam"),
     ("list_automod_rules", "create_keyword_automod", "create_regex_automod", "create_automod_preset",
      "toggle_automod_rule", "delete_automod_rule")),
    (("audit log",), ("get_audit_log", "audit_log_summary")),
    (("prune",), ("prune_members",)),
    (("event", "scheduled event"),
     ("list_scheduled_events", "create_scheduled_event", "edit_scheduled_event", "delete_scheduled_event",
      "list_event_users")),
    (("server name", "server description", "verification level", "content filter", "afk", "system channel",
      "server settings", "edit server"),
     ("edit_server", "set_default_notifications", "set_preferred_locale", "set_premium_progress_bar")),
    (("rules channel", "updates channel"), ("set_rules_channel", "set_updates_channel")),
    (("pin", "unpin", "pinned"), ("pin_message", "unpin_message", "list_pins")),
    (("react", "reaction"), ("add_reaction", "remove_reaction", "clear_reactions")),
    (("embed",), ("send_embed", "send_advanced_embed")),
    (("crosspost", "publish"), ("crosspost_message", "follow_announcement")),
    (("edit message", "edit your message", "edit that"), ("edit_bot_message", "get_message")),
    (("search messages", "find message", "find messages", "look for message"), ("search_messages", "get_message")),
    (("remind", "reminder"), ("create_reminder", "list_reminders", "cancel_reminder")),
    (("macro",), ("create_macro", "run_macro", "list_macros", "delete_macro")),
    (("remember", "memory", "memories", "forget", "note that"),
     ("remember", "forget", "list_memories", "search_memories")),
    (("alias",), ("set_alias", "list_aliases", "remove_alias")),
    (("setting", "config", "configuration"),
     ("set_setting", "get_setting", "list_settings", "delete_setting", "export_server_config", "import_server_config")),
    (("snippet", "canned"), ("save_snippet", "post_snippet", "list_snippets", "delete_snippet")),
    (("schedule", "later", "tomorrow", "tonight", "in an hour"),
     ("schedule_tool", "list_scheduled_tools", "cancel_scheduled_tool", "create_reminder")),
    (("slash", "command", "subcommand"),
     ("create_slash_command", "list_slash_commands", "edit_slash_command", "delete_slash_command")),
    (("invite", "vanity"),
     ("create_invite", "list_invites", "delete_invite", "bulk_delete_invites", "pause_invites", "get_vanity_url",
      "set_vanity_url")),
    (("webhook",), ("list_webhooks", "create_webhook", "edit_webhook", "delete_webhook", "send_webhook_message")),
    (("emoji", "emote", "sticker"),
     ("list_emojis", "delete_emoji", "rename_emoji", "list_stickers", "delete_sticker", "rename_sticker")),
    (("soundboard",), ("list_soundboard_sounds", "delete_soundboard_sound")),
    (("poll", "vote"), ("create_poll", "close_poll", "quick_poll")),
    (("ticket",), ("setup_ticket_category", "open_staff_ticket", "close_staff_ticket", "list_staff_tickets")),
    (("giveaway",), ("start_giveaway", "draw_giveaway", "reroll_giveaway")),
    (("sticky",), ("pin_sticky", "clear_sticky", "list_stickies")),
    (("welcome", "goodbye", "join message", "leave message", "greet"),
     ("set_goodbye_channel", "set_goodbye_text", "list_lifecycle_config")),
    (("autorole", "auto role", "join role"), ("set_autorole", "get_autorole")),
    (("reaction role", "role menu", "self role", "self assign", "self-assign", "button role", "pick roles",
      "choose roles"),
     ("create_button_role_menu", "list_role_menus", "delete_role_menu", "add_reaction_role", "remove_reaction_role",
      "list_reaction_roles")),
    (("starboard", "star board", "hall of fame"), ("setup_starboard", "disable_starboard", "get_starboard_config")),
    (("raid", "raider", "raiders", "anti raid", "antiraid", "alts", "alt accounts", "burner", "suspicious"),
     ("enable_raid_mode", "disable_raid_mode", "set_antiraid", "get_antiraid", "mass_kick_recent_joins",
      "mass_ban_recent_joins", "scan_suspicious_accounts", "lockdown_server", "pause_invites")),
    (("watch", "watchlist"), ("watch_member", "unwatch_member", "list_watched_members")),
    (("modlog", "mod log"), ("set_modlog_channel", "modlog_digest", "get_community_config")),
    (("log", "logs", "logging", "deleted messages", "edited messages"),
     ("set_log_channel", "disable_logging", "get_log_config")),
    (("widget",), ("get_server_widget", "set_server_widget")),
    (("dm", "dms", "direct message", "message him", "message her", "message them"), ("send_dm", "freeze_dms")),
    (("bots",), ("list_bots",)),
    (("new members", "joined", "joins", "newest"), ("list_new_members", "member_growth")),
    (("inactive", "dead", "quiet"), ("list_inactive_members", "find_inactive_channels", "list_quiet_channels")),
    (("without role", "no role", "unroled"), ("list_members_without_role",)),
    (("search member", "find member", "find user", "who is", "look up"), ("search_members",)),
    (("avatar", "pfp", "profile picture", "banner"), ("get_member_avatar",)),
    (("model", "personality", "usage", "cost", "token", "budget", "spend", "openrouter", "llm"),
     ("get_ai_config", "set_model", "set_personality", "usage_report", "set_usage_budget")),
    (("undo", "revert", "rollback", "reverse", "oops", "take that back"),
     ("undo_last_action", "list_undoable_actions", "list_actions")),
    (("history", "what did you do", "actions"), ("list_actions", "list_undoable_actions", "bot_stats")),
    (("template", "backup", "snapshot", "restore"),
     ("save_server_template", "list_server_templates", "restore_server_template", "delete_server_template")),
    (("stats", "statistics", "activity", "growth", "digest", "health", "overview"),
     ("server_stats", "member_growth", "channel_activity", "server_health_audit", "modlog_digest")),
    (("summarize", "summary", "tldr", "recap", "what happened"), ("summarize_channel", "audit_log_summary")),
    (("compare", "diff", "difference"), ("compare_roles", "compare_member_roles", "diff_roles", "diff_channel_permissions")),
    (("recurring", "repeat", "repeating", "every day", "every week", "every monday", "every hour", "daily",
      "weekly", "hourly"),
     ("create_recurring_announcement", "list_recurring_announcements", "cancel_recurring_announcement")),
    (("birthday", "bday"), ("set_birthday", "remove_birthday", "list_birthdays", "set_birthday_channel")),
    (("quarantine", "isolate", "compromised", "hacked"),
     ("quarantine_member", "unquarantine_member", "list_quarantined_members")),
    (("security", "secure", "dangerous", "risky", "audit"),
     ("audit_permissions", "server_health_audit", "list_dangerous_roles", "scan_suspicious_accounts")),
    (("invite links", "invite spam", "advertising", "self promo"), ("anti_invite_scanner", "create_automod_preset")),
    (("suggestion", "suggest"), ("create_suggestion",)),
    (("faq",), ("create_faq", "get_faq", "list_faqs", "delete_faq")),
    (("countdown",), ("create_countdown",)),
    (("announce", "announcement"), ("create_announcement_draft", "send_embed", "crosspost_message")),
    (("auto reply", "auto-reply", "autoreply", "auto response", "autoresponder", "auto respond", "trigger",
      "keyword reply", "when someone says"),
     ("add_auto_response", "list_auto_responses", "remove_auto_response", "toggle_auto_response")),
    (("auto thread", "auto-thread", "auto publish", "media only", "images only", "only images", "no links",
      "block links", "links only"),
     ("set_channel_automation", "list_channel_automation")),
    (("verify", "verification", "verified", "captcha", "gate"), ("setup_verification", "disable_verification")),
    (("counter", "member count", "stats channel", "stat channel"),
     ("create_stats_channel", "list_stats_channels", "remove_stats_channel")),
    (("export", "csv", "spreadsheet", "transcript"),
     ("export_members", "export_channel_transcript", "export_server_data", "export_server_config")),
    (("integration",), ("list_integrations",)),
    (("boost", "booster", "nitro"), ("list_boosters", "set_premium_progress_bar")),
    (("game", "games", "minigame", "arcade", "snake", "pong", "breakout", "flappy", "2048", "tic tac toe",
      "tictactoe", "minesweeper", "clicker", "platformer", "shooter", "puzzle"),
     ("create_html_game", "edit_html_game", "list_html_games", "list_game_templates", "post_html_game",
      "revert_html_game", "delete_html_game")),
    (("webpage", "web page", "website", "html", "landing page", "mini app", "web app", "page for"),
     ("create_html_page", "edit_html_game", "list_html_games", "post_html_game", "revert_html_game")),
    (("image", "picture", "draw", "drawing", "illustration", "logo", "artwork", "wallpaper", "photo"), ("generate_image",)),
    (("video", "clip", "animation", "animate", "trailer", "footage", "veo", "sora"),
     ("generate_video", "list_video_models")),
    (("scan", "toxic", "toxicity", "rule breaking", "check messages", "bad behavior", "behaviour", "review member"),
     ("ai_scan_messages", "ai_review_member", "member_profile")),
    (("profile", "dossier", "background check", "history on", "info on"), ("member_profile", "get_member_info")),
    (("level", "levels", "leveling", "levelling", "xp", "leaderboard", "rank card"),
     ("setup_leveling", "get_leveling_config", "set_level_role", "remove_level_role", "get_rank", "xp_leaderboard",
      "set_member_xp", "reset_xp")),
    (("ticket panel", "ticket button", "support ticket", "tickets", "help desk"),
     ("create_ticket_panel", "disable_ticket_panel", "list_staff_tickets")),
    (("join to create", "join-to-create", "temp voice", "temporary voice", "personal vc", "private vc", "voice rooms"),
     ("setup_join_to_create", "disable_join_to_create")),
    (("invites", "invited", "inviter", "who invited", "invite tracking", "invite leaderboard"),
     ("enable_invite_tracking", "get_invite_stats", "invite_leaderboard")),
    (("modmail", "mod mail", "dm staff", "contact staff", "message the staff", "dms to the bot"),
     ("setup_modmail", "disable_modmail", "list_modmail", "close_modmail")),
    (("blueprint", "set up the server", "setup the server", "setup server", "server layout", "build a server",
      "build the server", "make the server", "server structure"),
     ("setup_server_blueprint", "list_blueprints", "save_server_template")),
    (("schedule a message", "post later", "send later", "post at", "send at"), ("schedule_message",)),
    (("link button", "link buttons", "buttons"), ("send_link_buttons",)),
    (("random member", "pick someone", "pick a random", "raffle", "random winner"), ("pick_random_member",)),
    (("dehoist", "hoisting", "hoisted", "names starting with"), ("dehoist_members",)),
    (("results", "votes", "who won"), ("get_poll_results", "list_giveaways")),
    (("counting", "count channel", "auto react", "auto-react", "autoreact"), ("set_channel_automation",)),
    (("template diff", "compare template", "what changed"), ("diff_server_template",)),
    (("color role", "colour role", "color palette", "colour palette", "name color", "name colour"),
     ("create_color_roles",)),
    (("rename channels", "rename all channels", "emoji prefix", "channel prefix", "prefix the channels"),
     ("bulk_rename_channels",)),
    (("role stats", "role counts", "biggest roles", "how many people have", "members per role"), ("role_stats",)),
    (("stats card", "stats embed", "server card", "post the stats", "post server stats"), ("post_server_stats_card",)),
    (("empty categor",), ("delete_empty_categories",)),
    (("clone category", "copy category", "duplicate category", "clone the category", "copy the category"),
     ("clone_category",)),
    (("duplicate role", "same role", "role cleanup", "clean up roles", "cleanup roles"), ("find_duplicate_roles",)),
    (("old threads", "inactive threads", "stale threads", "dead threads", "archive threads"),
     ("archive_inactive_threads",)),
    (("nickname everyone", "nicknames for", "nickname format", "nickname pattern", "rename everyone",
      "reset nicknames", "reset all nicknames"), ("bulk_nickname",)),
    (("move messages", "move the conversation", "move this conversation", "move the chat", "move these messages"),
     ("move_messages",)),
    (("and also", "in parallel", "at the same time", "overhaul", "full setup", "several things", "multiple things"),
     ("delegate_tasks",)),
)

_SUFFIX = r"(?:s|es|ed|d|ing|ning|ned|ted|er|ers)?"


def _compile(words: tuple[str, ...]) -> re.Pattern[str]:
    alts = sorted({re.escape(w).replace(r"\ ", r"\s+") for w in words}, key=len, reverse=True)
    return re.compile(rf"(?<![a-z0-9])(?:{'|'.join(alts)}){_SUFFIX}(?![a-z0-9])", re.IGNORECASE)


_KEYWORD_RES: tuple[tuple[re.Pattern[str], tuple[str, ...]], ...] = tuple(
    (_compile(words), tools) for words, tools in _KEYWORDS
)


_NAME_RE: re.Pattern[str] | None = None
_NAME_LOOKUP: dict[str, str] = {}


def names_mentioned(user_text: str) -> set[str]:
    """If the admin named a tool (create_poll / "create poll"), attach just that schema."""
    global _NAME_RE
    blob = (user_text or "").lower()
    if not blob:
        return set()
    if _NAME_RE is None:
        for name in _SCHEMA_BY_NAME:
            if name in _LOADER_TOOLS:
                continue
            _NAME_LOOKUP[name] = name
            _NAME_LOOKUP[name.replace("_", " ")] = name
        alts = sorted((re.escape(k) for k in _NAME_LOOKUP), key=len, reverse=True)
        _NAME_RE = re.compile(rf"(?<![a-z0-9_])(?:{'|'.join(alts)})(?![a-z0-9_])")
    return {_NAME_LOOKUP[m.group(0)] for m in _NAME_RE.finditer(blob) if m.group(0) in _NAME_LOOKUP}


def names_from_keywords(user_text: str) -> set[str]:
    blob = user_text or ""
    if not blob:
        return set()
    names: set[str] = set()
    for pattern, tools in _KEYWORD_RES:
        if pattern.search(blob):
            names.update(tools)
    names.difference_update(_LOADER_TOOLS)
    return names


def select_schemas(
    user_text: str,
    extra_names: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Full schemas in TOOL_SCHEMAS order — CORE + keywords + requested names."""
    names: set[str] = set(CORE)
    names.update(names_mentioned(user_text))
    names.update(names_from_keywords(user_text))
    if extra_names:
        names.update(extra_names)

    selected = [_SCHEMA_BY_NAME[n] for n in _SCHEMA_BY_NAME if n in names]
    if selected:
        return selected
    return [_SCHEMA_BY_NAME[n] for n in CORE if n in _SCHEMA_BY_NAME]
