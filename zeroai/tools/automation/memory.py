"""SQLite-backed tools: notes, settings, aliases, action history."""

from __future__ import annotations

from typing import Any

import discord

from zeroai.storage.db import db
from zeroai.tools.common import result_json, send_json_file
from zeroai.tools.perms import refuse
from zeroai.utils.resolve import resolve_channel, resolve_member, resolve_role

# --- freeform notes ---


async def remember(
    guild: discord.Guild,
    note: str | None = None,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    if requester is None:
        return refuse("internal: missing requester")
    if not note or not str(note).strip():
        return refuse("need something to remember — pass note=")

    mid = await db.a_add_memory(
        guild_id=guild.id,
        content=str(note).strip(),
        created_by=requester.id,
        created_by_name=getattr(requester, "display_name", None) or requester.name,
    )
    return result_json(True, action="remember", memory_id=mid, note=str(note).strip()[:500])


async def forget(
    guild: discord.Guild,
    memory_id: int | str | None = None,
    clear_all: bool | str | None = False,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    if requester is None:
        return refuse("internal: missing requester")

    wipe = str(clear_all).strip().lower() in {"1", "true", "yes", "y", "on"}
    if wipe:
        n = await db.a_clear_memories(guild.id)
        return result_json(True, action="forget_all", deleted=n)

    if memory_id is None:
        return refuse("pass memory_id, or clear_all=true to wipe all memories")

    try:
        mid = int(memory_id)
    except (TypeError, ValueError):
        return refuse("memory_id must be an integer")

    ok = await db.a_delete_memory(guild.id, mid)
    if not ok:
        return refuse(f"no memory with id {mid} in this server")
    return result_json(True, action="forget", memory_id=mid)


async def list_memories(
    guild: discord.Guild,
    limit: int | str | None = 20,
    **_: Any,
) -> str:
    try:
        lim = max(1, min(int(limit or 20), 50))
    except (TypeError, ValueError):
        lim = 20
    rows = await db.a_list_memories(guild.id, limit=lim)
    out = [
        {"id": r["id"], "note": r["content"], "by": r["created_by_name"], "at": r["created_at"]}
        for r in rows
    ]
    return result_json(True, count=len(out), memories=out)


# --- guild settings ---


_RESERVED_SETTING_KEYS = frozenset(
    {
        "autorole_id",
        "welcome_channel_id",
        "welcome_text",
        "goodbye_channel_id",
        "goodbye_text",
        "modlog_channel_id",
        "raid_mode",
        "raid_locked_channels",
        "ticket_category_id",
        "starboard_channel_id",
        "starboard_emoji",
        "starboard_min",
        "birthday_channel_id",
        "ai_model",
        "bot_personality",
        "monthly_budget_usd",
    }
)


def _norm_key(key: Any) -> str:
    """Same normalization the DB applies, so "raid mode" can't sneak past the reserved list."""
    return str(key or "").strip().lower().replace(" ", "_")[:64]


def _is_reserved(key: str) -> bool:
    return key in _RESERVED_SETTING_KEYS or key.startswith(("sec_", "auto_", "_"))


async def set_setting(
    guild: discord.Guild,
    key: str | None = None,
    value: str | None = None,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    if requester is None:
        return refuse("internal: missing requester")
    if not key or not str(key).strip():
        return refuse("key is required (e.g. default_slowmode, welcome_note)")
    norm = _norm_key(key)
    if _is_reserved(norm):
        return refuse(f"{norm} is reserved — use the dedicated tool instead of set_setting")
    if value is None:
        return refuse("value is required")

    previous = await db.a_get_setting(guild.id, norm)
    await db.a_set_setting(guild.id, norm, str(value), updated_by=requester.id)
    return result_json(True, action="set_setting", key=norm, value=str(value)[:500], previous=previous)


async def get_setting(
    guild: discord.Guild,
    key: str | None = None,
    **_: Any,
) -> str:
    if not key:
        return refuse("key is required")
    val = await db.a_get_setting(guild.id, str(key))
    if val is None:
        return result_json(False, error=f"no setting named {key}")
    return result_json(True, key=str(key).strip().lower(), value=val)


async def list_settings(guild: discord.Guild, **_: Any) -> str:
    rows = await db.a_list_settings(guild.id)
    return result_json(True, count=len(rows), settings=rows)


async def delete_setting(
    guild: discord.Guild,
    key: str | None = None,
    **_: Any,
) -> str:
    if not key:
        return refuse("key is required")
    norm = _norm_key(key)
    if _is_reserved(norm):
        return refuse(f"{norm} is reserved — use the dedicated tool instead of delete_setting")
    ok = await db.a_delete_setting(guild.id, norm)
    if not ok:
        return refuse(f"no setting named {key}")
    return result_json(True, action="delete_setting", key=str(key).strip().lower())


# --- aliases ---


async def set_alias(
    guild: discord.Guild,
    name: str | None = None,
    target: str | None = None,
    kind: str | None = None,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Map a friendly name to a channel/role/member (stored in SQLite)."""
    if requester is None:
        return refuse("internal: missing requester")
    if not name or not str(name).strip():
        return refuse("alias name is required")
    if not target or not str(target).strip():
        return refuse("target is required (channel/role/member mention, name, or id)")

    guessed = (kind or "").strip().lower() or None
    target_id = ""
    target_name = ""
    resolved_kind = guessed or "other"

    # Try resolve in order based on kind hint
    if guessed in {None, "channel", "other"}:
        ch = resolve_channel(guild, target)
        if ch is not None and guessed in {None, "channel"}:
            target_id = str(ch.id)
            target_name = ch.name
            resolved_kind = "channel"

    if not target_id and guessed in {None, "role", "other"}:
        role = resolve_role(guild, target)
        if role is not None and guessed in {None, "role"}:
            target_id = str(role.id)
            target_name = role.name
            resolved_kind = "role"

    if not target_id and guessed in {None, "member", "other"}:
        member = await resolve_member(guild, target)
        if member is not None and guessed in {None, "member"}:
            target_id = str(member.id)
            target_name = member.display_name
            resolved_kind = "member"

    if not target_id:
        # Store raw id / string as "other"
        target_id = str(target).strip()
        target_name = target_id
        resolved_kind = guessed or "other"

    await db.a_set_alias(
        guild_id=guild.id,
        kind=resolved_kind,
        name=str(name),
        target_id=target_id,
        target_name=target_name,
        created_by=requester.id,
    )
    return result_json(
        True,
        action="set_alias",
        name=str(name).strip().lower(),
        kind=resolved_kind,
        target_id=target_id,
        target_name=target_name,
    )


async def list_aliases(
    guild: discord.Guild,
    kind: str | None = None,
    **_: Any,
) -> str:
    rows = await db.a_list_aliases(guild.id, kind=kind)
    out = [
        {
            "id": r["id"],
            "name": r["name"],
            "kind": r["kind"],
            "target_id": r["target_id"],
            "target_name": r["target_name"],
        }
        for r in rows
    ]
    return result_json(True, count=len(out), aliases=out)


async def remove_alias(
    guild: discord.Guild,
    name: str | None = None,
    kind: str | None = None,
    **_: Any,
) -> str:
    if not name:
        return refuse("alias name is required")
    n = await db.a_delete_alias(guild.id, str(name), kind=kind)
    if n <= 0:
        return refuse(f"no alias named {name}")
    return result_json(True, action="remove_alias", name=str(name).strip().lower(), deleted=n)


# --- action history ---


async def list_actions(
    guild: discord.Guild,
    tool: str | None = None,
    limit: int | str | None = 20,
    **_: Any,
) -> str:
    try:
        lim = max(1, min(int(limit or 20), 50))
    except (TypeError, ValueError):
        lim = 20
    rows = await db.a_recent_actions(guild.id, tool=tool, limit=lim)
    out = [
        {
            "id": r["id"],
            "tool": r["tool"],
            "by": r["actor_name"],
            "ok": bool(r["ok"]),
            "result": (r["result"] or "")[:240],
            "at": r["created_at"],
        }
        for r in rows
    ]
    return result_json(True, count=len(out), actions=out)


async def bot_stats(guild: discord.Guild, **_: Any) -> str:
    stats = await db.a_action_stats(guild.id)
    mem_count = len(await db.a_list_memories(guild.id, limit=100))
    alias_count = len(await db.a_list_aliases(guild.id))
    settings_count = len(await db.a_list_settings(guild.id))
    slash_count = len(await db.a_list_slash_commands(guild.id))
    macro_count = len(await db.a_list_macros(guild.id))
    reminder_count = await db.a_count_pending_reminders(guild.id)
    warn_count = len(await db.a_list_warnings(guild.id, limit=100))
    return result_json(
        True,
        stats={
            **stats,
            "memories": mem_count,
            "aliases": alias_count,
            "settings": settings_count,
            "slash_commands": slash_count,
            "macros": macro_count,
            "pending_reminders": reminder_count,
            "recent_warnings": warn_count,
        },
    )


async def search_memories(
    guild: discord.Guild,
    query: str | None = None,
    limit: int | str | None = 20,
    **_: Any,
) -> str:
    """Search remembered server notes by keyword or phrase."""
    q = (query or "").strip()
    if not q:
        return refuse("search query is required")

    try:
        lim = max(1, min(int(limit or 20), 50))
    except (TypeError, ValueError):
        lim = 20

    rows = await db.a_search_memories(guild.id, q, limit=lim)
    out = [
        {"id": r["id"], "note": r["content"], "by": r["created_by_name"], "at": r["created_at"]}
        for r in rows
    ]
    return result_json(True, action="search_memories", query=q, count=len(out), matches=out)


async def export_server_config(
    guild: discord.Guild,
    *,
    requester: discord.Member | None = None,
    current_channel: Any = None,
    **_: Any,
) -> str:
    """Export all server settings, aliases, and templates as portable JSON."""
    if requester is None:
        return refuse("internal: missing requester")

    settings = await db.a_list_settings(guild.id)
    aliases = await db.a_list_aliases(guild.id)
    templates = await db.a_list_templates(guild.id)
    faqs = await db.a_list_faqs(guild.id)

    payload = {
        "guild_id": str(guild.id),
        "guild_name": guild.name,
        "settings": settings,
        "aliases": aliases,
        "faqs": faqs,
        "template_names": [t["name"] for t in templates],
    }

    msg_id = await send_json_file(
        current_channel,
        f"zeroai-config-{guild.id}.json",
        payload,
        content="⚙️ ZeroX config export — paste it into import_server_config on another server",
    )
    out: dict[str, Any] = {
        "guild_name": guild.name,
        "settings_count": len(settings),
        "aliases_count": len(aliases),
        "faqs_count": len(faqs),
        "posted_file": bool(msg_id),
    }
    if not msg_id:
        # Couldn't upload — fall back to returning it inline
        out["config"] = payload
    return result_json(True, action="export_server_config", **out)


async def import_server_config(
    guild: discord.Guild,
    config: dict[str, Any] | str | None = None,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Import and apply settings, aliases, and FAQs from an exported JSON configuration."""
    if requester is None:
        return refuse("internal: missing requester")

    if not config:
        return refuse("config JSON data is required")

    import json

    data: Any = {}
    if isinstance(config, str):
        try:
            data = json.loads(config)
        except Exception:
            return refuse("invalid JSON string in config parameter")
    elif isinstance(config, dict):
        data = config

    if not isinstance(data, dict):
        return refuse("config must be a JSON object (the output of export_server_config)")
    # export_server_config may be passed whole ({"config": {...}}) — unwrap it
    if isinstance(data.get("config"), dict):
        data = data["config"]

    # export writes settings as [{"key","value",...}]; also accept a plain {key: value} map
    raw_settings = data.get("settings") or []
    if isinstance(raw_settings, dict):
        pairs = list(raw_settings.items())
    else:
        pairs = [
            (row.get("key"), row.get("value"))
            for row in raw_settings
            if isinstance(row, dict) and row.get("key") is not None
        ]

    applied_settings = 0
    for k, v in pairs:
        key = _norm_key(k)
        # Channel/role ids from another server are meaningless here — reserved keys are skipped
        if key and not _is_reserved(key) and v is not None:
            await db.a_set_setting(guild.id, key, str(v), updated_by=requester.id)
            applied_settings += 1

    applied_aliases = 0
    for a in data.get("aliases", []):
        if isinstance(a, dict) and "name" in a and ("target_type" in a or "kind" in a) and "target_id" in a:
            try:
                await db.a_set_alias(
                    guild_id=guild.id,
                    name=str(a["name"]),
                    kind=str(a.get("kind") or a.get("target_type") or "channel"),
                    target_id=str(a["target_id"]),
                    target_name=str(a.get("target_name") or ""),
                    created_by=requester.id,
                )
                applied_aliases += 1
            except Exception:
                pass

    applied_faqs = 0
    for f in data.get("faqs", []) or []:
        if isinstance(f, dict) and f.get("topic") and f.get("question") and f.get("answer"):
            await db.a_create_faq(
                guild_id=guild.id,
                topic=str(f["topic"]),
                question=str(f["question"]),
                answer=str(f["answer"]),
                created_by=requester.id,
            )
            applied_faqs += 1

    return result_json(
        True,
        action="import_server_config",
        applied_settings_count=applied_settings,
        applied_aliases_count=applied_aliases,
        applied_faqs_count=applied_faqs,
    )

