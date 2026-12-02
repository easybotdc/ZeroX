"""OpenRouter tool / function schemas for ZeroX (py-cord)."""

from __future__ import annotations

from typing import Any


def _tool(
    name: str,
    description: str,
    properties: dict[str, Any],
    required: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": dict(properties or {}),
                "required": list(required or []),
            },
        },
    }


_CH = {
    "channel": {
        "type": "string",
        "description": "Channel name, #mention, or id. Defaults to the current channel.",
    }
}

TOOL_SCHEMAS: list[dict[str, Any]] = [
    # --- Power / subagents ---
    _tool(
        "delegate_tasks",
        "Hand difficult or long work to subagents: 1 task for one big job (e.g. a slash command with real code, "
        "a full ticket/levels setup, a game), or several independent jobs that run at the same time (up to 15, "
        "but only as many as the work really splits into — usually 1-3). Each task must "
        "be self-contained with every detail it needs. Returns each subagent's report. Not for small asks.",
        {
            "tasks": {
                "type": "array",
                "items": {"type": "string"},
                "description": "1-15 self-contained task descriptions (one per independent job; never pad), each with all the details it needs.",
            }
        },
        ["tasks"],
    ),
    _tool(
        "clone_category",
        "Duplicate a whole category: every channel with its topic, slowmode and permission overwrites.",
        {"category": {"type": "string"}, "new_name": {"type": "string"}},
        ["category"],
    ),
    _tool(
        "find_duplicate_roles",
        "Find roles that share a name, or the exact same permissions and colour (cleanup candidates). Changes nothing.",
        {},
    ),
    _tool(
        "archive_inactive_threads",
        "Archive threads with no messages in the last N days (default 7), optionally only under one channel. "
        "dry_run defaults to true (preview).",
        {"days": {"type": "integer"}, "channel": {"type": "string"}, "dry_run": {"type": "boolean"}},
    ),
    _tool(
        "bulk_nickname",
        "Give everyone in a role a nickname from a pattern ({name} = their username, max 32 chars), e.g. "
        "'[Staff] {name}', or reset=true to clear their nicknames. Skips people above you or the bot. "
        "dry_run defaults to true (preview).",
        {
            "role": {"type": "string"},
            "pattern": {"type": "string"},
            "reset": {"type": "boolean"},
            "dry_run": {"type": "boolean"},
        },
        ["role"],
    ),
    _tool(
        "create_color_roles",
        "Create cosmetic colour roles (no permissions). palette: rainbow, pastel, neon, dark — or colors='Name=#hex, ...'. "
        "dry_run defaults to true (preview).",
        {
            "palette": {"type": "string"},
            "colors": {"type": "string", "description": "Custom list: 'Ruby=#E0115F, Sky=#87CEEB'"},
            "prefix": {"type": "string", "description": "Optional name prefix, e.g. '🎨'"},
            "dry_run": {"type": "boolean"},
        },
    ),
    _tool(
        "bulk_rename_channels",
        "Rename many channels at once: find/replace text, add_prefix or remove_prefix (e.g. an emoji), "
        "optionally only in one category. dry_run defaults to true (preview).",
        {
            "find": {"type": "string"},
            "replace": {"type": "string"},
            "add_prefix": {"type": "string"},
            "remove_prefix": {"type": "string"},
            "category": {"type": "string"},
            "dry_run": {"type": "boolean"},
        },
    ),
    _tool(
        "role_stats",
        "Member count per role (largest first), plus empty, bot-managed and admin roles.",
        {"limit": {"type": "integer"}},
    ),
    _tool(
        "post_server_stats_card",
        "Post a polished server stats embed (members, new this week, boosts, channels, biggest roles).",
        {**_CH, "title": {"type": "string"}},
    ),
    _tool(
        "delete_empty_categories",
        "Delete categories with no channels in them. dry_run defaults to true (preview).",
        {"dry_run": {"type": "boolean"}},
    ),
    _tool(
        "move_messages",
        "Move the last N (max 50) messages from a channel to another, keeping author names/avatars via a webhook; "
        "deletes the originals by default.",
        {
            "destination": {"type": "string", "description": "Target text channel."},
            "source": {"type": "string", "description": "Source channel (default: current)."},
            "count": {"type": "integer"},
            "delete_originals": {"type": "boolean"},
        },
        ["destination"],
    ),
    # --- Info ---
    _tool(
        "list_channels",
        "List server channels. Optional type filter: text, voice, forum, category, stage, announcement. Optional limit.",
        {
            "type": {"type": "string", "description": "Optional filter: text | voice | forum | category | stage | announcement"},
            "limit": {"type": "integer", "description": "Max results (default all, cap 200)."},
        },
    ),
    _tool("list_roles", "List all roles with position, color, and admin flag.", {}),
    _tool("get_server_info", "Server overview: name, member count, boosts, community/NEWS features.", {}),
    _tool(
        "get_channel_info",
        "Details for a channel (topic, slowmode, voice limit/bitrate, overwrites count).",
        _CH,
    ),
    _tool("list_channel_permissions", "List permission overwrites on a channel.", _CH),
    _tool(
        "get_member_info",
        "Info about a member: roles, join date, admin flag, timeout status.",
        {"member": {"type": "string", "description": "Mention, username, or id."}},
        required=["member"],
    ),
    _tool(
        "list_members",
        "Search/list members (max 50). Optional name query.",
        {
            "query": {"type": "string", "description": "Optional name filter."},
            "limit": {"type": "integer", "description": "Max results 1–50 (default 25)."},
        },
    ),
    # --- Channel permissions ---
    _tool(
        "restrict_perms_below_role",
        "Deny permissions for every role below a pivot role on a channel "
        "(text or voice). Default: send_messages (text) or connect (voice). "
        "Aliases: chat/talk/send, view/see, connect/join, speak/mic, stream, etc.",
        {
            "role": {"type": "string", "description": "Pivot role — roles below this are restricted."},
            **_CH,
            "permissions": {
                "type": "string",
                "description": "Comma-separated perms/aliases. Default depends on channel type.",
            },
        },
        required=["role"],
    ),
    _tool(
        "set_channel_permissions",
        "Allow, deny, or reset specific permissions for a role, member, or @everyone on any channel. Merges bits.",
        {
            "target": {"type": "string", "description": "Role name, @mention, id, @everyone, or a member."},
            **_CH,
            "allow": {"type": "string", "description": "Comma-separated permissions to allow."},
            "deny": {"type": "string", "description": "Comma-separated permissions to deny."},
            "reset": {"type": "string", "description": "Comma-separated permissions to inherit."},
        },
        required=["target"],
    ),
    _tool(
        "clear_channel_permission_overwrites",
        "Clear one role's overwrite or all overwrites on a channel.",
        {**_CH, "target": {"type": "string", "description": "Optional role to clear. Omit = clear all."}},
    ),
    _tool("sync_channel_permissions", "Sync channel overwrites with its category.", _CH),
    _tool("lock_channel", "Lock channel: deny @everyone send (text) or connect (voice).", _CH),
    _tool("unlock_channel", "Unlock channel: reset @everyone send/connect to inherit.", _CH),
    # --- Channel management ---
    _tool(
        "create_channel",
        "Create a channel. Types: text, voice, announcement/news (needs Community), forum, category, stage. "
        "Bot can CREATE voice channels but never joins/talks/streams in VC.",
        {
            "name": {"type": "string", "description": "Channel name."},
            "type": {
                "type": "string",
                "description": "text | voice | announcement | forum | category | stage",
            },
            "category": {"type": "string", "description": "Optional category name/id."},
            "topic": {"type": "string", "description": "Optional topic (text/forum/announcement/stage)."},
            "nsfw": {"type": "boolean", "description": "Mark NSFW if supported."},
            "user_limit": {"type": "integer", "description": "Voice user limit (0 = unlimited)."},
            "bitrate": {"type": "integer", "description": "Voice bitrate."},
        },
        required=["name"],
    ),
    _tool(
        "create_text_channel",
        "Create a text channel (alias of create_channel type=text).",
        {
            "name": {"type": "string"},
            "category": {"type": "string"},
            "topic": {"type": "string"},
        },
        required=["name"],
    ),
    _tool(
        "create_voice_channel",
        "Create a voice channel (bot will not join it).",
        {
            "name": {"type": "string"},
            "category": {"type": "string"},
            "user_limit": {"type": "integer"},
            "bitrate": {"type": "integer"},
        },
        required=["name"],
    ),
    _tool(
        "create_announcement_channel",
        "Create an announcement/news channel (Community server required).",
        {"name": {"type": "string"}, "category": {"type": "string"}, "topic": {"type": "string"}},
        required=["name"],
    ),
    _tool(
        "create_forum_channel",
        "Create a forum channel.",
        {"name": {"type": "string"}, "category": {"type": "string"}, "topic": {"type": "string"}},
        required=["name"],
    ),
    _tool("create_category", "Create a category.", {"name": {"type": "string"}}, required=["name"]),
    _tool(
        "edit_channel",
        "Edit channel name/topic/nsfw/category/position; voice also user_limit/bitrate.",
        {
            **_CH,
            "name": {"type": "string"},
            "topic": {"type": "string"},
            "nsfw": {"type": "boolean"},
            "category": {"type": "string", "description": "Category name/id, or 'none' to clear."},
            "position": {"type": "integer"},
            "user_limit": {"type": "integer"},
            "bitrate": {"type": "integer"},
        },
    ),
    _tool("delete_channel", "Delete a channel.", {**_CH, "reason": {"type": "string"}}),
    _tool(
        "clone_channel",
        "Clone a channel (copies overwrites).",
        {**_CH, "name": {"type": "string", "description": "Optional new name."}},
    ),
    _tool(
        "set_slowmode",
        "Set slowmode seconds on a text/announcement channel (0 disables).",
        {"seconds": {"type": "integer"}, **_CH},
        required=["seconds"],
    ),
    # --- Roles ---
    _tool(
        "create_role",
        "Create a role.",
        {
            "name": {"type": "string"},
            "color": {"type": "string", "description": "Hex color like #ff0000."},
            "hoist": {"type": "boolean"},
            "mentionable": {"type": "boolean"},
            "permissions": {
                "type": "string",
                "description": "Comma-separated guild perms, e.g. kick_members,ban_members,administrator.",
            },
        },
        required=["name"],
    ),
    _tool("delete_role", "Delete a role.", {"role": {"type": "string"}, "reason": {"type": "string"}}, required=["role"]),
    _tool(
        "edit_role",
        "Edit a role's name/color/hoist/mentionable.",
        {
            "role": {"type": "string"},
            "name": {"type": "string"},
            "color": {"type": "string"},
            "hoist": {"type": "boolean"},
            "mentionable": {"type": "boolean"},
        },
        required=["role"],
    ),
    _tool(
        "rank",
        "Give a member a role, including Administrator roles (bot must have Administrator and sit above the role). "
        "Works on regular members, the owner, Administrators, and yourself.",
        {
            "member": {"type": "string"},
            "role": {"type": "string"},
            "reason": {"type": "string"},
        },
        required=["member", "role"],
    ),
    _tool(
        "unrank",
        "Remove a role from a member (including staff). Hierarchy still applies: bot must sit above the role.",
        {
            "member": {"type": "string"},
            "role": {"type": "string"},
            "reason": {"type": "string"},
        },
        required=["member", "role"],
    ),
    _tool(
        "move_role",
        "Change a role's position in the hierarchy (integer position).",
        {"role": {"type": "string"}, "position": {"type": "integer"}},
        required=["role", "position"],
    ),
    _tool(
        "set_role_permissions",
        "Enable/disable guild permission flags on a role (comma-separated), including Administrator.",
        {
            "role": {"type": "string"},
            "allow": {"type": "string", "description": "e.g. manage_messages,kick_members"},
            "deny": {"type": "string"},
        },
        required=["role"],
    ),
    _tool(
        "copy_role",
        "Duplicate a role's color/perms/hoist (including Administrator roles if the bot has Administrator).",
        {"role": {"type": "string"}, "name": {"type": "string", "description": "Optional new name."}},
        required=["role"],
    ),
    _tool(
        "mass_rank",
        "Give one role to many members at once (comma-separated, max 25).",
        {
            "role": {"type": "string"},
            "members": {"type": "string", "description": "Comma-separated mentions/names/ids."},
            "reason": {"type": "string"},
        },
        required=["role", "members"],
    ),
    # --- Moderation ---
    _tool(
        "timeout_member",
        "Timeout a member. Never works on yourself, the owner, or Administrators.",
        {
            "member": {"type": "string"},
            "duration": {"type": "string"},
            "reason": {"type": "string"},
        },
        required=["member", "duration"],
    ),
    _tool(
        "remove_timeout",
        "Remove a member's timeout. Non-punitive — OK on admins/owner/yourself (hierarchy still applies).",
        {"member": {"type": "string"}, "reason": {"type": "string"}},
        required=["member"],
    ),
    _tool(
        "kick_member",
        "Kick a member. Never works on yourself, the owner, or Administrators.",
        {"member": {"type": "string"}, "reason": {"type": "string"}},
        required=["member"],
    ),
    _tool(
        "ban_member",
        "Ban a member. Never works on yourself, the owner, or Administrators.",
        {
            "member": {"type": "string"},
            "reason": {"type": "string"},
            "delete_message_seconds": {
                "type": "integer",
                "description": "Delete their recent messages from last N seconds (0–604800).",
            },
        },
        required=["member"],
    ),
    _tool(
        "unban_member",
        "Unban a user by id, mention, or username.",
        {"user": {"type": "string"}, "reason": {"type": "string"}},
        required=["user"],
    ),
    _tool(
        "softban_member",
        "Softban: ban then unban (kick + delete recent messages, no lasting ban). "
        "Never works on yourself, the owner, or Administrators.",
        {
            "member": {"type": "string"},
            "reason": {"type": "string"},
            "delete_message_seconds": {
                "type": "integer",
                "description": "Delete their recent messages from last N seconds (default 86400).",
            },
        },
        required=["member"],
    ),
    _tool(
        "change_nickname",
        "Change a member nickname (empty string clears). Works on yourself / admins / owner "
        "(unlike kick/ban). Discord may still block editing the owner's nick or anyone above the bot role.",
        {"member": {"type": "string"}, "nickname": {"type": "string"}},
        required=["member", "nickname"],
    ),
    _tool(
        "purge_messages",
        "Bulk-delete the most recent N messages in a text channel/thread (max 50). "
        "Use delete_message instead when they point at a specific message. "
        "Your short confirmation reply will be auto-deleted a few seconds later.",
        {"amount": {"type": "integer"}, **_CH},
        required=["amount"],
    ),
    _tool(
        "send_message",
        "Type/post a message as ZeroX. Can include text and/or media: "
        "file_url / image_url / gif_url (https — gif/png/jpg/mp4 only; Discord previews the URL) and/or sticker (guild sticker name/id).",
        {
            "content": {"type": "string", "description": "Optional text (required if no media)."},
            **_CH,
            "file_url": {"type": "string", "description": "https URL — gif/png/jpg/mp4 only (Discord shows the preview; no download)."},
            "image_url": {"type": "string", "description": "Alias for file_url (png/jpg/gif)."},
            "gif_url": {"type": "string", "description": "Alias for file_url (gif)."},
            "sticker": {"type": "string", "description": "Guild sticker name or id."},
            "reply_to_message_id": {
                "type": "string",
                "description": "Optional message id or Discord message link to reply to.",
            },
        },
    ),
    _tool(
        "delete_message",
        "Delete specific message(s) by id, Discord message link, or the message the admin "
        "replied to (use_replied_message=true for 'delete that/this message'). "
        "Not for bulk recent purges — use purge_messages for 'delete the last N'.",
        {
            "message_id": {
                "type": "string",
                "description": "One message snowflake id or a discord.com/channels/.../.../... link.",
            },
            "message_ids": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Multiple message ids or links.",
            },
            **_CH,
            "use_replied_message": {
                "type": "boolean",
                "description": "If true, delete the message the admin is replying to.",
            },
        },
    ),
    # --- Chat extras ---
    _tool(
        "pin_message",
        "Pin a message (id/link or use_replied_message=true).",
        {
            "message_id": {"type": "string"},
            **_CH,
            "use_replied_message": {"type": "boolean"},
        },
    ),
    _tool(
        "unpin_message",
        "Unpin a message (id/link or use_replied_message=true).",
        {
            "message_id": {"type": "string"},
            **_CH,
            "use_replied_message": {"type": "boolean"},
        },
    ),
    _tool("list_pins", "List pinned messages in a channel.", _CH),
    _tool(
        "add_reaction",
        "Add an emoji reaction to a message (unicode or <:name:id>).",
        {
            "emoji": {"type": "string"},
            "message_id": {"type": "string"},
            **_CH,
            "use_replied_message": {"type": "boolean"},
        },
        required=["emoji"],
    ),
    _tool(
        "remove_reaction",
        "Remove a reaction. Omit member to remove ZeroX's own reaction.",
        {
            "emoji": {"type": "string"},
            "message_id": {"type": "string"},
            "member": {"type": "string"},
            **_CH,
            "use_replied_message": {"type": "boolean"},
        },
        required=["emoji"],
    ),
    _tool(
        "get_message",
        "Fetch a message by id/link or the replied-to message.",
        {
            "message_id": {"type": "string"},
            **_CH,
            "use_replied_message": {"type": "boolean"},
        },
    ),
    _tool(
        "search_messages",
        "Scan recent channel history for messages matching a text query and/or author (client-side).",
        {
            "query": {"type": "string"},
            "author": {"type": "string"},
            "limit": {"type": "integer"},
            **_CH,
        },
    ),
    _tool(
        "crosspost_message",
        "Publish/crosspost an announcement-channel message.",
        {
            "message_id": {"type": "string"},
            **_CH,
            "use_replied_message": {"type": "boolean"},
        },
    ),
    _tool(
        "edit_bot_message",
        "Edit one of ZeroX's own messages (id/link or reply to it).",
        {
            "content": {"type": "string"},
            "message_id": {"type": "string"},
            **_CH,
            "use_replied_message": {"type": "boolean"},
        },
        required=["content"],
    ),
    # --- Threads ---
    _tool(
        "create_thread",
        "Create a public thread in a text channel, or from a message_id.",
        {
            "name": {"type": "string"},
            **_CH,
            "message_id": {"type": "string"},
            "auto_archive_minutes": {
                "type": "integer",
                "description": "60, 1440, 4320, or 10080.",
            },
        },
        required=["name"],
    ),
    _tool(
        "create_forum_post",
        "Create a new forum post/thread with a starter message.",
        {
            "name": {"type": "string", "description": "Post title."},
            "content": {"type": "string", "description": "Starter message body."},
            "tags": {"type": "string", "description": "Optional comma-separated forum tag names."},
            **_CH,
        },
        required=["name"],
    ),
    _tool(
        "list_threads",
        "List active threads (optionally for one parent channel). include_archived for archived too.",
        {**_CH, "include_archived": {"type": "boolean"}},
    ),
    _tool(
        "archive_thread",
        "Archive or unarchive a thread (archived=true/false).",
        {"thread": {"type": "string"}, "archived": {"type": "boolean"}},
    ),
    _tool(
        "lock_thread",
        "Lock or unlock a thread (locked=true/false).",
        {"thread": {"type": "string"}, "locked": {"type": "boolean"}},
    ),
    _tool(
        "edit_thread",
        "Edit thread name / slowmode / auto-archive.",
        {
            "thread": {"type": "string"},
            "name": {"type": "string"},
            "slowmode_delay": {"type": "integer"},
            "auto_archive_minutes": {"type": "integer"},
        },
    ),
    # --- Emoji / stickers ---
    _tool("list_emojis", "List custom server emojis.", {}),
    _tool(
        "delete_emoji",
        "Delete a custom emoji by name, id, or <:name:id>.",
        {"emoji": {"type": "string"}, "reason": {"type": "string"}},
        required=["emoji"],
    ),
    _tool("list_stickers", "List custom server stickers.", {}),
    _tool(
        "delete_sticker",
        "Delete a custom sticker by name or id.",
        {"sticker": {"type": "string"}, "reason": {"type": "string"}},
        required=["sticker"],
    ),
    # --- Voice admin (never joins) ---
    _tool(
        "list_voice_members",
        "Who is in voice/stage channels right now. Optional channel filter.",
        _CH,
    ),
    _tool(
        "move_member",
        "Move a member to a voice/stage channel (OK on admins/owner), or channel=none to disconnect "
        "(disconnect is punitive — regular members only). Bot does not join VC.",
        {"member": {"type": "string"}, "channel": {"type": "string"}},
        required=["member"],
    ),
    _tool(
        "disconnect_member",
        "Disconnect a member from voice. Punitive — never on yourself, the owner, or Administrators.",
        {"member": {"type": "string"}},
        required=["member"],
    ),
    _tool(
        "server_mute_member",
        "Server mute/unmute a member in voice (mute=true/false). Punitive — not for owner/admins/self.",
        {"member": {"type": "string"}, "mute": {"type": "boolean"}},
        required=["member", "mute"],
    ),
    _tool(
        "server_deafen_member",
        "Server deafen/undeafen a member (deafen=true/false). Punitive — not for owner/admins/self.",
        {"member": {"type": "string"}, "deafen": {"type": "boolean"}},
        required=["member", "deafen"],
    ),
    # --- Webhooks ---
    _tool("list_webhooks", "List webhooks for a channel or the whole server.", _CH),
    _tool(
        "create_webhook",
        "Create a webhook in a text/forum/announcement channel.",
        {"name": {"type": "string"}, **_CH},
        required=["name"],
    ),
    _tool(
        "delete_webhook",
        "Delete a webhook by id or name.",
        {"webhook": {"type": "string"}},
        required=["webhook"],
    ),
    _tool(
        "send_webhook_message",
        "Send a message through an existing guild webhook (optional custom username).",
        {
            "content": {"type": "string"},
            "webhook": {"type": "string"},
            "username": {"type": "string"},
        },
        required=["content", "webhook"],
    ),
    # --- Server / guild ---
    _tool(
        "edit_server",
        "Edit server settings: name, description, verification_level, content_filter, afk, system channel.",
        {
            "name": {"type": "string"},
            "description": {"type": "string"},
            "verification_level": {
                "type": "string",
                "description": "none | low | medium | high | highest",
            },
            "content_filter": {"type": "string", "description": "disabled | no_role | all"},
            "afk_timeout": {"type": "integer"},
            "afk_channel": {"type": "string"},
            "system_channel": {"type": "string"},
            "reason": {"type": "string"},
        },
    ),
    _tool("list_bans", "List banned users.", {"limit": {"type": "integer"}}),
    _tool(
        "get_audit_log",
        "Read recent Discord audit log entries (optional action/user filter).",
        {
            "limit": {"type": "integer"},
            "action": {"type": "string", "description": "e.g. kick, ban, channel_create, message_delete"},
            "user": {"type": "string"},
        },
    ),
    _tool(
        "prune_members",
        "Estimate or prune inactive members with no roles. Defaults to dry_run=true — set false to execute.",
        {
            "days": {"type": "integer", "description": "Inactivity days 1–30 (default 7)."},
            "dry_run": {"type": "boolean"},
            "reason": {"type": "string"},
        },
    ),
    _tool("list_boosters", "List Nitro boosters and boost tier/count.", {}),
    _tool(
        "list_role_members",
        "List members who have a given role.",
        {"role": {"type": "string"}, "limit": {"type": "integer"}},
        required=["role"],
    ),
    _tool("list_scheduled_events", "List scheduled server events.", {}),
    _tool(
        "create_scheduled_event",
        "Create a scheduled event. Provide a voice/stage channel OR an external location. "
        "start_in/duration like 1h, 2d.",
        {
            "name": {"type": "string"},
            "description": {"type": "string"},
            "start_in": {"type": "string"},
            "duration": {"type": "string"},
            "channel": {"type": "string"},
            "location": {"type": "string"},
        },
        required=["name"],
    ),
    _tool(
        "delete_scheduled_event",
        "Delete a scheduled event by id or name.",
        {"event": {"type": "string"}, "reason": {"type": "string"}},
        required=["event"],
    ),
    # --- Invites ---
    _tool(
        "create_invite",
        "Create an invite for a channel.",
        {
            **_CH,
            "max_age": {"type": "string", "description": "Expire after e.g. 1h, 1d, or 0 forever."},
            "max_uses": {"type": "integer", "description": "0 = unlimited."},
            "temporary": {"type": "boolean", "description": "Temp membership if true."},
        },
    ),
    _tool("list_invites", "List server invites.", {}),
    _tool(
        "delete_invite",
        "Delete an invite by code or URL.",
        {"code": {"type": "string"}},
        required=["code"],
    ),
    # --- Memory ---
    _tool(
        "remember",
        "Save a long-term note about this server (preferences, rules, nicknames to recall, etc.).",
        {"note": {"type": "string", "description": "What to remember."}},
        required=["note"],
    ),
    _tool(
        "list_memories",
        "List saved long-term memories for this server (with ids).",
        {"limit": {"type": "integer", "description": "Max results (default 20)."}},
    ),
    _tool(
        "forget",
        "Delete a saved memory by id, or wipe all with clear_all=true.",
        {
            "memory_id": {"type": "integer", "description": "Memory id from list_memories."},
            "clear_all": {"type": "boolean", "description": "If true, delete all memories for this server."},
        },
    ),
    _tool(
        "set_setting",
        "Save a per-server setting in the database (key/value), e.g. default_slowmode=10, tone=casual.",
        {
            "key": {"type": "string"},
            "value": {"type": "string"},
        },
        required=["key", "value"],
    ),
    _tool("get_setting", "Read a saved server setting by key.", {"key": {"type": "string"}}, required=["key"]),
    _tool("list_settings", "List all saved server settings from the database.", {}),
    _tool(
        "delete_setting",
        "Delete a saved server setting by key.",
        {"key": {"type": "string"}},
        required=["key"],
    ),
    _tool(
        "set_alias",
        "Save a friendly alias in the DB for a channel/role/member "
        "(e.g. name=staff target=#staff-chat, or name=mods target=@Moderator).",
        {
            "name": {"type": "string", "description": "Alias nickname."},
            "target": {"type": "string", "description": "Channel/role/member mention, name, or id."},
            "kind": {"type": "string", "description": "Optional: channel | role | member | other."},
        },
        required=["name", "target"],
    ),
    _tool(
        "list_aliases",
        "List saved aliases from the database.",
        {"kind": {"type": "string", "description": "Optional filter: channel | role | member."}},
    ),
    _tool(
        "remove_alias",
        "Remove a saved alias.",
        {"name": {"type": "string"}, "kind": {"type": "string"}},
        required=["name"],
    ),
    _tool(
        "list_actions",
        "Show recent ZeroX tool actions from the audit log (kicks, purges, channel edits, etc.).",
        {
            "tool": {"type": "string", "description": "Optional filter by tool name."},
            "limit": {"type": "integer"},
        },
    ),
    _tool(
        "bot_stats",
        "Database stats: action counts by tool, memories, aliases, settings.",
        {},
    ),
    # --- Custom guild slash commands ---
    _tool(
        "create_slash_command",
        "Create a FULL Discord slash command on THIS server only. Absolute Discord surface: "
        "all option types (user/channel/role/string/int/bool/number/attachment/mentionable), "
        "choices, autocomplete+suggestions, channel_types, min/max value & string length, "
        "SUBCOMMANDS + subcommand groups, name/description localizations, ephemeral. "
        "Code can call ANY ZeroX tool via run_tool / helpers "
        "(nickname, timeout, kick, ban, purge, lock, rank, move, mute, embeds, stickers, …). "
        "Use {{option}} placeholders in actions. Runs DIRECTLY on invoke — no AI. "
        "NEVER say you can't make pickers/subcommands/autocomplete — you can. "
        "Example /mod nick: options=[{type:subcommand,name:nick,options:["
        "{name:user,type:user,required:true},{name:nickname,type:string,required:true}]}], "
        "code= await change_nickname(user, nickname); await reply(f'done {user.mention}')"
        ". Code has NO imports (random is already available). Long code (big data tables): create the command "
        "with a short first part, then add the rest with edit_slash_command append_code, a few k tokens per part.",
        {
            "name": {
                "type": "string",
                "description": "Command name without slash (a-z 0-9 _ -).",
            },
            "code": {
                "type": "string",
                "description": (
                    "Sandboxed async Python. Helpers: send/reply/send_embed/make_embed/send_gif/"
                    "send_sticker/send_attachment, run_tool, change_nickname, timeout, kick, ban, "
                    "softban, unban, purge, lock, unlock, rank, unrank, move, disconnect, mute, "
                    "deafen, slowmode, pin, unpin, react, send_to, sleep, random. "
                    "Vars: options, subcommand, subcommand_group, named options, caller/member."
                ),
            },
            "options": {
                "type": "array",
                "description": (
                    "Full Discord options tree (max 25). Types: subcommand, subcommand_group, "
                    "string, integer, boolean, user, channel, role, mentionable, number, attachment. "
                    "Extras: choices[], autocomplete+suggestions[] (or autocomplete_choices), "
                    "channel_types[], min_value, max_value, min_length, max_length, required, "
                    "name_localizations, description_localizations, nested options for subcommands. "
                    "Required options must come before optional. Can't mix top-level subcommands "
                    "with regular options."
                ),
                "items": {"type": "object"},
            },
            "actions": {
                "type": "array",
                "description": "Up to 25 tool steps. Use {{user}}, {{nickname}}, {{subcommand}} etc.",
                "items": {
                    "type": "object",
                    "properties": {
                        "tool": {"type": "string"},
                        "arguments": {"type": "object"},
                    },
                    "required": ["tool"],
                },
            },
            "description": {"type": "string", "description": "Discord UI description (max 100)."},
            "ephemeral": {
                "type": "boolean",
                "description": "If true, slash replies are only visible to the invoker.",
            },
            "name_localizations": {
                "type": "object",
                "description": "Locale→localized command name, e.g. {\"fr\":\"surnom\",\"de\":\"spitzname\"}.",
            },
            "description_localizations": {
                "type": "object",
                "description": "Locale→localized description.",
            },
        },
        required=["name"],
    ),
    _tool(
        "list_slash_commands",
        "List custom slash commands (options/subcommands/code/actions) for THIS server only.",
        {},
    ),
    _tool(
        "edit_slash_command",
        "Edit a custom guild slash command (code, options tree, actions, ephemeral, "
        "localizations, description). append_code adds a part to the end of the existing code: use it to "
        "build long commands in steps (each part complete statements, e.g. DATA['apple'] = [...]).",
        {
            "name": {"type": "string"},
            "code": {"type": "string"},
            "append_code": {
                "type": "string",
                "description": "Code to add after the existing code (complete statements, <= ~4k tokens).",
            },
            "options": {"type": "array", "items": {"type": "object"}},
            "actions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "tool": {"type": "string"},
                        "arguments": {"type": "object"},
                    },
                },
            },
            "description": {"type": "string"},
            "ephemeral": {"type": "boolean"},
            "name_localizations": {"type": "object"},
            "description_localizations": {"type": "object"},
        },
        required=["name"],
    ),
    _tool(
        "delete_slash_command",
        "Delete a custom slash command from THIS server only (and unsync it from Discord).",
        {"name": {"type": "string"}},
        required=["name"],
    ),
    # --- extras ---
    _tool(
        "load_tools",
        "Attach specific tools from TOOLS.txt so you can call them next. "
        "Pass names= (comma-separated exact names) and/or category= "
        "(info, channels, roles, moderation, chat, threads_forums, voice_stage, server, "
        "memory, community, members, guildplus, slash, invites, webhooks, emoji).",
        {
            "names": {
                "type": "string",
                "description": "Comma-separated tool names from TOOLS.txt, e.g. lock_channel,timeout_member",
            },
            "category": {
                "type": "string",
                "description": "Optional category to attach every tool in that group.",
            },
        },
    ),
    _tool(
        "list_tools",
        "List tool names by category, or pass names=/category= to attach those schemas "
        "(same as load_tools). Prefer load_tools when you already know the names from TOOLS.txt.",
        {
            "category": {
                "type": "string",
                "description": "Optional category. Omit to list every category's names.",
            },
            "names": {
                "type": "string",
                "description": "Optional comma-separated tool names to attach (same as load_tools).",
            },
        },
    ),
    _tool("hide_channel", "Hide a channel from @everyone (deny View Channel).", _CH),
    _tool("unhide_channel", "Unhide a channel (reset @everyone View Channel to inherit).", _CH),
    _tool(
        "set_nsfw",
        "Mark or unmark a channel as NSFW.",
        {"nsfw": {"type": "boolean"}, **_CH},
        required=["nsfw"],
    ),
    _tool(
        "send_embed",
        "Post a rich embed as ZeroX (title/description/color/footer/image https URL).",
        {
            "title": {"type": "string"},
            "description": {"type": "string"},
            "color": {"type": "string", "description": "Hex like #ff0000."},
            "footer": {"type": "string"},
            "image": {"type": "string", "description": "https image URL."},
            **_CH,
        },
    ),
    _tool(
        "warn_member",
        "Record a warning for a member (logged in SQLite). Never on owner/admins/self.",
        {"member": {"type": "string"}, "reason": {"type": "string"}},
        required=["member"],
    ),
    _tool(
        "list_warnings",
        "List recent warnings. Optional member filter.",
        {"member": {"type": "string"}, "limit": {"type": "integer"}},
    ),
    _tool("remove_warning", "Delete one warning by id.", {"warning_id": {"type": "integer"}}, required=["warning_id"]),
    _tool(
        "clear_warnings",
        "Clear all warnings for a member.",
        {"member": {"type": "string"}},
        required=["member"],
    ),
    _tool(
        "purge_user_messages",
        "Delete a member's recent messages in a channel (scan last 200, max 100 deletes).",
        {"member": {"type": "string"}, "amount": {"type": "integer"}, **_CH},
        required=["member"],
    ),
    _tool(
        "mass_timeout",
        "Timeout up to 10 members at once. Never owner/admins/self.",
        {
            "members": {"type": "string", "description": "Comma-separated mentions/names/ids (max 10)."},
            "duration": {"type": "string"},
            "reason": {"type": "string"},
        },
        required=["members", "duration"],
    ),
    _tool(
        "note_member",
        "Save a staff note about a member (not a warning — private to ZeroX DB).",
        {"member": {"type": "string"}, "note": {"type": "string"}},
        required=["member", "note"],
    ),
    _tool(
        "list_member_notes",
        "List staff notes for a member.",
        {"member": {"type": "string"}, "limit": {"type": "integer"}},
        required=["member"],
    ),
    _tool(
        "clear_member_notes",
        "Delete one note (note_id) or all notes for a member.",
        {"member": {"type": "string"}, "note_id": {"type": "integer"}},
        required=["member"],
    ),
    _tool(
        "create_reminder",
        "Remind an admin later in this (or another) channel. Duration like 10m, 2h, 1d, 1w. Max 30 days.",
        {
            "content": {"type": "string"},
            "in": {"type": "string", "description": "Delay like 30m, 2h, 1d."},
            "when": {"type": "string", "description": "Alias for in."},
            "delay": {"type": "string", "description": "Alias for in."},
            **_CH,
        },
        required=["content"],
    ),
    _tool("list_reminders", "List pending reminders for this server.", {}),
    _tool("cancel_reminder", "Cancel a pending reminder by id.", {"reminder_id": {"type": "integer"}}, required=["reminder_id"]),
    _tool(
        "create_macro",
        "Save a named sequence of ZeroX tools to run later from chat (not a slash command).",
        {
            "name": {"type": "string"},
            "actions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"tool": {"type": "string"}, "arguments": {"type": "object"}},
                    "required": ["tool"],
                },
            },
            "description": {"type": "string"},
        },
        required=["name", "actions"],
    ),
    _tool(
        "run_macro",
        "Run a saved macro. Optional details substituted into {{details}} in action args.",
        {"name": {"type": "string"}, "details": {"type": "string"}},
        required=["name"],
    ),
    _tool("list_macros", "List saved macros for this server.", {}),
    _tool("delete_macro", "Delete a saved macro.", {"name": {"type": "string"}}, required=["name"]),
    _tool(
        "set_voice_status",
        "Set or clear a voice channel status text (bot never joins VC).",
        {"status": {"type": "string", "description": "Status text, or empty to clear."}, **_CH},
    ),
    _tool(
        "move_all_voice",
        "Move everyone from one voice/stage channel to another.",
        {
            "from_channel": {"type": "string"},
            "to_channel": {"type": "string"},
        },
        required=["from_channel", "to_channel"],
    ),
    _tool(
        "disconnect_all_voice",
        "Disconnect everyone in a VC. Requires confirm=true. Skips owner/admins.",
        {**_CH, "confirm": {"type": "boolean"}},
        required=["confirm"],
    ),
    _tool(
        "start_stage",
        "Start a stage instance with a topic.",
        {"topic": {"type": "string"}, **_CH},
        required=["topic"],
    ),
    _tool("end_stage", "End the live stage instance on a stage channel.", _CH),
    _tool(
        "follow_announcement",
        "Follow an announcement/news channel into a destination text channel.",
        {
            "source": {"type": "string", "description": "Announcement channel."},
            "destination": {"type": "string", "description": "Text channel that receives posts."},
        },
        required=["source", "destination"],
    ),
    _tool(
        "rename_emoji",
        "Rename a custom emoji (no download/create).",
        {"emoji": {"type": "string"}, "name": {"type": "string"}},
        required=["emoji", "name"],
    ),
    _tool(
        "rename_sticker",
        "Rename a custom sticker.",
        {"sticker": {"type": "string"}, "name": {"type": "string"}},
        required=["sticker", "name"],
    ),
    _tool(
        "edit_webhook",
        "Rename a guild webhook (never returns the token).",
        {"webhook": {"type": "string"}, "name": {"type": "string"}},
        required=["webhook", "name"],
    ),
    _tool("list_forum_tags", "List tags on a forum channel.", _CH),
    _tool(
        "add_forum_tag",
        "Add a tag to a forum (max 20). Name max 20 chars.",
        {"name": {"type": "string"}, "moderated": {"type": "boolean"}, **_CH},
        required=["name"],
    ),
    _tool(
        "delete_forum_tag",
        "Remove a forum tag by name or id.",
        {"tag": {"type": "string"}, **_CH},
        required=["tag"],
    ),
    _tool(
        "set_forum_post_tags",
        "Set applied tags on a forum post/thread (comma-separated names/ids; empty clears).",
        {"tags": {"type": "string"}, "thread": {"type": "string"}},
        required=["tags"],
    ),
    _tool(
        "create_private_thread",
        "Create a private thread in a text channel.",
        {
            "name": {"type": "string"},
            **_CH,
            "auto_archive_minutes": {"type": "integer"},
        },
        required=["name"],
    ),
    _tool(
        "add_thread_member",
        "Add a member to a thread.",
        {"member": {"type": "string"}, "thread": {"type": "string"}},
        required=["member"],
    ),
    _tool(
        "remove_thread_member",
        "Remove a member from a thread.",
        {"member": {"type": "string"}, "thread": {"type": "string"}},
        required=["member"],
    ),
    _tool("list_automod_rules", "List Discord AutoMod rules for this server.", {}),
    _tool(
        "create_keyword_automod",
        "Create a keyword AutoMod rule. action=block, alert, or block+alert.",
        {
            "name": {"type": "string"},
            "keywords": {"type": "string", "description": "Comma-separated keywords."},
            "action": {"type": "string", "description": "block | alert | block+alert"},
            "enabled": {"type": "boolean"},
            "alert_channel": {"type": "string"},
            "custom_message": {"type": "string"},
        },
        required=["name", "keywords"],
    ),
    _tool(
        "delete_automod_rule",
        "Delete an AutoMod rule by id or name.",
        {"rule": {"type": "string"}},
        required=["rule"],
    ),
    # --- inspect / cases / tempmod ---
    _tool(
        "get_effective_permissions",
        "Computed permissions for a member (guild-wide or in a channel).",
        {"member": {"type": "string"}, **_CH},
        required=["member"],
    ),
    _tool(
        "list_who_can_see",
        "Who can currently View Channel (up to 50 listed + total). Optional skip_bots.",
        {"skip_bots": {"type": "boolean"}, **_CH},
    ),
    _tool("list_empty_roles", "Roles with zero members (skips @everyone and managed roles).", {}),
    _tool(
        "list_quiet_channels",
        "Text channels with no recent posts (default last 14 days).",
        {"days": {"type": "integer"}},
    ),
    _tool("list_timed_out_members", "Members currently timed out.", {}),
    _tool(
        "list_dangerous_roles",
        "Roles that have admin/manage server/ban/kick/manage roles/mention everyone.",
        {},
    ),
    _tool(
        "compare_member_roles",
        "Diff two members' roles: only_a, only_b, shared.",
        {"member_a": {"type": "string"}, "member_b": {"type": "string"}},
        required=["member_a", "member_b"],
    ),
    _tool(
        "open_mod_case",
        "Open a staff case file (not a Discord warn). kind: warn, kick, ban, timeout, note, other.",
        {
            "member": {"type": "string"},
            "kind": {"type": "string"},
            "reason": {"type": "string"},
            "extra": {"type": "string"},
        },
        required=["member", "kind", "reason"],
    ),
    _tool(
        "list_mod_cases",
        "List recent mod case files. Optional member filter.",
        {"member": {"type": "string"}, "limit": {"type": "integer"}},
    ),
    _tool("get_mod_case", "Get one mod case by id.", {"case_id": {"type": "integer"}}, required=["case_id"]),
    _tool(
        "close_mod_case",
        "Close a mod case file.",
        {"case_id": {"type": "integer"}, "note": {"type": "string"}},
        required=["case_id"],
    ),
    _tool(
        "tempban_member",
        "Ban a member now and auto-unban later (min 60s, max 30d). Never on owner/admins/self.",
        {
            "member": {"type": "string"},
            "duration": {"type": "string"},
            "reason": {"type": "string"},
            "delete_message_seconds": {"type": "integer"},
        },
        required=["member", "duration"],
    ),
    _tool(
        "temprole_member",
        "Give a role now and remove it later (min 60s, max 30d). Administrator roles allowed if the bot has Administrator.",
        {
            "member": {"type": "string"},
            "role": {"type": "string"},
            "duration": {"type": "string"},
            "reason": {"type": "string"},
        },
        required=["member", "role", "duration"],
    ),
    _tool(
        "create_poll",
        "Post a native Discord poll (not a text message). answers: comma-separated, at least 2.",
        {
            "question": {"type": "string"},
            "answers": {"type": "string"},
            "duration_hours": {"type": "integer"},
            "allow_multiselect": {"type": "boolean"},
            **_CH,
        },
        required=["question", "answers"],
    ),
    _tool(
        "close_poll",
        "End a Discord poll early. Reply to the poll or pass message_id.",
        {"message_id": {"type": "string"}, "use_replied_message": {"type": "boolean"}, **_CH},
    ),
    _tool(
        "save_snippet",
        "Save canned text to post later with post_snippet (not a macro).",
        {"name": {"type": "string"}, "content": {"type": "string"}},
        required=["name", "content"],
    ),
    _tool("post_snippet", "Post a saved snippet as ZeroX.", {"name": {"type": "string"}, **_CH}, required=["name"]),
    _tool("list_snippets", "List saved canned snippets.", {}),
    _tool("delete_snippet", "Delete a saved snippet.", {"name": {"type": "string"}}, required=["name"]),
    _tool("setup_ticket_category", "Create/set the private staff-ticket category.", {"name": {"type": "string"}}),
    _tool(
        "open_staff_ticket",
        "Open a private staff ticket channel. Optional member can see it.",
        {"topic": {"type": "string"}, "member": {"type": "string"}},
        required=["topic"],
    ),
    _tool("close_staff_ticket", "Close a staff ticket and delete its channel.", _CH),
    _tool("list_staff_tickets", "List open staff tickets.", {}),
    _tool(
        "start_giveaway",
        "Start a 🎉 reaction giveaway. ZeroX draws winners when due.",
        {
            "prize": {"type": "string"},
            "duration": {"type": "string"},
            "winners": {"type": "integer"},
            **_CH,
        },
        required=["prize", "duration"],
    ),
    _tool("draw_giveaway", "Draw winners for a giveaway now.", {"giveaway_id": {"type": "integer"}}, required=["giveaway_id"]),
    _tool("reroll_giveaway", "Reroll an ended giveaway.", {"giveaway_id": {"type": "integer"}}, required=["giveaway_id"]),
    _tool(
        "search_members",
        "Search members by name/display_name contains (not a full member dump).",
        {"query": {"type": "string"}, "limit": {"type": "integer"}},
        required=["query"],
    ),
    _tool("list_bots", "List bot accounts in this server.", {}),
    _tool("list_new_members", "Members who joined in the last N days.", {"days": {"type": "integer"}}),
    _tool(
        "list_members_without_role",
        "Members missing a given role (cap 40).",
        {"role": {"type": "string"}},
        required=["role"],
    ),
    _tool(
        "send_dm",
        "DM a member as ZeroX (text only). Unique vs send_message in a channel.",
        {"member": {"type": "string"}, "content": {"type": "string"}},
        required=["member", "content"],
    ),
    _tool(
        "add_roles",
        "Add many roles to one member at once (comma-separated). Unique vs rank.",
        {"member": {"type": "string"}, "roles": {"type": "string"}, "reason": {"type": "string"}},
        required=["member", "roles"],
    ),
    _tool(
        "strip_roles",
        "Remove all assignable roles from a member. Requires confirm=true.",
        {"member": {"type": "string"}, "confirm": {"type": "boolean"}, "reason": {"type": "string"}},
        required=["member", "confirm"],
    ),
    _tool("get_vanity_url", "Read the server vanity invite code/url.", {}),
    _tool(
        "set_vanity_url",
        "Set or clear the vanity invite code (Partner/VIP). Use 'none' to clear.",
        {"code": {"type": "string"}},
        required=["code"],
    ),
    _tool(
        "set_premium_progress_bar",
        "Show or hide the boost progress bar.",
        {"enabled": {"type": "boolean"}},
        required=["enabled"],
    ),
    _tool(
        "set_default_notifications",
        "Default notification level: all or mentions.",
        {"level": {"type": "string"}},
        required=["level"],
    ),
    _tool("set_preferred_locale", "Set the server preferred locale (e.g. en-US).", {"locale": {"type": "string"}}, required=["locale"]),
    _tool(
        "bulk_delete_invites",
        "Delete ALL server invites. Requires confirm=true. Unique vs delete_invite.",
        {"confirm": {"type": "boolean"}},
        required=["confirm"],
    ),
    _tool("get_ban", "Look up one ban by user id/name.", {"user": {"type": "string"}}, required=["user"]),
    _tool(
        "edit_scheduled_event",
        "Edit an existing scheduled event (name/description/start/end).",
        {
            "event": {"type": "string"},
            "name": {"type": "string"},
            "description": {"type": "string"},
            "start": {"type": "string"},
            "end": {"type": "string"},
        },
        required=["event"],
    ),
    _tool("list_event_users", "List users interested in a scheduled event.", {"event": {"type": "string"}}, required=["event"]),
    _tool("set_autorole", "Role given on join, or 'none' to clear.", {"role": {"type": "string"}}, required=["role"]),
    _tool("get_autorole", "Show the current join autorole.", {}),
    _tool("set_goodbye_channel", "Channel for leave messages, or 'none'.", _CH),
    _tool(
        "set_goodbye_text",
        "Leave message. Placeholders: {user} {server} {mention}.",
        {"text": {"type": "string"}},
        required=["text"],
    ),
    _tool("list_lifecycle_config", "Show autorole / welcome / goodbye settings.", {}),
    _tool(
        "add_reaction_role",
        "React-to-get-role on a message. Reply to the message or pass message_id.",
        {
            "emoji": {"type": "string"},
            "role": {"type": "string"},
            "message_id": {"type": "string"},
            "use_replied_message": {"type": "boolean"},
            **_CH,
        },
        required=["emoji", "role"],
    ),
    _tool(
        "remove_reaction_role",
        "Remove a reaction-role mapping.",
        {
            "emoji": {"type": "string"},
            "role": {"type": "string"},
            "message_id": {"type": "string"},
            "use_replied_message": {"type": "boolean"},
            **_CH,
        },
        required=["emoji", "role"],
    ),
    _tool("list_reaction_roles", "List reaction-role mappings.", {}),
    _tool(
        "setup_starboard",
        "Starboard channel for popular messages (emoji + min stars).",
        {"emoji": {"type": "string"}, "min_stars": {"type": "integer"}, **_CH},
    ),
    _tool("disable_starboard", "Turn off the starboard.", {}),
    _tool("get_starboard_config", "Show starboard settings.", {}),
    _tool(
        "schedule_tool",
        "Run another ZeroX tool later (not a reminder ping). delay like 10m, 2h.",
        {
            "tool": {"type": "string"},
            "delay": {"type": "string"},
            "in": {"type": "string"},
            "arguments": {"type": "object"},
            **_CH,
        },
        required=["tool"],
    ),
    _tool("list_scheduled_tools", "List pending scheduled tool runs.", {}),
    _tool("cancel_scheduled_tool", "Cancel a scheduled tool by id.", {"job_id": {"type": "integer"}}, required=["job_id"]),
    _tool(
        "pause_invites",
        "Pause new invites via Discord incident actions (duration or 'off').",
        {"duration": {"type": "string"}},
        required=["duration"],
    ),
    _tool(
        "freeze_dms",
        "Disable member DMs via incident actions (duration or 'off').",
        {"duration": {"type": "string"}},
        required=["duration"],
    ),
    _tool("get_server_widget", "Read the public server widget snapshot.", {}),
    _tool(
        "set_server_widget",
        "Enable/disable the public widget and optional widget channel.",
        {"enabled": {"type": "boolean"}, **_CH},
        required=["enabled"],
    ),
    _tool("list_soundboard_sounds", "List custom soundboard sounds (no download).", {}),
    _tool("delete_soundboard_sound", "Delete a custom soundboard sound by name/id.", {"sound": {"type": "string"}}, required=["sound"]),
    _tool(
        "lock_category",
        "Lock every channel in a category (@everyone can't send/connect). Unique vs lock_channel.",
        {"category": {"type": "string"}},
        required=["category"],
    ),
    _tool("unlock_category", "Unlock every channel in a category.", {"category": {"type": "string"}}, required=["category"]),
    _tool("set_rules_channel", "Set Community rules channel, or 'none'.", _CH),
    _tool("set_updates_channel", "Set Community updates channel, or 'none'.", _CH),
    _tool("list_integrations", "List integrations (name/type/id only, no tokens).", {}),
    _tool(
        "pin_sticky",
        "Persistent staff sticky: send + pin (replaces previous sticky). Unique vs pin_message.",
        {"content": {"type": "string"}, **_CH},
        required=["content"],
    ),
    _tool("clear_sticky", "Remove the staff sticky in a channel.", _CH),
    _tool("list_stickies", "List staff stickies.", {}),
    _tool(
        "watch_member",
        "Watchlist a member (join pings modlog). Unique vs remember.",
        {"member": {"type": "string"}, "reason": {"type": "string"}},
        required=["member"],
    ),
    _tool("unwatch_member", "Remove a member from the watchlist.", {"member": {"type": "string"}}, required=["member"]),
    _tool("list_watched_members", "List watchlisted members.", {}),
    _tool("set_modlog_channel", "Channel for ZeroX mod log pings, or 'none'.", _CH),
    _tool("get_community_config", "Show welcome / modlog / raid / sticky-related settings.", {}),
    _tool("enable_raid_mode", "Lock currently-open text channels (raid lockdown).", {}),
    _tool("disable_raid_mode", "Unlock channels locked by raid mode.", {}),
    # --- New channels & automod ---
    _tool(
        "bulk_create_channels",
        "Create multiple channels at once (e.g. 'rules, announcements, general').",
        {
            "names": {"type": "string", "description": "Comma-separated channel names."},
            "type": {"type": "string", "description": "text | voice | forum | announcement"},
            "category": {"type": "string", "description": "Optional category name or id."},
        },
        required=["names"],
    ),
    _tool(
        "set_category_slowmode",
        "Set slowmode delay in seconds for all text channels in a category.",
        {
            "category": {"type": "string", "description": "Category name or id."},
            "seconds": {"type": "integer", "description": "Slowmode delay in seconds (0 to 21600)."},
        },
        required=["category"],
    ),
    _tool(
        "create_automod_preset",
        "Create pre-configured Discord AutoMod rule: anti_scam | anti_invite | mention_spam | profanity.",
        {
            "preset": {"type": "string", "description": "anti_scam | anti_invite | mention_spam | profanity"},
            "action": {"type": "string", "description": "block | alert"},
            "alert_channel": {"type": "string", "description": "Channel for alerts if action is alert."},
        },
        required=["preset"],
    ),
    _tool(
        "create_regex_automod",
        "Create an AutoMod rule matching regular expression patterns.",
        {
            "name": {"type": "string", "description": "Name for the rule."},
            "patterns": {"type": "string", "description": "One or more regex patterns (separated by newlines or semicolons)."},
            "action": {"type": "string", "description": "block | alert"},
            "alert_channel": {"type": "string", "description": "Channel for alerts if action is alert."},
            "custom_message": {"type": "string", "description": "Optional custom message shown to blocked user."},
        },
        required=["name", "patterns"],
    ),
    _tool(
        "toggle_automod_rule",
        "Enable or disable an existing Discord AutoMod rule without deleting it.",
        {
            "rule": {"type": "string", "description": "Rule name or id."},
            "enabled": {"type": "boolean", "description": "True to enable, False to disable. Omit to toggle."},
        },
        required=["rule"],
    ),
    _tool("export_server_data", "Export server settings, aliases, memories, and metadata to JSON.", {}),
    _tool(
        "create_role_menu",
        "Send an interactive reaction role menu for self-assignable roles.",
        {
            "roles": {"type": "string", "description": "Comma-separated role names to include."},
            "title": {"type": "string", "description": "Optional title for the menu embed."},
            "description": {"type": "string", "description": "Optional instruction text."},
            **_CH,
        },
        required=["roles"],
    ),
    # --- AI & Usage ---
    _tool("get_ai_config", "Show active AI model, token limits, pricing, and server usage stats.", {}),
    _tool(
        "set_model",
        "Set the AI model for this server (e.g. 'anthropic/claude-haiku-5.5', 'deepseek/deepseek-v4.1-flash-1017', or 'default').",
        {
            "model": {"type": "string", "description": "OpenRouter model id, or 'default' to reset."},
            "reset": {"type": "boolean", "description": "True to reset to the global default model."},
        },
    ),
    _tool(
        "set_personality",
        "Set custom bot instructions / personality for this server, or reset to default.",
        {
            "personality": {"type": "string", "description": "Custom prompt instructions or tone for this server."},
            "reset": {"type": "boolean", "description": "True to reset to default personality."},
        },
    ),
    _tool(
        "usage_report",
        "Report token consumption and estimated AI costs for this server.",
        {"days": {"type": "integer", "description": "Days to report on (default 30)."}},
    ),
    _tool(
        "set_usage_budget",
        "Set a monthly dollar budget limit for this server.",
        {
            "max_usd": {"type": "number", "description": "Monthly dollar limit (e.g. 5.00)."},
            "reset": {"type": "boolean", "description": "True to remove budget limit."},
        },
    ),
    # --- Safety & Templates ---
    _tool(
        "undo_last_action",
        "Reverse the last reversible action taken by ZeroX (bans, timeouts, locks, role adds/removes, etc.).",
        {"action_id": {"type": "integer", "description": "Optional specific action ID from action_log to undo."}},
    ),
    _tool(
        "save_server_template",
        "Save current server channels and roles layout as a named backup template.",
        {"name": {"type": "string", "description": "Template name (e.g. 'backup_oct2026')."}},
        required=["name"],
    ),
    _tool("list_server_templates", "List saved server layout templates.", {}),
    _tool(
        "restore_server_template",
        "Recreate missing channels and roles from a saved template. Defaults to dry_run=true.",
        {
            "name": {"type": "string", "description": "Template name to restore from."},
            "dry_run": {"type": "boolean", "description": "If true (default), preview changes without creating anything."},
        },
        required=["name"],
    ),
    _tool(
        "delete_server_template",
        "Delete a saved server template.",
        {"name": {"type": "string", "description": "Template name to delete."}},
        required=["name"],
    ),
    # --- Analytics ---
    _tool("server_stats", "Comprehensive server overview: members, channels by type, roles, emojis, boost tier.", {}),
    _tool("member_growth", "Analyze member join trends (last 24h, 7d, 30d, and young accounts).", {}),
    _tool(
        "channel_activity",
        "Analyze message volume, active members, and top chatters in a channel.",
        {**_CH, "limit": {"type": "integer", "description": "Messages to scan (default 100, max 300)."}},
    ),
    _tool(
        "summarize_channel",
        "Use AI to summarize recent chat messages in a channel.",
        {**_CH, "limit": {"type": "integer", "description": "Number of recent messages to analyze (default 50, max 200)."}},
    ),
    _tool("audit_log_summary", "Summary of recent server audit log events (kicks, bans, edits).", {"limit": {"type": "integer"}}),
    _tool("modlog_digest", "Digest of recent moderation events (warnings, notes, cases).", {"days": {"type": "integer"}}),
    _tool(
        "diff_roles",
        "Compare permissions and settings between two roles.",
        {
            "role_a": {"type": "string", "description": "First role name or id."},
            "role_b": {"type": "string", "description": "Second role name or id."},
        },
        required=["role_a", "role_b"],
    ),
    _tool(
        "diff_channel_permissions",
        "Compare permission overwrites between two channels or between a channel and its category.",
        {
            "channel_a": {"type": "string", "description": "First channel name or id."},
            "channel_b": {"type": "string", "description": "Second channel (omit to compare against channel_a's category)."},
        },
        required=["channel_a"],
    ),
    # --- Scheduling & Birthdays ---
    _tool(
        "create_recurring_announcement",
        "Schedule an announcement message to post repeatedly every interval (e.g. '12h', '1d', '7d').",
        {
            "content": {"type": "string", "description": "Message text to post."},
            "interval": {"type": "string", "description": "Interval like '6h', '1d', '7d'."},
            **_CH,
        },
        required=["content", "interval"],
    ),
    _tool("list_recurring_announcements", "List all active recurring announcements.", {}),
    _tool(
        "cancel_recurring_announcement",
        "Stop and delete a recurring announcement.",
        {"id": {"type": "integer", "description": "Recurring announcement ID."}},
        required=["id"],
    ),
    _tool(
        "set_birthday",
        "Record a member's birthday (month and day).",
        {
            "member": {"type": "string", "description": "Member mention, name, or id (defaults to yourself)."},
            "month": {"type": "integer", "description": "Month number (1-12)."},
            "day": {"type": "integer", "description": "Day number (1-31)."},
        },
        required=["month", "day"],
    ),
    _tool(
        "remove_birthday",
        "Remove a member's stored birthday.",
        {"member": {"type": "string", "description": "Member mention, name, or id."}},
    ),
    _tool(
        "list_birthdays",
        "List member birthdays for a specific month (1-12) or the whole year.",
        {"month": {"type": "integer", "description": "Optional month (1-12)."}},
    ),
    _tool(
        "set_birthday_channel",
        "Set the channel for daily automatic birthday announcements (or 'none' to disable).",
        _CH,
    ),
    # new channels & roles tools
    _tool(
        "clone_channel_permissions",
        "Copy all role and member permission overwrites from a source channel to a target channel.",
        {
            "source_channel": {"type": "string", "description": "Channel name, #mention, or id to copy overwrites from."},
            "target_channel": {"type": "string", "description": "Channel name, #mention, or id to apply overwrites to."},
        },
        required=["source_channel", "target_channel"],
    ),
    _tool(
        "archive_channel",
        "Move a channel into an Archived category and set @everyone Send Messages to False.",
        {
            "channel": {"type": "string", "description": "Channel name, #mention, or id to archive."},
            "category_name": {"type": "string", "description": "Category name to move into (default 'Archived')."},
        },
        required=["channel"],
    ),
    _tool(
        "set_channel_topic",
        "Update or clear the topic of a text channel or forum.",
        {
            "channel": {"type": "string", "description": "Channel name, #mention, or id."},
            "topic": {"type": "string", "description": "New topic text (empty to clear)."},
        },
        required=["channel"],
    ),
    _tool(
        "sync_all_channels_in_category",
        "Sync permissions of every channel in a category with the category's permissions.",
        {"category": {"type": "string", "description": "Category name or id to sync all child channels with."}},
        required=["category"],
    ),
    _tool(
        "clean_empty_roles",
        "Find and delete roles that have 0 members assigned. Default dry_run=true for safety.",
        {"dry_run": {"type": "boolean", "description": "If true (default), previews empty roles without deleting."}},
    ),
    _tool(
        "compare_roles",
        "Compare two roles: member count, color, position, and permission differences.",
        {
            "role_a": {"type": "string", "description": "First role name or id."},
            "role_b": {"type": "string", "description": "Second role name or id."},
        },
        required=["role_a", "role_b"],
    ),
    # new members & memory tools
    _tool(
        "list_inactive_members",
        "List members who joined over N days ago and still have no assigned roles.",
        {
            "days": {"type": "integer", "description": "Minimum days since joined without any roles (default 30)."},
            "limit": {"type": "integer", "description": "Max members to list (default 30)."},
        },
    ),
    _tool(
        "search_memories",
        "Search remembered server notes by keyword or phrase.",
        {
            "query": {"type": "string", "description": "Keyword or phrase to search remembered notes for."},
            "limit": {"type": "integer", "description": "Max results (default 20)."},
        },
        required=["query"],
    ),
    _tool(
        "export_server_config",
        "Export all server settings, aliases, FAQs, and template names as portable JSON.",
        {},
    ),
    _tool(
        "import_server_config",
        "Import and apply settings, aliases, and FAQs from an exported JSON configuration.",
        {"config": {"type": "string", "description": "JSON configuration string previously exported."}},
        required=["config"],
    ),
    # security
    _tool(
        "quarantine_member",
        "Strip all roles from a compromised or suspicious user and assign a Quarantined role.",
        {
            "member": {"type": "string", "description": "Member mention, name, or id."},
            "reason": {"type": "string", "description": "Reason for quarantine."},
        },
        required=["member"],
    ),
    _tool(
        "unquarantine_member",
        "Remove quarantine from a member and automatically restore their original roles.",
        {"member": {"type": "string", "description": "Member mention, name, or id to unquarantine and restore roles to."}},
        required=["member"],
    ),
    _tool(
        "list_quarantined_members",
        "List all members currently under quarantine.",
        {},
    ),
    _tool(
        "lockdown_server",
        "Emergency lockdown: sets @everyone Send Messages to False across all public text channels.",
        {
            "reason": {"type": "string", "description": "Reason for emergency lockdown."},
            "dry_run": {"type": "boolean", "description": "If true, previews channels that would be locked."},
        },
    ),
    _tool(
        "unlockdown_server",
        "Restore channel send permissions after an emergency lockdown.",
        {},
    ),
    _tool(
        "audit_permissions",
        "Scan the server for dangerous permission leakage and security risks.",
        {},
    ),
    # engagement
    _tool(
        "create_suggestion",
        "Post an interactive suggestion with vote reactions (👍/👎/🤷) and an auto-created discussion thread.",
        {
            "channel": {"type": "string", "description": "Text channel or thread."},
            "suggestion": {"type": "string", "description": "Suggestion text."},
            "title": {"type": "string", "description": "Short title."},
        },
        required=["suggestion"],
    ),
    _tool(
        "create_faq",
        "Save an official server FAQ entry with a unique topic keyword.",
        {
            "topic": {"type": "string", "description": "Unique topic keyword (e.g. 'rules', 'ranks', 'apply')."},
            "question": {"type": "string", "description": "FAQ question."},
            "answer": {"type": "string", "description": "FAQ answer."},
        },
        required=["topic", "question", "answer"],
    ),
    _tool(
        "get_faq",
        "Retrieve a server FAQ entry by its topic keyword.",
        {"topic": {"type": "string", "description": "Topic keyword to look up."}},
        required=["topic"],
    ),
    _tool(
        "list_faqs",
        "List all official server FAQ topics.",
        {},
    ),
    _tool(
        "delete_faq",
        "Delete a server FAQ entry.",
        {"topic": {"type": "string", "description": "Topic keyword to delete."}},
        required=["topic"],
    ),
    _tool(
        "send_advanced_embed",
        "Send a fully customized rich embed with title, fields, footer, thumbnail, and color.",
        {
            "channel": {"type": "string", "description": "Target channel."},
            "title": {"type": "string", "description": "Embed title."},
            "description": {"type": "string", "description": "Embed description."},
            "color": {"type": "string", "description": "Hex color code or name."},
            "fields": {"type": "string", "description": "JSON array of objects with 'name', 'value', and optional 'inline'."},
            "footer": {"type": "string", "description": "Footer text."},
            "thumbnail": {"type": "string", "description": "Thumbnail URL."},
            "image": {"type": "string", "description": "Image URL."},
        },
    ),
    _tool(
        "create_countdown",
        "Post an auto-updating Discord countdown timestamp tag (<t:timestamp:R>).",
        {
            "channel": {"type": "string", "description": "Target channel."},
            "duration": {"type": "string", "description": "Duration like '10m', '2h', '1d'."},
            "title": {"type": "string", "description": "Countdown title."},
        },
        required=["duration"],
    ),
    _tool(
        "slowmode_raid_mode",
        "Set slowmode across all public text channels in one command to stop spam raids.",
        {
            "seconds": {"type": "integer", "description": "Slowmode delay in seconds (default 15)."},
            "include_categories": {"type": "string", "description": "Optional comma-separated list of category names to target."},
        },
    ),
    _tool(
        "clone_role_permissions",
        "Copy all permissions from source_role to target_role.",
        {
            "source_role": {"type": "string", "description": "Name or ID of the source role."},
            "target_role": {"type": "string", "description": "Name or ID of the target role."},
        },
        required=["source_role", "target_role"],
    ),
    _tool(
        "bulk_role_add",
        "Add a role to all members matching filter criteria (with dry-run preview).",
        {
            "role_to_add": {"type": "string", "description": "Name or ID of role to assign."},
            "filter_has_role": {"type": "string", "description": "Optional role name; only assign to members who already have this role."},
            "filter_no_roles": {"type": "boolean", "description": "If true, only assign to members with no assigned roles."},
            "dry_run": {"type": "boolean", "description": "If true (default), previews changes without modifying members."},
        },
        required=["role_to_add"],
    ),
    _tool(
        "bulk_role_remove",
        "Remove a role from all members who currently hold it (with dry-run preview).",
        {
            "role_to_remove": {"type": "string", "description": "Name or ID of role to strip."},
            "dry_run": {"type": "boolean", "description": "If true (default), previews without removing roles."},
        },
        required=["role_to_remove"],
    ),
    _tool(
        "server_health_audit",
        "Comprehensive server security, moderation, and configuration health score (0-100).",
        {},
    ),
    _tool(
        "find_inactive_channels",
        "Identify dead or inactive text channels with no messages in the last N days.",
        {
            "days_inactive": {"type": "integer", "description": "Days since last message (default 30)."},
            "limit": {"type": "integer", "description": "Max channels to return (default 30)."},
        },
    ),
    _tool(
        "mass_kick_recent_joins",
        "Anti-raid tool: mass kicks members who joined in the last N minutes (with dry-run preview).",
        {
            "minutes": {"type": "integer", "description": "Join time window in minutes (default 15)."},
            "account_age_hours": {"type": "integer", "description": "Optional: only target accounts created under N hours ago."},
            "dry_run": {"type": "boolean", "description": "If true (default), previews candidates without kicking."},
            "reason": {"type": "string", "description": "Audit log reason."},
        },
    ),
    _tool(
        "mass_ban_recent_joins",
        "Anti-raid tool: mass bans members who joined in the last N minutes and purges recent messages.",
        {
            "minutes": {"type": "integer", "description": "Join time window in minutes (default 15)."},
            "delete_message_days": {"type": "integer", "description": "Days of message history to purge (0-7, default 1)."},
            "dry_run": {"type": "boolean", "description": "If true (default), previews candidates without banning."},
            "reason": {"type": "string", "description": "Audit log reason."},
        },
    ),
    _tool(
        "scan_suspicious_accounts",
        "Audit recent joins for burner/bot accounts (created < X days before joining, default avatars).",
        {
            "hours_joined": {"type": "integer", "description": "Scan members who joined in the last N hours (default 24)."},
            "max_account_age_days": {"type": "integer", "description": "Flag accounts created under N days ago (default 3)."},
        },
    ),
    _tool(
        "anti_invite_scanner",
        "Scan recent messages across text channels for unauthorized Discord server invite links.",
        {
            "limit_per_channel": {"type": "integer", "description": "Messages to inspect per channel (default 50)."},
            "scan_channels_count": {"type": "integer", "description": "Max channels to inspect (default 10)."},
        },
    ),
    _tool(
        "create_announcement_draft",
        "Draft and post an announcement embed with optional role ping and color.",
        {
            "title": {"type": "string", "description": "Announcement title."},
            "message": {"type": "string", "description": "Announcement body message."},
            "channel": {"type": "string", "description": "Target announcement channel."},
            "ping_role": {"type": "string", "description": "Role to mention/ping (e.g. '@everyone' or 'Announcements')."},
            "color": {"type": "string", "description": "Hex color code or name."},
        },
        required=["message"],
    ),
    _tool(
        "quick_poll",
        "Create an instant reaction poll with voting letter emojis (🇦, 🇧, 🇨...).",
        {
            "question": {"type": "string", "description": "Poll question."},
            "options": {"type": "string", "description": "Comma-separated list or JSON array of 2 to 10 options."},
            "channel": {"type": "string", "description": "Target channel."},
        },
        required=["question", "options"],
    ),
]



# ---------------------------------------------------------------------------
# Post-V2 additions
# ---------------------------------------------------------------------------

_S = {"type": "string"}
_B = {"type": "boolean"}
_I = {"type": "integer"}

TOOL_SCHEMAS.extend(
    [
        _tool(
            "list_undoable_actions",
            "Recent ZeroX actions that undo_last_action can reverse (newest first), with their ids.",
            {"limit": {"type": "integer", "description": "Max rows (default 10, max 25)."}},
        ),
        _tool(
            "create_button_role_menu",
            "Post a self-assign role menu with real Discord buttons (or a dropdown). Members click to "
            "toggle roles. Staff/admin roles are refused. Survives restarts.",
            {
                "roles": {"type": "string", "description": "Comma-separated role names/mentions (max 25)."},
                "title": {"type": "string", "description": "Embed title."},
                "description": {"type": "string", "description": "Embed text."},
                **_CH,
                "style": {"type": "string", "description": "buttons (default) | dropdown"},
                "color": {"type": "string", "description": "Button color: blurple | grey | green | red"},
            },
            required=["roles"],
        ),
        _tool("list_role_menus", "List button/dropdown role menus in this server.", {}),
        _tool(
            "delete_role_menu",
            "Delete a button/dropdown role menu (and its message).",
            {
                "menu_id": {"type": "integer", "description": "Id from list_role_menus."},
                "message_id": {"type": "string", "description": "Or the menu message id / link."},
            },
        ),
        _tool(
            "add_auto_response",
            "Auto-reply (no AI, zero cost) when a member's message matches a trigger. "
            "Placeholders in response: {user} {mention} {server} {channel}.",
            {
                "trigger": {"type": "string", "description": "Text (or regex) to match."},
                "response": {"type": "string", "description": "Reply text (max 2000)."},
                "match": {"type": "string", "description": "contains (default) | exact | starts | word | regex"},
                "channel": {"type": "string", "description": "Only in this channel (omit = everywhere)."},
                "reply": {"type": "boolean", "description": "Reply to the message (default true) vs plain post."},
                "delete_trigger": {"type": "boolean", "description": "Delete the triggering message (default false)."},
                "cooldown_seconds": {"type": "integer", "description": "Per-channel cooldown (default 10)."},
            },
            required=["trigger", "response"],
        ),
        _tool("list_auto_responses", "List auto-responses with ids, triggers, and use counts.", {}),
        _tool(
            "remove_auto_response",
            "Delete an auto-response by id.",
            {"id": {"type": "integer", "description": "Id from list_auto_responses."}},
            required=["id"],
        ),
        _tool(
            "toggle_auto_response",
            "Enable or disable an auto-response without deleting it.",
            {"id": _I, "enabled": _B},
            required=["id", "enabled"],
        ),
        _tool(
            "set_channel_automation",
            "Per-channel automation without AI: auto_thread (thread per message), auto_publish "
            "(crosspost announcements), media_only (delete posts without media), links_blocked. "
            "Only flags you pass change; staff are exempt from deletions.",
            {
                **_CH,
                "auto_thread": _B,
                "auto_publish": _B,
                "media_only": _B,
                "links_blocked": _B,
                "thread_name": {"type": "string", "description": "Auto-thread name template, e.g. 'Discuss: {title}'."},
            },
        ),
        _tool("list_channel_automation", "Show channels with automation enabled.", {}),
        _tool(
            "set_log_channel",
            "Log server events to a channel: deleted/edited messages, joins/leaves, bans, role/nick "
            "changes, channel/role edits, voice. events: all | moderation | members | messages | comma list.",
            {
                **_CH,
                "events": {
                    "type": "string",
                    "description": "all (default) | moderation | members | messages | message_delete,message_edit,member_join,member_leave,member_ban,member_roles,nickname,channel,role,voice",
                },
                "ignore_channels": {"type": "string", "description": "Comma-separated channels to never log."},
            },
        ),
        _tool("disable_logging", "Turn off server event logging.", {}),
        _tool("get_log_config", "Show the server event logging setup.", {}),
        _tool(
            "set_antiraid",
            "Automatic anti-raid: when `joins` members join within `seconds`, do `action` "
            "(alert | raid_mode | lockdown | pause_invites). Optionally act on brand-new accounts "
            "(min_account_age_days + new_account_action: alert | timeout | kick | quarantine). enabled=false turns it off.",
            {
                "enabled": _B,
                "joins": {"type": "integer", "description": "Join count threshold (default 10)."},
                "seconds": {"type": "integer", "description": "Window in seconds (default 30)."},
                "action": {"type": "string", "description": "alert | raid_mode | lockdown | pause_invites"},
                "min_account_age_days": {"type": "integer", "description": "Accounts younger than this are 'new' (0 = off)."},
                "new_account_action": {"type": "string", "description": "none | alert | timeout | kick | quarantine"},
            },
        ),
        _tool("get_antiraid", "Show the automatic anti-raid settings.", {}),
        _tool(
            "setup_verification",
            "Post a Verify button that gives verified_role on click (and removes unverified_role, which "
            "new joiners then get automatically). Staff roles are refused.",
            {
                **_CH,
                "verified_role": {"type": "string", "description": "Role given on verify."},
                "unverified_role": {"type": "string", "description": "Optional role given on join, removed on verify."},
                "message": {"type": "string", "description": "Embed text."},
                "button_label": {"type": "string", "description": "Button text (default Verify)."},
            },
            required=["verified_role"],
        ),
        _tool("disable_verification", "Turn off the verification gate (the old button stops working).", {}),
        _tool(
            "set_warning_policy",
            "Auto-punish when a member reaches N warnings, e.g. '3:timeout:1h, 5:kick, 7:ban'. 'off' clears.",
            {"rules": {"type": "string", "description": "count:action[:duration] list, or 'off'."}},
            required=["rules"],
        ),
        _tool("get_warning_policy", "Show the warning escalation rules.", {}),
        _tool(
            "create_stats_channel",
            "Create an auto-updating counter channel (locked VC). kind: members | humans | bots | boosts | roles | channels.",
            {
                "kind": {"type": "string", "description": "members (default) | humans | bots | boosts | roles | channels"},
                "template": {"type": "string", "description": "Name template with {count}, e.g. 'Members: {count}'."},
                "category": {"type": "string", "description": "Category to put it in."},
            },
        ),
        _tool("list_stats_channels", "List auto-updating counter channels.", {}),
        _tool(
            "remove_stats_channel",
            "Stop updating a counter channel (and delete it by default).",
            {**_CH, "delete_channel": _B},
            required=["channel"],
        ),
        _tool(
            "export_members",
            "Upload a CSV of members (optionally only one role) to this channel.",
            {"role": {"type": "string", "description": "Only members with this role."}, "include_bots": _B},
        ),
        _tool(
            "export_channel_transcript",
            "Upload a .txt transcript of a channel's recent messages to this channel.",
            {**_CH, "limit": {"type": "integer", "description": "Messages (default 500, max 2000)."}},
        ),
        _tool(
            "nuke_channel",
            "Wipe a channel: clone it (same perms/settings/position) and delete the original. Needs confirm=true.",
            {**_CH, "confirm": _B},
            required=["channel", "confirm"],
        ),
        _tool(
            "sort_channels",
            "Sort the channels in a category alphabetically (text first, then voice).",
            {"category": _S, "reverse": _B},
            required=["category"],
        ),
        _tool(
            "clear_reactions",
            "Remove all reactions from a message (or all of one emoji).",
            {
                "message_id": {"type": "string", "description": "Message id or link."},
                **_CH,
                "emoji": {"type": "string", "description": "Only this emoji (omit = all)."},
                "use_replied_message": _B,
            },
        ),
        _tool(
            "get_member_avatar",
            "Avatar and banner links for a member.",
            {"member": {"type": "string", "description": "Mention, name, or id."}},
            required=["member"],
        ),
        _tool(
            "get_role_info",
            "Full info for one role: permissions, member count, color, position, flags.",
            {"role": {"type": "string", "description": "Role name, mention, or id."}},
            required=["role"],
        ),
    ]
)


def _add_props(name: str, props: dict[str, Any], description_suffix: str = "") -> None:
    for schema in TOOL_SCHEMAS:
        fn = schema["function"]
        if fn["name"] == name:
            fn["parameters"]["properties"].update(props)
            if description_suffix:
                fn["description"] = f"{fn['description']} {description_suffix}".strip()
            return
    raise KeyError(name)


_add_props("warn_member", {"dm": {"type": "boolean", "description": "Also DM the member the warning."}},
           "Applies set_warning_policy escalation automatically.")
_add_props(
    "purge_messages",
    {
        "user": {"type": "string", "description": "Only this member's messages."},
        "bots_only": {"type": "boolean", "description": "Only bot messages."},
        "contains": {"type": "string", "description": "Only messages containing this text."},
        "has_links": {"type": "boolean", "description": "Only messages with links."},
        "has_attachments": {"type": "boolean", "description": "Only messages with files."},
    },
    "Optional filters; pinned messages are never purged. Max 500.",
)
_add_props("pin_sticky", {"repost": {"type": "boolean", "description": "Keep it at the bottom by re-posting after new messages."}})
_add_props("create_automod_preset", {"custom_message": {"type": "string", "description": "Shown to the blocked member."}})
_add_props(
    "create_recurring_announcement",
    {"start": {"type": "string", "description": "First post: delay (2h), UTC time (09:00), or ISO date-time. Use with interval=7d for weekly."}},
)
for _automod in ("create_keyword_automod", "create_regex_automod", "create_automod_preset"):
    _add_props(_automod, {"action": {"type": "string", "description": "block | alert | timeout 10m — combine with +, e.g. 'block+alert+timeout 1h'."}})
_add_props("ban_member", {"member": {"type": "string", "description": "Mention, name, or id. Raw user ids work even if they already left."}})


# ---------------------------------------------------------------------------
# Post-V2 additions: creative, AI review, leveling, tickets, voice rooms, invites, modmail, blueprints
# ---------------------------------------------------------------------------

_GAME = {"type": "string", "description": "Game/page name or id (see list_html_games)."}

TOOL_SCHEMAS.extend(
    [
        _tool(
            "create_html_game",
            "Make a playable browser game as one .html file posted in this channel. template= snake | pong | "
            "breakout | flappy | 2048 | tictactoe | memory | clicker | reaction | minesweeper → instant & free. "
            "Otherwise describe ANY game in prompt and the AI builds it in the background (1-3 min).",
            {
                "prompt": {"type": "string", "description": "Describe the game (genre, mechanics, theme, controls…)."},
                "template": {"type": "string", "description": "Built-in template name (free, instant)."},
                "title": {"type": "string", "description": "Game title."},
                "name": {"type": "string", "description": "Short id to reference it later (default from title)."},
                "accent": {"type": "string", "description": "Template accent color (hex or name)."},
                "background": {"type": "string", "description": "Template background color."},
                "difficulty": {"type": "string", "description": "Template difficulty: easy | normal | hard | insane"},
            },
        ),
        _tool(
            "create_html_page",
            "AI-build any single-file web page / mini app (rules page, quiz, calculator, landing page, tracker, "
            "soundboard…) posted here as .html. Runs in the background.",
            {"prompt": _S, "title": _S, "name": _S},
            required=["prompt"],
        ),
        _tool(
            "edit_html_game",
            "Change an existing game/page in plain English ('make it faster', 'add a boss', 'dark purple theme'). "
            "Posts the new version.",
            {"game": _GAME, "change": {"type": "string", "description": "What to change."}},
            required=["game", "change"],
        ),
        _tool("list_html_games", "List saved games/pages with versions.", {}),
        _tool("list_game_templates", "List the free built-in game templates and their options.", {}),
        _tool(
            "post_html_game",
            "Re-post a saved game/page file (latest or a specific version), optionally in another channel.",
            {"game": _GAME, "version": _I, **_CH},
            required=["game"],
        ),
        _tool(
            "revert_html_game",
            "Make an older version of a game/page current again (default: the previous version).",
            {"game": _GAME, "version": _I},
            required=["game"],
        ),
        _tool("delete_html_game", "Delete a saved game/page and its history.", {"game": _GAME}, required=["game"]),
        _tool(
            "generate_image",
            "Generate AI image(s) from a text prompt and post them here (background). Model comes from .env "
            "(default microsoft/mai-image-2.7-flash) or set_setting image_model=<id>.",
            {
                "prompt": {"type": "string", "description": "What the image should show (subject, style, colors, text)."},
                "aspect_ratio": {"type": "string", "description": "1:1 | 16:9 | 9:16 | 4:3 | 3:4 | 3:2 | 2:3 | 21:9 | auto"},
                "quality": {"type": "string", "description": "auto | low | medium | high (high costs much more)"},
                "count": {"type": "integer", "description": "Images to make (1-4, default 1)."},
                "model": {"type": "string", "description": "Override the OpenRouter image model for this request."},
            },
            required=["prompt"],
        ),
        _tool(
            "generate_video",
            "Generate a short AI video (with sound) from a text prompt and post it here as .mp4 (background, 1-5 min). "
            "Model comes from .env (default google/gemini-omni-1.2-flash, 3-15 s, with sound) or set_setting video_model=<id>. "
            "Cost guards: video_max_seconds (default 10) and video_daily_limit (default 10) settings.",
            {
                "prompt": {"type": "string", "description": "Scene, action, camera movement, style, and sound."},
                "duration": {"type": "integer", "description": "Seconds (default 8; snapped to what the model supports)."},
                "aspect_ratio": {"type": "string", "description": "16:9 (default) | 9:16 | 1:1"},
                "resolution": {"type": "string", "description": "720p default (snapped to the nearest the model supports, e.g. 768p)"},
                "audio": {"type": "boolean", "description": "Generate synced audio (default true)."},
                "model": {"type": "string", "description": "Override the OpenRouter video model (see list_video_models)."},
            },
            required=["prompt"],
        ),
        _tool("list_video_models", "Video models available on OpenRouter now, with durations/resolutions/pricing.", {}),
        _tool(
            "ai_scan_messages",
            "AI scan of a channel's recent messages for rule-breaking content (harassment, scams, slurs, spam…). "
            "Reports flagged messages with links; never deletes or punishes.",
            {**_CH, "limit": {"type": "integer", "description": "Messages to scan (default 100, max 300)."},
             "focus": {"type": "string", "description": "Optional thing to look for (e.g. 'crypto scams')."}},
        ),
        _tool(
            "ai_review_member",
            "AI summary of one member's recent behaviour in a channel with risk level and a suggested action (advice only).",
            {"member": _S, **_CH, "limit": {"type": "integer", "description": "Messages to scan (default 200)."}},
            required=["member"],
        ),
        _tool(
            "member_profile",
            "Full dossier on a member: account age, join date, roles, warnings, cases, notes, XP level, inviter, watch status.",
            {"member": _S},
            required=["member"],
        ),
        _tool(
            "setup_leveling",
            "Turn XP & levels on/off and tune them (members earn XP for chatting). announce_channel: channel, 'same', or 'off'. "
            "Message placeholders: {mention} {user} {level} {server}.",
            {
                "enabled": _B,
                "announce_channel": _S,
                "message": _S,
                "xp_per_message": {"type": "integer", "description": "Average XP per message (default 20)."},
                "cooldown_seconds": {"type": "integer", "description": "XP cooldown per member (default 60)."},
                "ignore_channels": {"type": "string", "description": "Comma-separated channels that give no XP ('none' clears)."},
                "stack_roles": {"type": "boolean", "description": "Keep lower level roles (default true) or swap to the newest."},
            },
        ),
        _tool("get_leveling_config", "Show XP/level settings and level role rewards.", {}),
        _tool(
            "set_level_role",
            "Automatically give a role when members reach a level.",
            {"level": _I, "role": _S},
            required=["level", "role"],
        ),
        _tool("remove_level_role", "Remove the role reward at a level.", {"level": _I}, required=["level"]),
        _tool("get_rank", "A member's level, XP, progress to next level, and server rank.", {"member": _S}, required=["member"]),
        _tool(
            "xp_leaderboard",
            "Top members by XP. post=true also posts a leaderboard embed in this channel.",
            {"limit": _I, "post": _B},
        ),
        _tool(
            "set_member_xp",
            "Set a member's XP or level directly, or add/remove XP (add=-50).",
            {"member": _S, "xp": _I, "level": _I, "add": _I},
            required=["member"],
        ),
        _tool(
            "reset_xp",
            "Reset one member's XP, or everyone's (member='all' + confirm=true).",
            {"member": _S, "confirm": _B},
            required=["member"],
        ),
        _tool(
            "create_ticket_panel",
            "Post a panel with an 'Open ticket' button: any member gets a private channel with staff. "
            "Close button posts a transcript to the mod log.",
            {
                **_CH,
                "category": {"type": "string", "description": "Category for ticket channels (default 'Tickets', created if missing)."},
                "staff_role": {"type": "string", "description": "Role that can see tickets (admins always can)."},
                "title": _S,
                "message": _S,
                "button_label": _S,
            },
        ),
        _tool("disable_ticket_panel", "Stop the ticket panel button from opening new tickets.", {}),
        _tool(
            "setup_join_to_create",
            "Join-to-create voice: joining the hub VC creates a personal room (owner can rename/limit), deleted when empty.",
            {
                "hub_channel": {"type": "string", "description": "Existing VC to use as the hub (omit to create one)."},
                "category": _S,
                "name_template": {"type": "string", "description": "Room name, {user} = member name."},
                "user_limit": _I,
            },
        ),
        _tool("disable_join_to_create", "Turn off join-to-create voice rooms.", {}),
        _tool("enable_invite_tracking", "Start/stop tracking which invite (and inviter) each new member used.", {"enabled": _B}),
        _tool("get_invite_stats", "How many people a member invited (and how many stayed), plus who invited them.", {"member": _S}, required=["member"]),
        _tool("invite_leaderboard", "Top inviters (people who stayed).", {"limit": _I}),
        _tool(
            "setup_modmail",
            "Modmail: members DM the bot to reach staff; each conversation becomes a thread in a staff-only channel. "
            "Staff reply in the thread ('//' = internal note, '!close' ends it).",
            {**_CH, "staff_role": {"type": "string", "description": "Role pinged on new conversations."}, "greeting": _S},
        ),
        _tool("disable_modmail", "Turn off modmail.", {}),
        _tool("list_modmail", "Open modmail conversations.", {}),
        _tool("close_modmail", "Close a modmail conversation (run in its thread or pass the thread).", {"thread": _S}),
        _tool(
            "setup_server_blueprint",
            "Build a whole server layout in one go: blueprint = gaming | community | study | creator | support | minimal "
            "(roles, categories, channels, staff-only area, read-only info channels). Dry run first; only missing parts are created.",
            {"blueprint": _S, "dry_run": _B},
            required=["blueprint"],
        ),
        _tool("list_blueprints", "Show the available server blueprints and what each creates.", {}),
        _tool(
            "schedule_message",
            "Post a message later: at = delay (2h), UTC time (18:30), or ISO date-time.",
            {"content": _S, **_CH, "at": _S},
            required=["content", "at"],
        ),
        _tool(
            "send_link_buttons",
            "Post a message with up to 5 link buttons: buttons='Website|https://…, Store|https://…'.",
            {"content": _S, "buttons": _S, **_CH},
            required=["buttons"],
        ),
        _tool(
            "pick_random_member",
            "Pick random member(s), optionally only from a role (raffles, spotlights).",
            {"role": _S, "count": _I, "include_bots": _B},
        ),
        _tool(
            "dehoist_members",
            "Fix display names that start with symbols to sit at the top of the member list. Dry run first.",
            {"dry_run": _B},
        ),
        _tool(
            "get_poll_results",
            "Vote counts for a native poll or a reaction poll message.",
            {"message_id": _S, **_CH, "use_replied_message": _B},
        ),
        _tool("list_giveaways", "Recent giveaways with status and winners.", {}),
        _tool(
            "diff_server_template",
            "Compare the server now with a saved template: missing/new roles & channels, changed role permissions.",
            {"name": _S},
            required=["name"],
        ),
    ]
)

_add_props(
    "set_channel_automation",
    {
        "counting": {"type": "boolean", "description": "Counting game: each message must be the next number."},
        "auto_react": {"type": "string", "description": "Emojis to add to every new message (e.g. '👍 👎'), or 'off'."},
    },
)
