"""SQLite persistence for ZeroX — chats, notes, settings, aliases, action audit log.

Every public method is synchronous and serialized by one lock. Async callers use the
automatic `a_<name>` twin (e.g. `await db.a_get_setting(...)`), which runs the sync
method in a worker thread so SQLite never blocks the Discord event loop.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
import threading
import time
from functools import wraps
from pathlib import Path
from typing import Any, Optional

from zeroai.core.config import PROJECT_ROOT

log = logging.getLogger("zeroai.storage.db")

_DEFAULT_PATH = PROJECT_ROOT / "zeroai.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    user_name TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    message_id INTEGER,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_conv_guild_channel
    ON conversations(guild_id, channel_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_conv_guild_user
    ON conversations(guild_id, user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_conv_guild_msg
    ON conversations(guild_id, message_id);

CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    content TEXT NOT NULL,
    created_by INTEGER NOT NULL,
    created_by_name TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_mem_guild
    ON memories(guild_id, created_at DESC);

-- Per-server key/value settings (tone prefs, default slowmode, etc.)
CREATE TABLE IF NOT EXISTS guild_settings (
    guild_id INTEGER NOT NULL,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    updated_by INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL,
    PRIMARY KEY (guild_id, key)
);

-- Friendly aliases → Discord snowflakes ("staff" → channel id, "mods" → role id)
CREATE TABLE IF NOT EXISTS aliases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('channel', 'role', 'member', 'other')),
    name TEXT NOT NULL,
    target_id TEXT NOT NULL,
    target_name TEXT NOT NULL DEFAULT '',
    created_by INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    UNIQUE (guild_id, kind, name)
);
CREATE INDEX IF NOT EXISTS idx_alias_guild_name
    ON aliases(guild_id, name);

-- Audit log of every tool ZeroX ran
CREATE TABLE IF NOT EXISTS action_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    channel_id INTEGER,
    actor_id INTEGER NOT NULL,
    actor_name TEXT NOT NULL DEFAULT '',
    tool TEXT NOT NULL,
    arguments TEXT NOT NULL DEFAULT '{}',
    result TEXT NOT NULL DEFAULT '',
    ok INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_action_guild
    ON action_log(guild_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_action_tool
    ON action_log(guild_id, tool, created_at DESC);

-- Custom guild-only slash commands (never global)
-- actions_json: [{"tool":"purge_messages","arguments":{"amount":15}}, ...]
-- code: optional sandboxed Python (send/run_tool/send_sticker helpers)
-- options_json: [{"name":"user","type":"user","required":true,"description":"..."}, ...]
CREATE TABLE IF NOT EXISTS slash_commands (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    instructions TEXT NOT NULL DEFAULT '',
    actions_json TEXT NOT NULL DEFAULT '[]',
    code TEXT NOT NULL DEFAULT '',
    options_json TEXT NOT NULL DEFAULT '[]',
    ephemeral INTEGER NOT NULL DEFAULT 0,
    nsfw INTEGER NOT NULL DEFAULT 0,
    extra_json TEXT NOT NULL DEFAULT '{}',
    created_by INTEGER NOT NULL DEFAULT 0,
    created_by_name TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    UNIQUE (guild_id, name)
);
CREATE INDEX IF NOT EXISTS idx_slash_guild
    ON slash_commands(guild_id, name);

CREATE TABLE IF NOT EXISTS warnings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    member_id INTEGER NOT NULL,
    member_name TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    created_by INTEGER NOT NULL,
    created_by_name TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_warn_guild_member
    ON warnings(guild_id, member_id, created_at DESC);

CREATE TABLE IF NOT EXISTS member_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    member_id INTEGER NOT NULL,
    member_name TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL,
    created_by INTEGER NOT NULL,
    created_by_name TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_notes_guild_member
    ON member_notes(guild_id, member_id, created_at DESC);

CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    created_by INTEGER NOT NULL,
    created_by_name TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL,
    due_at REAL NOT NULL,
    created_at REAL NOT NULL,
    fired INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_remind_due
    ON reminders(fired, due_at);
CREATE INDEX IF NOT EXISTS idx_remind_guild
    ON reminders(guild_id, due_at);

CREATE TABLE IF NOT EXISTS macros (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    actions_json TEXT NOT NULL DEFAULT '[]',
    created_by INTEGER NOT NULL DEFAULT 0,
    created_by_name TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    UNIQUE (guild_id, name)
);
CREATE INDEX IF NOT EXISTS idx_macro_guild
    ON macros(guild_id, name);

CREATE TABLE IF NOT EXISTS mod_cases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    member_id INTEGER NOT NULL,
    member_name TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    extra TEXT NOT NULL DEFAULT '',
    created_by INTEGER NOT NULL DEFAULT 0,
    created_by_name TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    closed INTEGER NOT NULL DEFAULT 0,
    closed_by INTEGER,
    closed_note TEXT NOT NULL DEFAULT '',
    closed_at REAL
);
CREATE INDEX IF NOT EXISTS idx_cases_guild ON mod_cases(guild_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_cases_member ON mod_cases(guild_id, member_id, created_at DESC);

CREATE TABLE IF NOT EXISTS temp_actions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    member_id INTEGER NOT NULL,
    member_name TEXT NOT NULL DEFAULT '',
    due_at REAL NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_by INTEGER NOT NULL DEFAULT 0,
    created_by_name TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    fired INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_temp_due ON temp_actions(fired, due_at);

CREATE TABLE IF NOT EXISTS scheduled_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    created_by INTEGER NOT NULL,
    created_by_name TEXT NOT NULL DEFAULT '',
    due_at REAL NOT NULL,
    tool TEXT NOT NULL,
    arguments_json TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL,
    fired INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_jobs_due ON scheduled_jobs(fired, due_at);

CREATE TABLE IF NOT EXISTS snippets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    content TEXT NOT NULL,
    created_by INTEGER NOT NULL DEFAULT 0,
    created_by_name TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    UNIQUE (guild_id, name)
);

CREATE TABLE IF NOT EXISTS tickets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    opener_id INTEGER NOT NULL,
    opener_name TEXT NOT NULL DEFAULT '',
    topic TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    closed INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_tickets_open ON tickets(guild_id, closed);

CREATE TABLE IF NOT EXISTS giveaways (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    prize TEXT NOT NULL,
    winners INTEGER NOT NULL DEFAULT 1,
    due_at REAL NOT NULL,
    created_by INTEGER NOT NULL DEFAULT 0,
    created_by_name TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    winners_json TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS idx_give_guild ON giveaways(guild_id, status);

CREATE TABLE IF NOT EXISTS stickies (
    guild_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    content TEXT NOT NULL,
    message_id INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL,
    PRIMARY KEY (guild_id, channel_id)
);

CREATE TABLE IF NOT EXISTS watchlist (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    member_id INTEGER NOT NULL,
    member_name TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    created_by INTEGER NOT NULL DEFAULT 0,
    created_by_name TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    UNIQUE (guild_id, member_id)
);

CREATE TABLE IF NOT EXISTS reaction_roles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    emoji TEXT NOT NULL,
    role_id INTEGER NOT NULL,
    created_by INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    UNIQUE (guild_id, message_id, emoji, role_id)
);
CREATE INDEX IF NOT EXISTS idx_rr_msg ON reaction_roles(guild_id, message_id);

CREATE TABLE IF NOT EXISTS starboard_posts (
    guild_id INTEGER NOT NULL,
    source_message_id INTEGER NOT NULL,
    starboard_message_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, source_message_id)
);

-- Per-request AI usage (tokens + cost) for the usage report and budgets
CREATE TABLE IF NOT EXISTS usage_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    model TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'chat',
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    cached_tokens INTEGER NOT NULL DEFAULT 0,
    cost REAL NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_usage_guild ON usage_log(guild_id, created_at DESC);

-- Rolling summary of older conversation turns (per channel)
CREATE TABLE IF NOT EXISTS conversation_summaries (
    guild_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    summary TEXT NOT NULL,
    upto_created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (guild_id, channel_id)
);

-- Recurring announcements (fired by the background loop, no LLM)
CREATE TABLE IF NOT EXISTS recurring_posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    content TEXT NOT NULL,
    interval_seconds INTEGER NOT NULL,
    next_due REAL NOT NULL,
    created_by INTEGER NOT NULL DEFAULT 0,
    created_by_name TEXT NOT NULL DEFAULT '',
    active INTEGER NOT NULL DEFAULT 1,
    runs INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_recurring_due ON recurring_posts(active, next_due);

-- Saved server layouts (roles + channels) for backup / restore
CREATE TABLE IF NOT EXISTS server_templates (
    guild_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    data_json TEXT NOT NULL,
    created_by INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    PRIMARY KEY (guild_id, name)
);

-- Member birthdays (month/day only)
CREATE TABLE IF NOT EXISTS birthdays (
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    user_name TEXT NOT NULL DEFAULT '',
    month INTEGER NOT NULL,
    day INTEGER NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY (guild_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_birthdays_md ON birthdays(guild_id, month, day);

-- Quarantined members (saved previous roles so unquarantine restores them)
CREATE TABLE IF NOT EXISTS quarantined_members (
    guild_id INTEGER NOT NULL,
    member_id INTEGER NOT NULL,
    role_ids_json TEXT NOT NULL DEFAULT '[]',
    quarantined_at REAL NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    quarantined_by INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, member_id)
);

-- Server lockdowns (records which channels were modified)
CREATE TABLE IF NOT EXISTS server_lockdowns (
    guild_id INTEGER NOT NULL PRIMARY KEY,
    locked_channels_json TEXT NOT NULL DEFAULT '[]',
    locked_at REAL NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    locked_by INTEGER NOT NULL DEFAULT 0
);

-- Server FAQ database
CREATE TABLE IF NOT EXISTS server_faqs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    topic TEXT NOT NULL,
    question TEXT NOT NULL,
    answer TEXT NOT NULL,
    created_by INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    UNIQUE (guild_id, topic)
);
CREATE INDEX IF NOT EXISTS idx_faqs_guild ON server_faqs(guild_id, topic);
CREATE INDEX IF NOT EXISTS idx_giveaway_due ON giveaways(status, due_at);

-- Keyword auto-responses (no AI): trigger → canned reply
CREATE TABLE IF NOT EXISTS auto_responses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    trigger TEXT NOT NULL,
    response TEXT NOT NULL,
    match_type TEXT NOT NULL DEFAULT 'contains',
    channel_id INTEGER NOT NULL DEFAULT 0,
    reply INTEGER NOT NULL DEFAULT 1,
    delete_trigger INTEGER NOT NULL DEFAULT 0,
    cooldown_seconds INTEGER NOT NULL DEFAULT 10,
    uses INTEGER NOT NULL DEFAULT 0,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_by INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_autoresp_guild ON auto_responses(guild_id, enabled);

-- HTML games / pages made by the game maker (current version + small history)
CREATE TABLE IF NOT EXISTS html_projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    kind TEXT NOT NULL DEFAULT 'game',
    name TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    prompt TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'ai',
    html TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    created_by INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    UNIQUE (guild_id, name)
);
CREATE TABLE IF NOT EXISTS html_project_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    version INTEGER NOT NULL,
    html TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_html_versions ON html_project_versions(project_id, version);

-- XP / levels
CREATE TABLE IF NOT EXISTS member_xp (
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    xp INTEGER NOT NULL DEFAULT 0,
    level INTEGER NOT NULL DEFAULT 0,
    messages INTEGER NOT NULL DEFAULT 0,
    last_xp_at REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_xp_rank ON member_xp(guild_id, xp DESC);

-- Who invited whom
CREATE TABLE IF NOT EXISTS invite_joins (
    guild_id INTEGER NOT NULL,
    member_id INTEGER NOT NULL,
    inviter_id INTEGER NOT NULL DEFAULT 0,
    code TEXT NOT NULL DEFAULT '',
    joined_at REAL NOT NULL,
    has_left INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, member_id)
);
CREATE INDEX IF NOT EXISTS idx_invites_inviter ON invite_joins(guild_id, inviter_id);

-- Modmail: one thread per member conversation
CREATE TABLE IF NOT EXISTS modmail_threads (
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    thread_id INTEGER NOT NULL,
    open INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL,
    PRIMARY KEY (guild_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_modmail_thread ON modmail_threads(thread_id);

-- Component (button / dropdown) self-assign role menus
CREATE TABLE IF NOT EXISTS role_menus (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    style TEXT NOT NULL DEFAULT 'buttons',
    role_ids_json TEXT NOT NULL DEFAULT '[]',
    created_by INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    UNIQUE (guild_id, message_id)
);
CREATE INDEX IF NOT EXISTS idx_watch_guild ON watchlist(guild_id, member_id);
"""


def _db_locked(fn):
    """Serialize all SQLite access (connection is shared across asyncio.to_thread workers)."""
    @wraps(fn)
    def wrapper(self: "BotDB", *args: Any, **kwargs: Any):
        lock = getattr(self, "_lock", None)
        if lock is None:
            # Defensive: older instances / partial init
            self._lock = threading.RLock()
            lock = self._lock
        with lock:
            return fn(self, *args, **kwargs)
    return wrapper


class BotDB:
    """General-purpose ZeroX SQLite store."""

    # Async aliases that don't follow the a_<method> naming
    _ASYNC_ALIASES = {"remove_reaction_role": "delete_reaction_role"}

    def __getattr__(self, name: str) -> Any:
        """`db.a_foo(...)` → coroutine running `db.foo(...)` in a worker thread."""
        if name.startswith("a_"):
            target = self._ASYNC_ALIASES.get(name[2:], name[2:])
            fn = getattr(type(self), target, None)
            if callable(fn):
                bound = getattr(self, target)

                async def _async(*args: Any, **kwargs: Any) -> Any:
                    return await asyncio.to_thread(bound, *args, **kwargs)

                _async.__name__ = name
                return _async
        raise AttributeError(f"{type(self).__name__!s} has no attribute {name!r}")

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path else _DEFAULT_PATH
        self._conn: Optional[sqlite3.Connection] = None
        self._lock = threading.RLock()

    @_db_locked
    def open(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        try:
            # WAL = readers don't block the writer; NORMAL sync is safe with WAL and much faster
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._conn.execute("PRAGMA cache_size = -64000")
            self._conn.execute("PRAGMA temp_store = MEMORY")
        except sqlite3.Error:
            log.warning("could not enable WAL mode", exc_info=True)
        self._conn.executescript(_SCHEMA)
        self._migrate()
        self._conn.commit()
        log.info("sqlite ready at %s", self.path)

    # (column, DDL type + default) — every column added after the first release.
    # `nsfw` is a legacy Discord age-restrict flag: kept for schema compatibility, forced to 0.
    _SLASH_COLUMNS: tuple[tuple[str, str], ...] = (
        ("instructions", "TEXT NOT NULL DEFAULT ''"),
        ("actions_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("code", "TEXT NOT NULL DEFAULT ''"),
        ("options_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("ephemeral", "INTEGER NOT NULL DEFAULT 0"),
        ("nsfw", "INTEGER NOT NULL DEFAULT 0"),
        ("extra_json", "TEXT NOT NULL DEFAULT '{}'"),
    )

    # Columns added after a table first shipped: (table, column, DDL)
    _ADDED_COLUMNS: tuple[tuple[str, str, str], ...] = (
        ("action_log", "undone", "INTEGER NOT NULL DEFAULT 0"),
        ("stickies", "repost", "INTEGER NOT NULL DEFAULT 0"),
    )

    def _migrate(self) -> None:
        """Additive migrations for existing zeroai.db files."""
        conn = self._conn
        assert conn is not None

        def columns(table: str) -> set[str]:
            return {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}

        for table, col, ddl in self._ADDED_COLUMNS:
            if col not in columns(table):
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
                log.info("migrated %s: added %s", table, col)

        cols = columns("slash_commands")
        if not cols:
            return

        for name, ddl in self._SLASH_COLUMNS:
            if name in cols:
                continue
            conn.execute(f"ALTER TABLE slash_commands ADD COLUMN {name} {ddl}")
            cols.add(name)
            log.info("migrated slash_commands: added %s", name)

        # Age-restricted slash commands are no longer supported
        try:
            conn.execute("UPDATE slash_commands SET nsfw = 0 WHERE nsfw != 0")
        except sqlite3.Error:
            log.debug("could not reset legacy nsfw flags", exc_info=True)

    @_db_locked
    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def _require(self) -> sqlite3.Connection:
        if self._conn is None:
            self.open()
        assert self._conn is not None
        return self._conn

    # --- conversations ---

    @_db_locked
    def is_assistant_message(self, guild_id: int, message_id: int) -> bool:
        """Was this Discord message one of the AI's own stored answers?"""
        conn = self._require()
        row = conn.execute(
            "SELECT 1 FROM conversations WHERE guild_id = ? AND message_id = ? AND role = 'assistant' LIMIT 1",
            (guild_id, message_id),
        ).fetchone()
        return row is not None

    def add_message(
        self,
        *,
        guild_id: int,
        channel_id: int,
        user_id: int,
        user_name: str,
        role: str,
        content: str,
        message_id: int | None = None,
    ) -> None:
        conn = self._require()
        conn.execute(
            """
            INSERT INTO conversations
                (guild_id, channel_id, user_id, user_name, role, content, message_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                guild_id,
                channel_id,
                user_id,
                (user_name or "")[:128],
                role,
                (content or "")[:4000],
                message_id,
                time.time(),
            ),
        )
        conn.commit()

    @_db_locked
    def recent_conversation(
        self,
        guild_id: int,
        *,
        channel_id: int | None = None,
        user_id: int | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        conn = self._require()
        clauses = ["guild_id = ?"]
        params: list[Any] = [guild_id]
        if channel_id is not None:
            clauses.append("channel_id = ?")
            params.append(channel_id)
        if user_id is not None:
            clauses.append("user_id = ?")
            params.append(user_id)
        where = " AND ".join(clauses)
        params.append(max(1, min(limit, 100)))
        rows = conn.execute(
            f"""
            SELECT role, user_name, content, channel_id, message_id, created_at
            FROM conversations
            WHERE {where}
            ORDER BY created_at DESC, id DESC
            LIMIT ?
            """,
            params,
        ).fetchall()
        out = [dict(r) for r in rows]
        out.reverse()
        return out

    # --- memories ---

    @_db_locked
    def add_memory(
        self,
        *,
        guild_id: int,
        content: str,
        created_by: int,
        created_by_name: str,
    ) -> int:
        conn = self._require()
        cur = conn.execute(
            """
            INSERT INTO memories (guild_id, content, created_by, created_by_name, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (guild_id, content.strip()[:2000], created_by, (created_by_name or "")[:128], time.time()),
        )
        conn.commit()
        return int(cur.lastrowid or 0)

    @_db_locked
    def list_memories(self, guild_id: int, limit: int = 30) -> list[dict[str, Any]]:
        conn = self._require()
        rows = conn.execute(
            """
            SELECT id, content, created_by, created_by_name, created_at
            FROM memories WHERE guild_id = ?
            ORDER BY created_at DESC LIMIT ?
            """,
            (guild_id, max(1, min(limit, 100))),
        ).fetchall()
        return [dict(r) for r in rows]

    @_db_locked
    def delete_memory(self, guild_id: int, memory_id: int) -> bool:
        conn = self._require()
        cur = conn.execute(
            "DELETE FROM memories WHERE guild_id = ? AND id = ?",
            (guild_id, memory_id),
        )
        conn.commit()
        return cur.rowcount > 0

    @_db_locked
    def clear_memories(self, guild_id: int) -> int:
        conn = self._require()
        cur = conn.execute("DELETE FROM memories WHERE guild_id = ?", (guild_id,))
        conn.commit()
        return cur.rowcount

    # --- guild settings ---

    @_db_locked
    def set_setting(
        self,
        guild_id: int,
        key: str,
        value: str,
        *,
        updated_by: int = 0,
    ) -> None:
        key = key.strip().lower().replace(" ", "_")[:64]
        conn = self._require()
        conn.execute(
            """
            INSERT INTO guild_settings (guild_id, key, value, updated_by, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, key) DO UPDATE SET
                value = excluded.value,
                updated_by = excluded.updated_by,
                updated_at = excluded.updated_at
            """,
            (guild_id, key, str(value)[: (20_000 if key.startswith("_") else 2000)], updated_by, time.time()),
        )
        conn.commit()

    @_db_locked
    def get_setting(self, guild_id: int, key: str, default: str | None = None) -> str | None:
        key = key.strip().lower().replace(" ", "_")[:64]
        conn = self._require()
        row = conn.execute(
            "SELECT value FROM guild_settings WHERE guild_id = ? AND key = ?",
            (guild_id, key),
        ).fetchone()
        return row["value"] if row else default

    @_db_locked
    def list_settings(self, guild_id: int) -> list[dict[str, Any]]:
        conn = self._require()
        rows = conn.execute(
            """
            SELECT key, value, updated_by, updated_at
            FROM guild_settings WHERE guild_id = ?
            ORDER BY key ASC
            """,
            (guild_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    @_db_locked
    def delete_setting(self, guild_id: int, key: str) -> bool:
        key = key.strip().lower().replace(" ", "_")[:64]
        conn = self._require()
        cur = conn.execute(
            "DELETE FROM guild_settings WHERE guild_id = ? AND key = ?",
            (guild_id, key),
        )
        conn.commit()
        return cur.rowcount > 0

    # --- aliases ---

    @_db_locked
    def set_alias(
        self,
        *,
        guild_id: int,
        kind: str,
        name: str,
        target_id: str,
        target_name: str = "",
        created_by: int = 0,
    ) -> None:
        kind = kind.strip().lower()
        if kind not in {"channel", "role", "member", "other"}:
            kind = "other"
        name = name.strip().lower().lstrip("#@")[:64]
        conn = self._require()
        conn.execute(
            """
            INSERT INTO aliases (guild_id, kind, name, target_id, target_name, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, kind, name) DO UPDATE SET
                target_id = excluded.target_id,
                target_name = excluded.target_name,
                created_by = excluded.created_by,
                created_at = excluded.created_at
            """,
            (guild_id, kind, name, str(target_id), (target_name or "")[:128], created_by, time.time()),
        )
        conn.commit()

    @_db_locked
    def get_alias(self, guild_id: int, name: str, kind: str | None = None) -> dict[str, Any] | None:
        name = name.strip().lower().lstrip("#@")[:64]
        conn = self._require()
        if kind:
            row = conn.execute(
                "SELECT * FROM aliases WHERE guild_id = ? AND name = ? AND kind = ?",
                (guild_id, name, kind.strip().lower()),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM aliases WHERE guild_id = ? AND name = ? ORDER BY id DESC LIMIT 1",
                (guild_id, name),
            ).fetchone()
        return dict(row) if row else None

    @_db_locked
    def list_aliases(self, guild_id: int, kind: str | None = None) -> list[dict[str, Any]]:
        conn = self._require()
        if kind:
            rows = conn.execute(
                "SELECT * FROM aliases WHERE guild_id = ? AND kind = ? ORDER BY name",
                (guild_id, kind.strip().lower()),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM aliases WHERE guild_id = ? ORDER BY kind, name",
                (guild_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    @_db_locked
    def delete_alias(self, guild_id: int, name: str, kind: str | None = None) -> int:
        name = name.strip().lower().lstrip("#@")[:64]
        conn = self._require()
        if kind:
            cur = conn.execute(
                "DELETE FROM aliases WHERE guild_id = ? AND name = ? AND kind = ?",
                (guild_id, name, kind.strip().lower()),
            )
        else:
            cur = conn.execute(
                "DELETE FROM aliases WHERE guild_id = ? AND name = ?",
                (guild_id, name),
            )
        conn.commit()
        return cur.rowcount

    # --- action audit log ---

    @_db_locked
    def log_action(
        self,
        *,
        guild_id: int,
        actor_id: int,
        actor_name: str,
        tool: str,
        arguments: Any = None,
        result: str = "",
        ok: bool = True,
        channel_id: int | None = None,
        undone: bool = False,
    ) -> int:
        conn = self._require()
        if isinstance(arguments, (dict, list)):
            args_text = json.dumps(arguments, ensure_ascii=False, default=str)[:2000]
        else:
            args_text = str(arguments or "{}")[:2000]
        cur = conn.execute(
            """
            INSERT INTO action_log
                (guild_id, channel_id, actor_id, actor_name, tool, arguments, result, ok, created_at, undone)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                guild_id,
                channel_id,
                actor_id,
                (actor_name or "")[:128],
                tool[:64],
                args_text,
                (result or "")[:4000],
                1 if ok else 0,
                time.time(),
                1 if undone else 0,
            ),
        )
        conn.commit()
        return int(cur.lastrowid or 0)

    @_db_locked
    def get_action(self, guild_id: int, action_id: int) -> dict[str, Any] | None:
        conn = self._require()
        row = conn.execute(
            "SELECT * FROM action_log WHERE guild_id = ? AND id = ?",
            (guild_id, action_id),
        ).fetchone()
        return dict(row) if row else None

    @_db_locked
    def mark_action_undone(self, guild_id: int, action_id: int) -> bool:
        conn = self._require()
        cur = conn.execute(
            "UPDATE action_log SET undone = 1 WHERE guild_id = ? AND id = ?",
            (guild_id, action_id),
        )
        conn.commit()
        return cur.rowcount > 0

    @_db_locked
    def recent_actions(
        self,
        guild_id: int,
        *,
        tool: str | None = None,
        limit: int = 25,
    ) -> list[dict[str, Any]]:
        conn = self._require()
        if tool:
            rows = conn.execute(
                """
                SELECT id, channel_id, actor_id, actor_name, tool, arguments, result, ok, undone, created_at
                FROM action_log
                WHERE guild_id = ? AND tool = ?
                ORDER BY id DESC LIMIT ?
                """,
                (guild_id, tool, max(1, min(limit, 100))),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT id, channel_id, actor_id, actor_name, tool, arguments, result, ok, undone, created_at
                FROM action_log
                WHERE guild_id = ?
                ORDER BY id DESC LIMIT ?
                """,
                (guild_id, max(1, min(limit, 100))),
            ).fetchall()
        return [dict(r) for r in rows]

    @_db_locked
    def action_stats(self, guild_id: int) -> dict[str, Any]:
        conn = self._require()
        total = conn.execute(
            "SELECT COUNT(*) AS c FROM action_log WHERE guild_id = ?",
            (guild_id,),
        ).fetchone()["c"]
        by_tool = conn.execute(
            """
            SELECT tool, COUNT(*) AS c FROM action_log
            WHERE guild_id = ? GROUP BY tool ORDER BY c DESC LIMIT 20
            """,
            (guild_id,),
        ).fetchall()
        fails = conn.execute(
            "SELECT COUNT(*) AS c FROM action_log WHERE guild_id = ? AND ok = 0",
            (guild_id,),
        ).fetchone()["c"]
        return {
            "total_actions": total,
            "failed_actions": fails,
            "by_tool": {r["tool"]: r["c"] for r in by_tool},
        }

    # --- guild slash commands ---

    @_db_locked
    def upsert_slash_command(
        self,
        *,
        guild_id: int,
        name: str,
        description: str,
        actions: list[dict[str, Any]] | str | None = None,
        code: str = "",
        options: list[dict[str, Any]] | str | None = None,
        ephemeral: bool = False,
        extra: dict[str, Any] | str | None = None,
        created_by: int,
        created_by_name: str = "",
        instructions: str = "",
        **_ignored: Any,
    ) -> None:
        conn = self._require()
        now = time.time()
        if actions is None:
            actions_json = "[]"
        elif isinstance(actions, str):
            actions_json = actions
        else:
            actions_json = json.dumps(actions, ensure_ascii=False)
        if options is None:
            options_json = "[]"
        elif isinstance(options, str):
            options_json = options
        else:
            options_json = json.dumps(options, ensure_ascii=False)
        if extra is None:
            extra_json = "{}"
        elif isinstance(extra, str):
            extra_json = extra
        else:
            extra_json = json.dumps(extra, ensure_ascii=False)
        conn.execute(
            """
            INSERT INTO slash_commands
                (guild_id, name, description, instructions, actions_json, code, options_json,
                 ephemeral, nsfw, extra_json, created_by, created_by_name, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, name) DO UPDATE SET
                description = excluded.description,
                instructions = excluded.instructions,
                actions_json = excluded.actions_json,
                code = excluded.code,
                options_json = excluded.options_json,
                ephemeral = excluded.ephemeral,
                nsfw = 0,
                extra_json = excluded.extra_json,
                updated_at = excluded.updated_at
            """,
            (
                guild_id,
                name,
                description,
                instructions or "",
                actions_json,
                code or "",
                options_json,
                1 if ephemeral else 0,
                extra_json,
                created_by,
                created_by_name or "",
                now,
                now,
            ),
        )
        conn.commit()

    @_db_locked
    def get_slash_command(self, guild_id: int, name: str) -> dict[str, Any] | None:
        conn = self._require()
        row = conn.execute(
            """
            SELECT id, guild_id, name, description, instructions, actions_json, code, options_json,
                   ephemeral, nsfw, extra_json, created_by, created_by_name, created_at, updated_at
            FROM slash_commands WHERE guild_id = ? AND name = ?
            """,
            (guild_id, name),
        ).fetchone()
        return dict(row) if row else None

    @_db_locked
    def list_slash_commands(self, guild_id: int) -> list[dict[str, Any]]:
        conn = self._require()
        rows = conn.execute(
            """
            SELECT id, guild_id, name, description, instructions, actions_json, code, options_json,
                   ephemeral, nsfw, extra_json, created_by, created_by_name, created_at, updated_at
            FROM slash_commands WHERE guild_id = ? ORDER BY name ASC
            """,
            (guild_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    @_db_locked
    def delete_slash_command(self, guild_id: int, name: str) -> bool:
        conn = self._require()
        cur = conn.execute(
            "DELETE FROM slash_commands WHERE guild_id = ? AND name = ?",
            (guild_id, name),
        )
        conn.commit()
        return cur.rowcount > 0

    @_db_locked
    def list_guilds_with_slash_commands(self) -> list[int]:
        conn = self._require()
        rows = conn.execute(
            "SELECT DISTINCT guild_id FROM slash_commands"
        ).fetchall()
        return [int(r["guild_id"]) for r in rows]


    # --- warnings ---

    @_db_locked
    def add_warning(
        self,
        *,
        guild_id: int,
        member_id: int,
        member_name: str,
        reason: str,
        created_by: int,
        created_by_name: str,
    ) -> int:
        conn = self._require()
        cur = conn.execute(
            """
            INSERT INTO warnings
                (guild_id, member_id, member_name, reason, created_by, created_by_name, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                guild_id,
                member_id,
                (member_name or "")[:128],
                (reason or "")[:1000],
                created_by,
                (created_by_name or "")[:128],
                time.time(),
            ),
        )
        conn.commit()
        return int(cur.lastrowid or 0)

    @_db_locked
    def list_warnings(self, guild_id: int, member_id: int | None = None, limit: int = 25) -> list[dict[str, Any]]:
        conn = self._require()
        cap = max(1, min(limit, 100))
        if member_id is not None:
            rows = conn.execute(
                """
                SELECT * FROM warnings WHERE guild_id = ? AND member_id = ?
                ORDER BY created_at DESC LIMIT ?
                """,
                (guild_id, member_id, cap),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM warnings WHERE guild_id = ?
                ORDER BY created_at DESC LIMIT ?
                """,
                (guild_id, cap),
            ).fetchall()
        return [dict(r) for r in rows]

    @_db_locked
    def warning_count(self, guild_id: int, member_id: int) -> int:
        conn = self._require()
        row = conn.execute(
            "SELECT COUNT(*) AS c FROM warnings WHERE guild_id = ? AND member_id = ?",
            (guild_id, member_id),
        ).fetchone()
        return int(row["c"] if row else 0)

    @_db_locked
    def delete_warning(self, guild_id: int, warning_id: int) -> bool:
        conn = self._require()
        cur = conn.execute(
            "DELETE FROM warnings WHERE guild_id = ? AND id = ?",
            (guild_id, warning_id),
        )
        conn.commit()
        return cur.rowcount > 0

    @_db_locked
    def clear_warnings(self, guild_id: int, member_id: int) -> int:
        conn = self._require()
        cur = conn.execute(
            "DELETE FROM warnings WHERE guild_id = ? AND member_id = ?",
            (guild_id, member_id),
        )
        conn.commit()
        return cur.rowcount

    # --- member notes ---

    @_db_locked
    def add_member_note(
        self,
        *,
        guild_id: int,
        member_id: int,
        member_name: str,
        note: str,
        created_by: int,
        created_by_name: str,
    ) -> int:
        conn = self._require()
        cur = conn.execute(
            """
            INSERT INTO member_notes
                (guild_id, member_id, member_name, note, created_by, created_by_name, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                guild_id,
                member_id,
                (member_name or "")[:128],
                (note or "").strip()[:2000],
                created_by,
                (created_by_name or "")[:128],
                time.time(),
            ),
        )
        conn.commit()
        return int(cur.lastrowid or 0)

    @_db_locked
    def list_member_notes(self, guild_id: int, member_id: int, limit: int = 20) -> list[dict[str, Any]]:
        conn = self._require()
        rows = conn.execute(
            """
            SELECT * FROM member_notes WHERE guild_id = ? AND member_id = ?
            ORDER BY created_at DESC LIMIT ?
            """,
            (guild_id, member_id, max(1, min(limit, 50))),
        ).fetchall()
        return [dict(r) for r in rows]

    @_db_locked
    def delete_member_note(self, guild_id: int, note_id: int) -> bool:
        conn = self._require()
        cur = conn.execute(
            "DELETE FROM member_notes WHERE guild_id = ? AND id = ?",
            (guild_id, note_id),
        )
        conn.commit()
        return cur.rowcount > 0

    @_db_locked
    def clear_member_notes(self, guild_id: int, member_id: int) -> int:
        conn = self._require()
        cur = conn.execute(
            "DELETE FROM member_notes WHERE guild_id = ? AND member_id = ?",
            (guild_id, member_id),
        )
        conn.commit()
        return cur.rowcount

    # --- reminders ---

    @_db_locked
    def add_reminder(
        self,
        *,
        guild_id: int,
        channel_id: int,
        created_by: int,
        created_by_name: str,
        content: str,
        due_at: float,
    ) -> int:
        conn = self._require()
        cur = conn.execute(
            """
            INSERT INTO reminders
                (guild_id, channel_id, created_by, created_by_name, content, due_at, created_at, fired)
            VALUES (?, ?, ?, ?, ?, ?, ?, 0)
            """,
            (
                guild_id,
                channel_id,
                created_by,
                (created_by_name or "")[:128],
                (content or "").strip()[:1500],
                float(due_at),
                time.time(),
            ),
        )
        conn.commit()
        return int(cur.lastrowid or 0)

    @_db_locked
    def list_reminders(self, guild_id: int, *, include_fired: bool = False, limit: int = 30) -> list[dict[str, Any]]:
        conn = self._require()
        cap = max(1, min(limit, 50))
        if include_fired:
            rows = conn.execute(
                """
                SELECT * FROM reminders WHERE guild_id = ?
                ORDER BY due_at ASC LIMIT ?
                """,
                (guild_id, cap),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM reminders WHERE guild_id = ? AND fired = 0
                ORDER BY due_at ASC LIMIT ?
                """,
                (guild_id, cap),
            ).fetchall()
        return [dict(r) for r in rows]

    @_db_locked
    def due_reminders(self, now: float, limit: int = 20) -> list[dict[str, Any]]:
        conn = self._require()
        rows = conn.execute(
            """
            SELECT * FROM reminders WHERE fired = 0 AND due_at <= ?
            ORDER BY due_at ASC LIMIT ?
            """,
            (float(now), max(1, min(limit, 50))),
        ).fetchall()
        return [dict(r) for r in rows]

    @_db_locked
    def mark_reminder_fired(self, reminder_id: int) -> bool:
        conn = self._require()
        cur = conn.execute(
            "UPDATE reminders SET fired = 1 WHERE id = ? AND fired = 0",
            (reminder_id,),
        )
        conn.commit()
        return cur.rowcount > 0

    @_db_locked
    def cancel_reminder(self, guild_id: int, reminder_id: int) -> bool:
        conn = self._require()
        cur = conn.execute(
            "DELETE FROM reminders WHERE guild_id = ? AND id = ? AND fired = 0",
            (guild_id, reminder_id),
        )
        conn.commit()
        return cur.rowcount > 0

    @_db_locked
    def count_pending_reminders(self, guild_id: int) -> int:
        conn = self._require()
        row = conn.execute(
            "SELECT COUNT(*) AS c FROM reminders WHERE guild_id = ? AND fired = 0",
            (guild_id,),
        ).fetchone()
        return int(row["c"] if row else 0)

    # --- macros ---

    @_db_locked
    def upsert_macro(
        self,
        *,
        guild_id: int,
        name: str,
        description: str,
        actions: list[dict[str, Any]] | str,
        created_by: int,
        created_by_name: str,
    ) -> None:
        conn = self._require()
        if isinstance(actions, str):
            actions_json = actions
        else:
            actions_json = json.dumps(actions, ensure_ascii=False)
        conn.execute(
            """
            INSERT INTO macros
                (guild_id, name, description, actions_json, created_by, created_by_name, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, name) DO UPDATE SET
                description = excluded.description,
                actions_json = excluded.actions_json,
                created_by = excluded.created_by,
                created_by_name = excluded.created_by_name,
                created_at = excluded.created_at
            """,
            (
                guild_id,
                name.strip().lower(),
                (description or "")[:200],
                actions_json,
                created_by,
                (created_by_name or "")[:128],
                time.time(),
            ),
        )
        conn.commit()

    @_db_locked
    def get_macro(self, guild_id: int, name: str) -> dict[str, Any] | None:
        conn = self._require()
        row = conn.execute(
            "SELECT * FROM macros WHERE guild_id = ? AND name = ?",
            (guild_id, name.strip().lower()),
        ).fetchone()
        return dict(row) if row else None

    @_db_locked
    def list_macros(self, guild_id: int) -> list[dict[str, Any]]:
        conn = self._require()
        rows = conn.execute(
            "SELECT * FROM macros WHERE guild_id = ? ORDER BY name ASC",
            (guild_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    @_db_locked
    def delete_macro(self, guild_id: int, name: str) -> bool:
        conn = self._require()
        cur = conn.execute(
            "DELETE FROM macros WHERE guild_id = ? AND name = ?",
            (guild_id, name.strip().lower()),
        )
        conn.commit()
        return cur.rowcount > 0

    # --- consumer extras (post-V2 engine work) ---

    @_db_locked
    def add_case(
        self,
        *,
        guild_id: int,
        member_id: int,
        member_name: str,
        kind: str,
        reason: str,
        created_by: int,
        created_by_name: str,
        extra: str = "",
    ) -> int:
        conn = self._require()
        cur = conn.execute(
            """
            INSERT INTO mod_cases
                (guild_id, member_id, member_name, kind, reason, extra,
                 created_by, created_by_name, created_at, closed)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
            """,
            (
                guild_id,
                member_id,
                (member_name or "")[:128],
                kind,
                (reason or "")[:1000],
                extra or "",
                created_by,
                (created_by_name or "")[:128],
                time.time(),
            ),
        )
        conn.commit()
        return int(cur.lastrowid or 0)

    @_db_locked
    def list_cases(self, guild_id: int, member_id: int | None = None, limit: int = 20) -> list[dict[str, Any]]:
        conn = self._require()
        cap = max(1, min(int(limit or 20), 50))
        if member_id:
            rows = conn.execute(
                "SELECT * FROM mod_cases WHERE guild_id = ? AND member_id = ? ORDER BY id DESC LIMIT ?",
                (guild_id, member_id, cap),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM mod_cases WHERE guild_id = ? ORDER BY id DESC LIMIT ?",
                (guild_id, cap),
            ).fetchall()
        return [dict(r) for r in rows]

    @_db_locked
    def get_case(self, guild_id: int, case_id: int) -> dict[str, Any] | None:
        conn = self._require()
        row = conn.execute(
            "SELECT * FROM mod_cases WHERE guild_id = ? AND id = ?",
            (guild_id, case_id),
        ).fetchone()
        return dict(row) if row else None

    @_db_locked
    def close_case(self, guild_id: int, case_id: int, closed_by: int, note: str = "") -> bool:
        conn = self._require()
        cur = conn.execute(
            """
            UPDATE mod_cases SET closed = 1, closed_by = ?, closed_note = ?, closed_at = ?
            WHERE guild_id = ? AND id = ? AND closed = 0
            """,
            (closed_by, (note or "")[:1000], time.time(), guild_id, case_id),
        )
        conn.commit()
        return cur.rowcount > 0

    @_db_locked
    def case_count(self, guild_id: int, member_id: int | None = None) -> int:
        conn = self._require()
        if member_id:
            row = conn.execute(
                "SELECT COUNT(*) AS c FROM mod_cases WHERE guild_id = ? AND member_id = ?",
                (guild_id, member_id),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT COUNT(*) AS c FROM mod_cases WHERE guild_id = ?",
                (guild_id,),
            ).fetchone()
        return int(row["c"] if row else 0)

    @_db_locked
    def add_temp_action(
        self,
        guild_id: int,
        kind: str,
        member_id: int,
        member_name: str,
        due_at: float,
        payload: str,
        created_by: int,
        created_by_name: str,
    ) -> int:
        conn = self._require()
        cur = conn.execute(
            """
            INSERT INTO temp_actions
                (guild_id, kind, member_id, member_name, due_at, payload_json,
                 created_by, created_by_name, created_at, fired)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
            """,
            (
                guild_id,
                kind,
                member_id,
                (member_name or "")[:128],
                float(due_at),
                payload or "{}",
                created_by,
                (created_by_name or "")[:128],
                time.time(),
            ),
        )
        conn.commit()
        return int(cur.lastrowid or 0)

    @_db_locked
    def due_temp_actions(self, now: float, limit: int = 20) -> list[dict[str, Any]]:
        conn = self._require()
        rows = conn.execute(
            """
            SELECT * FROM temp_actions WHERE fired = 0 AND due_at <= ?
            ORDER BY due_at ASC LIMIT ?
            """,
            (float(now), max(1, min(limit, 50))),
        ).fetchall()
        return [dict(r) for r in rows]

    @_db_locked
    def mark_temp_fired(self, action_id: int) -> bool:
        conn = self._require()
        cur = conn.execute(
            "UPDATE temp_actions SET fired = 1 WHERE id = ? AND fired = 0",
            (action_id,),
        )
        conn.commit()
        return cur.rowcount > 0

    @_db_locked
    def add_job(
        self,
        *,
        guild_id: int,
        channel_id: int,
        created_by: int,
        created_by_name: str,
        due_at: float,
        tool: str,
        arguments_json: str,
    ) -> int:
        conn = self._require()
        cur = conn.execute(
            """
            INSERT INTO scheduled_jobs
                (guild_id, channel_id, created_by, created_by_name, due_at, tool,
                 arguments_json, created_at, fired)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)
            """,
            (
                guild_id,
                channel_id,
                created_by,
                (created_by_name or "")[:128],
                float(due_at),
                tool,
                arguments_json or "{}",
                time.time(),
            ),
        )
        conn.commit()
        return int(cur.lastrowid or 0)

    @_db_locked
    def list_jobs(self, guild_id: int) -> list[dict[str, Any]]:
        conn = self._require()
        rows = conn.execute(
            "SELECT * FROM scheduled_jobs WHERE guild_id = ? AND fired = 0 ORDER BY due_at ASC",
            (guild_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    @_db_locked
    def cancel_job(self, guild_id: int, job_id: int) -> bool:
        conn = self._require()
        cur = conn.execute(
            "DELETE FROM scheduled_jobs WHERE guild_id = ? AND id = ? AND fired = 0",
            (guild_id, job_id),
        )
        conn.commit()
        return cur.rowcount > 0

    @_db_locked
    def count_pending_jobs(self, guild_id: int) -> int:
        conn = self._require()
        row = conn.execute(
            "SELECT COUNT(*) AS c FROM scheduled_jobs WHERE guild_id = ? AND fired = 0",
            (guild_id,),
        ).fetchone()
        return int(row["c"] if row else 0)

    @_db_locked
    def due_jobs(self, now: float, limit: int = 20) -> list[dict[str, Any]]:
        conn = self._require()
        rows = conn.execute(
            """
            SELECT * FROM scheduled_jobs WHERE fired = 0 AND due_at <= ?
            ORDER BY due_at ASC LIMIT ?
            """,
            (float(now), max(1, min(limit, 50))),
        ).fetchall()
        return [dict(r) for r in rows]

    @_db_locked
    def mark_job_fired(self, job_id: int) -> bool:
        conn = self._require()
        cur = conn.execute(
            "UPDATE scheduled_jobs SET fired = 1 WHERE id = ? AND fired = 0",
            (job_id,),
        )
        conn.commit()
        return cur.rowcount > 0

    @_db_locked
    def upsert_snippet(
        self,
        *,
        guild_id: int,
        name: str,
        content: str,
        created_by: int,
        created_by_name: str,
    ) -> None:
        conn = self._require()
        conn.execute(
            """
            INSERT INTO snippets (guild_id, name, content, created_by, created_by_name, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, name) DO UPDATE SET
                content = excluded.content,
                created_by = excluded.created_by,
                created_by_name = excluded.created_by_name,
                created_at = excluded.created_at
            """,
            (guild_id, name, content, created_by, (created_by_name or "")[:128], time.time()),
        )
        conn.commit()

    @_db_locked
    def get_snippet(self, guild_id: int, name: str) -> dict[str, Any] | None:
        conn = self._require()
        row = conn.execute(
            "SELECT * FROM snippets WHERE guild_id = ? AND name = ?",
            (guild_id, name),
        ).fetchone()
        return dict(row) if row else None

    @_db_locked
    def list_snippets(self, guild_id: int) -> list[dict[str, Any]]:
        conn = self._require()
        rows = conn.execute(
            "SELECT * FROM snippets WHERE guild_id = ? ORDER BY name ASC",
            (guild_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    @_db_locked
    def delete_snippet(self, guild_id: int, name: str) -> bool:
        conn = self._require()
        cur = conn.execute(
            "DELETE FROM snippets WHERE guild_id = ? AND name = ?",
            (guild_id, name),
        )
        conn.commit()
        return cur.rowcount > 0

    @_db_locked
    def add_ticket(
        self,
        *,
        guild_id: int,
        channel_id: int,
        opener_id: int,
        opener_name: str,
        topic: str,
    ) -> int:
        conn = self._require()
        cur = conn.execute(
            """
            INSERT INTO tickets
                (guild_id, channel_id, opener_id, opener_name, topic, created_at, closed)
            VALUES (?, ?, ?, ?, ?, ?, 0)
            """,
            (guild_id, channel_id, opener_id, (opener_name or "")[:128], (topic or "")[:500], time.time()),
        )
        conn.commit()
        return int(cur.lastrowid or 0)

    @_db_locked
    def get_ticket_by_channel(self, guild_id: int, channel_id: int) -> dict[str, Any] | None:
        conn = self._require()
        row = conn.execute(
            "SELECT * FROM tickets WHERE guild_id = ? AND channel_id = ? AND closed = 0",
            (guild_id, channel_id),
        ).fetchone()
        return dict(row) if row else None

    @_db_locked
    def list_open_tickets(self, guild_id: int) -> list[dict[str, Any]]:
        conn = self._require()
        rows = conn.execute(
            "SELECT * FROM tickets WHERE guild_id = ? AND closed = 0 ORDER BY id DESC",
            (guild_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    @_db_locked
    def close_ticket(self, guild_id: int, ticket_id: int) -> bool:
        conn = self._require()
        cur = conn.execute(
            "UPDATE tickets SET closed = 1 WHERE guild_id = ? AND id = ? AND closed = 0",
            (guild_id, ticket_id),
        )
        conn.commit()
        return cur.rowcount > 0

    @_db_locked
    def count_open_tickets(self, guild_id: int) -> int:
        conn = self._require()
        row = conn.execute(
            "SELECT COUNT(*) AS c FROM tickets WHERE guild_id = ? AND closed = 0",
            (guild_id,),
        ).fetchone()
        return int(row["c"] if row else 0)

    @_db_locked
    def add_giveaway(
        self,
        *,
        guild_id: int,
        channel_id: int,
        message_id: int,
        prize: str,
        winners: int,
        due_at: float,
        created_by: int,
        created_by_name: str,
        status: str = "open",
    ) -> int:
        conn = self._require()
        cur = conn.execute(
            """
            INSERT INTO giveaways
                (guild_id, channel_id, message_id, prize, winners, due_at,
                 created_by, created_by_name, created_at, status, winners_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '[]')
            """,
            (
                guild_id,
                channel_id,
                message_id,
                (prize or "")[:200],
                int(winners),
                float(due_at),
                created_by,
                (created_by_name or "")[:128],
                time.time(),
                status or "open",
            ),
        )
        conn.commit()
        return int(cur.lastrowid or 0)

    @_db_locked
    def get_giveaway(self, guild_id: int, giveaway_id: int) -> dict[str, Any] | None:
        conn = self._require()
        row = conn.execute(
            "SELECT * FROM giveaways WHERE guild_id = ? AND id = ?",
            (guild_id, giveaway_id),
        ).fetchone()
        return dict(row) if row else None

    @_db_locked
    def list_giveaways(self, guild_id: int) -> list[dict[str, Any]]:
        conn = self._require()
        rows = conn.execute(
            "SELECT * FROM giveaways WHERE guild_id = ? ORDER BY id DESC LIMIT 30",
            (guild_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    @_db_locked
    def end_giveaway(
        self,
        guild_id: int,
        giveaway_id: int,
        winners_json: str,
        *,
        require_open: bool = False,
    ) -> bool:
        conn = self._require()
        if require_open:
            cur = conn.execute(
                """
                UPDATE giveaways SET status = 'ended', winners_json = ?
                WHERE guild_id = ? AND id = ? AND status = 'open'
                """,
                (winners_json or "[]", guild_id, giveaway_id),
            )
        else:
            cur = conn.execute(
                """
                UPDATE giveaways SET status = 'ended', winners_json = ?
                WHERE guild_id = ? AND id = ?
                """,
                (winners_json or "[]", guild_id, giveaway_id),
            )
        conn.commit()
        return cur.rowcount > 0

    @_db_locked
    def due_giveaways(self, now: float, limit: int = 10) -> list[dict[str, Any]]:
        conn = self._require()
        rows = conn.execute(
            """
            SELECT * FROM giveaways WHERE status = 'open' AND due_at <= ?
            ORDER BY due_at ASC LIMIT ?
            """,
            (float(now), max(1, min(limit, 20))),
        ).fetchall()
        return [dict(r) for r in rows]

    @_db_locked
    def set_sticky(
        self, guild_id: int, channel_id: int, content: str, message_id: int = 0, *, repost: bool = False
    ) -> None:
        conn = self._require()
        conn.execute(
            """
            INSERT INTO stickies (guild_id, channel_id, content, message_id, updated_at, repost)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, channel_id) DO UPDATE SET
                content = excluded.content,
                message_id = excluded.message_id,
                updated_at = excluded.updated_at,
                repost = excluded.repost
            """,
            (guild_id, channel_id, content, int(message_id or 0), time.time(), 1 if repost else 0),
        )
        conn.commit()

    @_db_locked
    def update_sticky_message(self, guild_id: int, channel_id: int, message_id: int) -> None:
        conn = self._require()
        conn.execute(
            "UPDATE stickies SET message_id = ?, updated_at = ? WHERE guild_id = ? AND channel_id = ?",
            (int(message_id), time.time(), guild_id, channel_id),
        )
        conn.commit()

    @_db_locked
    def get_sticky(self, guild_id: int, channel_id: int) -> dict[str, Any] | None:
        conn = self._require()
        row = conn.execute(
            "SELECT * FROM stickies WHERE guild_id = ? AND channel_id = ?",
            (guild_id, channel_id),
        ).fetchone()
        return dict(row) if row else None

    @_db_locked
    def list_stickies(self, guild_id: int) -> list[dict[str, Any]]:
        conn = self._require()
        rows = conn.execute(
            "SELECT * FROM stickies WHERE guild_id = ?",
            (guild_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    @_db_locked
    def clear_sticky(self, guild_id: int, channel_id: int) -> bool:
        conn = self._require()
        cur = conn.execute(
            "DELETE FROM stickies WHERE guild_id = ? AND channel_id = ?",
            (guild_id, channel_id),
        )
        conn.commit()
        return cur.rowcount > 0

    @_db_locked
    def add_watch(
        self,
        *,
        guild_id: int,
        member_id: int,
        member_name: str,
        reason: str,
        created_by: int,
        created_by_name: str,
    ) -> None:
        conn = self._require()
        conn.execute(
            """
            INSERT INTO watchlist
                (guild_id, member_id, member_name, reason, created_by, created_by_name, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, member_id) DO UPDATE SET
                member_name = excluded.member_name,
                reason = excluded.reason,
                created_by = excluded.created_by,
                created_by_name = excluded.created_by_name,
                created_at = excluded.created_at
            """,
            (
                guild_id,
                member_id,
                (member_name or "")[:128],
                (reason or "")[:1000],
                created_by,
                (created_by_name or "")[:128],
                time.time(),
            ),
        )
        conn.commit()

    @_db_locked
    def list_watch(self, guild_id: int) -> list[dict[str, Any]]:
        conn = self._require()
        rows = conn.execute(
            "SELECT * FROM watchlist WHERE guild_id = ? ORDER BY created_at DESC",
            (guild_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    @_db_locked
    def remove_watch(self, guild_id: int, member_id: int) -> bool:
        conn = self._require()
        cur = conn.execute(
            "DELETE FROM watchlist WHERE guild_id = ? AND member_id = ?",
            (guild_id, member_id),
        )
        conn.commit()
        return cur.rowcount > 0

    @_db_locked
    def add_reaction_role(
        self,
        *,
        guild_id: int,
        channel_id: int,
        message_id: int,
        emoji: str,
        role_id: int,
        created_by: int,
    ) -> int:
        conn = self._require()
        cur = conn.execute(
            """
            INSERT INTO reaction_roles
                (guild_id, channel_id, message_id, emoji, role_id, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (guild_id, channel_id, message_id, emoji, role_id, created_by, time.time()),
        )
        conn.commit()
        return int(cur.lastrowid or 0)

    @_db_locked
    def delete_reaction_role(
        self,
        guild_id: int,
        message_id: int,
        emoji: str,
        role_id: int | None = None,
    ) -> bool:
        conn = self._require()
        if role_id is not None:
            cur = conn.execute(
                "DELETE FROM reaction_roles WHERE guild_id = ? AND message_id = ? AND emoji = ? AND role_id = ?",
                (guild_id, message_id, emoji, role_id),
            )
        else:
            cur = conn.execute(
                "DELETE FROM reaction_roles WHERE guild_id = ? AND message_id = ? AND emoji = ?",
                (guild_id, message_id, emoji),
            )
        conn.commit()
        return cur.rowcount > 0

    @_db_locked
    def list_reaction_roles(self, guild_id: int) -> list[dict[str, Any]]:
        conn = self._require()
        rows = conn.execute(
            "SELECT * FROM reaction_roles WHERE guild_id = ? ORDER BY id DESC LIMIT 50",
            (guild_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    @_db_locked
    def get_reaction_roles_for_message(self, guild_id: int, message_id: int) -> list[dict[str, Any]]:
        conn = self._require()
        rows = conn.execute(
            "SELECT * FROM reaction_roles WHERE guild_id = ? AND message_id = ?",
            (guild_id, message_id),
        ).fetchall()
        return [dict(r) for r in rows]

    @_db_locked
    def count_reaction_roles(self, guild_id: int) -> int:
        conn = self._require()
        row = conn.execute(
            "SELECT COUNT(*) AS c FROM reaction_roles WHERE guild_id = ?",
            (guild_id,),
        ).fetchone()
        return int(row["c"] if row else 0)

    @_db_locked
    def upsert_starboard_post(
        self,
        guild_id: int,
        source_message_id: int,
        starboard_message_id: int,
        channel_id: int = 0,
    ) -> None:
        conn = self._require()
        conn.execute(
            """
            INSERT INTO starboard_posts
                (guild_id, source_message_id, starboard_message_id, channel_id)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(guild_id, source_message_id) DO UPDATE SET
                starboard_message_id = excluded.starboard_message_id,
                channel_id = excluded.channel_id
            """,
            (guild_id, source_message_id, starboard_message_id, channel_id),
        )
        conn.commit()

    @_db_locked
    def get_starboard_post(self, guild_id: int, source_message_id: int) -> dict[str, Any] | None:
        conn = self._require()
        row = conn.execute(
            "SELECT * FROM starboard_posts WHERE guild_id = ? AND source_message_id = ?",
            (guild_id, source_message_id),
        ).fetchone()
        return dict(row) if row else None

    @_db_locked
    def delete_starboard_post(self, guild_id: int, source_message_id: int) -> bool:
        conn = self._require()
        cur = conn.execute(
            "DELETE FROM starboard_posts WHERE guild_id = ? AND source_message_id = ?",
            (guild_id, source_message_id),
        )
        conn.commit()
        return cur.rowcount > 0

    @_db_locked
    def unmark_reminder_fired(self, reminder_id: int) -> bool:
        conn = self._require()
        cur = conn.execute(
            "UPDATE reminders SET fired = 0 WHERE id = ? AND fired = 1",
            (reminder_id,),
        )
        conn.commit()
        return cur.rowcount > 0

    @_db_locked
    def unmark_temp_fired(self, action_id: int) -> bool:
        conn = self._require()
        cur = conn.execute(
            "UPDATE temp_actions SET fired = 0 WHERE id = ? AND fired = 1",
            (action_id,),
        )
        conn.commit()
        return cur.rowcount > 0

    @_db_locked
    def delete_temp_action(self, action_id: int) -> bool:
        conn = self._require()
        cur = conn.execute(
            "DELETE FROM temp_actions WHERE id = ? AND fired = 0",
            (action_id,),
        )
        conn.commit()
        return cur.rowcount > 0

    @_db_locked
    def unmark_job_fired(self, job_id: int) -> bool:
        conn = self._require()
        cur = conn.execute(
            "UPDATE scheduled_jobs SET fired = 0 WHERE id = ? AND fired = 1",
            (job_id,),
        )
        conn.commit()
        return cur.rowcount > 0


    # --- usage tracking ---

    @_db_locked
    def add_usage(
        self,
        *,
        guild_id: int,
        model: str,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        cached_tokens: int = 0,
        cost: float = 0.0,
        kind: str = "chat",
    ) -> None:
        conn = self._require()
        conn.execute(
            """
            INSERT INTO usage_log
                (guild_id, model, kind, prompt_tokens, completion_tokens, cached_tokens, cost, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                guild_id,
                (model or "")[:120],
                (kind or "chat")[:24],
                int(prompt_tokens or 0),
                int(completion_tokens or 0),
                int(cached_tokens or 0),
                float(cost or 0.0),
                time.time(),
            ),
        )
        conn.commit()

    @_db_locked
    def usage_summary(self, guild_id: int, since: float = 0.0) -> dict[str, Any]:
        conn = self._require()
        tot = conn.execute(
            """
            SELECT COUNT(*) AS calls,
                   COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                   COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                   COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
                   COALESCE(SUM(cost), 0) AS cost
            FROM usage_log WHERE guild_id = ? AND created_at >= ?
            """,
            (guild_id, since),
        ).fetchone()
        by_model = conn.execute(
            """
            SELECT model, COUNT(*) AS calls,
                   COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                   COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                   COALESCE(SUM(cost), 0) AS cost
            FROM usage_log WHERE guild_id = ? AND created_at >= ?
            GROUP BY model ORDER BY cost DESC, calls DESC LIMIT 10
            """,
            (guild_id, since),
        ).fetchall()
        return {"totals": dict(tot), "by_model": [dict(r) for r in by_model]}

    @_db_locked
    def usage_cost_since(self, guild_id: int, since: float) -> float:
        conn = self._require()
        row = conn.execute(
            "SELECT COALESCE(SUM(cost), 0) AS c FROM usage_log WHERE guild_id = ? AND created_at >= ?",
            (guild_id, since),
        ).fetchone()
        return float(row["c"] if row else 0.0)

    # --- auto responses ---

    @_db_locked
    def add_auto_response(
        self,
        *,
        guild_id: int,
        trigger: str,
        response: str,
        match_type: str = "contains",
        channel_id: int = 0,
        reply: bool = True,
        delete_trigger: bool = False,
        cooldown_seconds: int = 10,
        created_by: int = 0,
    ) -> int:
        conn = self._require()
        cur = conn.execute(
            """
            INSERT INTO auto_responses
                (guild_id, trigger, response, match_type, channel_id, reply, delete_trigger,
                 cooldown_seconds, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                guild_id,
                trigger[:200],
                response[:2000],
                match_type,
                int(channel_id or 0),
                1 if reply else 0,
                1 if delete_trigger else 0,
                int(cooldown_seconds),
                created_by,
                time.time(),
            ),
        )
        conn.commit()
        return int(cur.lastrowid or 0)

    @_db_locked
    def list_auto_responses(self, guild_id: int, *, enabled_only: bool = False) -> list[dict[str, Any]]:
        conn = self._require()
        sql = "SELECT * FROM auto_responses WHERE guild_id = ?" + (" AND enabled = 1" if enabled_only else "")
        return [dict(r) for r in conn.execute(sql + " ORDER BY id ASC LIMIT 100", (guild_id,)).fetchall()]

    @_db_locked
    def delete_auto_response(self, guild_id: int, response_id: int) -> bool:
        conn = self._require()
        cur = conn.execute("DELETE FROM auto_responses WHERE guild_id = ? AND id = ?", (guild_id, response_id))
        conn.commit()
        return cur.rowcount > 0

    @_db_locked
    def set_auto_response_enabled(self, guild_id: int, response_id: int, enabled: bool) -> bool:
        conn = self._require()
        cur = conn.execute(
            "UPDATE auto_responses SET enabled = ? WHERE guild_id = ? AND id = ?",
            (1 if enabled else 0, guild_id, response_id),
        )
        conn.commit()
        return cur.rowcount > 0

    @_db_locked
    def bump_auto_response(self, response_id: int) -> None:
        conn = self._require()
        conn.execute("UPDATE auto_responses SET uses = uses + 1 WHERE id = ?", (response_id,))
        conn.commit()

    @_db_locked
    def list_repost_stickies(self) -> list[dict[str, Any]]:
        conn = self._require()
        return [dict(r) for r in conn.execute("SELECT * FROM stickies WHERE repost = 1").fetchall()]

    # --- JSON config blobs stored as internal (_-prefixed) guild settings ---

    def get_json_setting(self, guild_id: int, key: str, default: Any = None) -> Any:
        raw = self.get_setting(guild_id, key)
        if not raw:
            return default
        try:
            return json.loads(raw)
        except (TypeError, ValueError):
            return default

    def set_json_setting(self, guild_id: int, key: str, value: Any, *, updated_by: int = 0) -> None:
        if value is None:
            self.delete_setting(guild_id, key)
        else:
            self.set_setting(guild_id, key, json.dumps(value, ensure_ascii=False), updated_by=updated_by)

    @_db_locked
    def guilds_with_setting(self, key: str) -> list[int]:
        conn = self._require()
        rows = conn.execute("SELECT DISTINCT guild_id FROM guild_settings WHERE key = ?", (key,)).fetchall()
        return [int(r["guild_id"]) for r in rows]

    # --- html games / pages ---

    @_db_locked
    def save_html_project(
        self,
        *,
        guild_id: int,
        kind: str,
        name: str,
        title: str,
        prompt: str,
        source: str,
        html: str,
        created_by: int,
        note: str = "",
    ) -> dict[str, Any]:
        """Create or bump a project; keeps the last 6 versions for revert."""
        conn = self._require()
        now = time.time()
        row = conn.execute("SELECT * FROM html_projects WHERE guild_id = ? AND name = ?", (guild_id, name)).fetchone()
        if row is None:
            cur = conn.execute(
                """
                INSERT INTO html_projects (guild_id, kind, name, title, prompt, source, html, version,
                                           created_by, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
                """,
                (guild_id, kind, name, title[:100], prompt[:4000], source, html, created_by, now, now),
            )
            pid, version = int(cur.lastrowid or 0), 1
        else:
            pid, version = int(row["id"]), int(row["version"]) + 1
            conn.execute(
                "UPDATE html_projects SET html = ?, version = ?, title = ?, updated_at = ?, source = ? WHERE id = ?",
                (html, version, title[:100] or row["title"], now, source, pid),
            )
        conn.execute(
            "INSERT INTO html_project_versions (project_id, version, html, note, created_at) VALUES (?, ?, ?, ?, ?)",
            (pid, version, html, note[:300], now),
        )
        conn.execute(
            """DELETE FROM html_project_versions WHERE project_id = ? AND version NOT IN
               (SELECT version FROM html_project_versions WHERE project_id = ? ORDER BY version DESC LIMIT 6)""",
            (pid, pid),
        )
        conn.commit()
        return {"id": pid, "version": version, "name": name}

    @_db_locked
    def get_html_project(self, guild_id: int, ref: str) -> dict[str, Any] | None:
        conn = self._require()
        ref = str(ref or "").strip().lower().lstrip("#")
        if ref.isdigit():
            row = conn.execute("SELECT * FROM html_projects WHERE guild_id = ? AND id = ?", (guild_id, int(ref))).fetchone()
            if row:
                return dict(row)
        row = conn.execute("SELECT * FROM html_projects WHERE guild_id = ? AND name = ?", (guild_id, ref)).fetchone()
        return dict(row) if row else None

    @_db_locked
    def list_html_projects(self, guild_id: int) -> list[dict[str, Any]]:
        conn = self._require()
        rows = conn.execute(
            """SELECT id, kind, name, title, source, version, LENGTH(html) AS size, updated_at
               FROM html_projects WHERE guild_id = ? ORDER BY updated_at DESC LIMIT 50""",
            (guild_id,),
        )
        return [dict(r) for r in rows.fetchall()]

    @_db_locked
    def html_project_versions(self, project_id: int) -> list[dict[str, Any]]:
        conn = self._require()
        rows = conn.execute(
            "SELECT version, note, created_at, html FROM html_project_versions WHERE project_id = ? ORDER BY version DESC",
            (project_id,),
        )
        return [dict(r) for r in rows.fetchall()]

    @_db_locked
    def delete_html_project(self, guild_id: int, project_id: int) -> bool:
        conn = self._require()
        cur = conn.execute("DELETE FROM html_projects WHERE guild_id = ? AND id = ?", (guild_id, project_id))
        conn.execute("DELETE FROM html_project_versions WHERE project_id = ?", (project_id,))
        conn.commit()
        return cur.rowcount > 0

    @_db_locked
    def count_html_projects(self, guild_id: int) -> int:
        conn = self._require()
        return int(conn.execute("SELECT COUNT(*) AS c FROM html_projects WHERE guild_id = ?", (guild_id,)).fetchone()["c"])

    # --- XP / levels ---

    @_db_locked
    def add_xp(self, guild_id: int, user_id: int, amount: int, *, min_interval: float = 0.0) -> dict[str, Any] | None:
        """Grant XP (respecting a per-user cooldown). Returns the updated row, or None if on cooldown."""
        conn = self._require()
        now = time.time()
        row = conn.execute("SELECT * FROM member_xp WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)).fetchone()
        if row is not None and min_interval and now - float(row["last_xp_at"]) < min_interval:
            conn.execute(
                "UPDATE member_xp SET messages = messages + 1 WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)
            )
            conn.commit()
            return None
        if row is None:
            conn.execute(
                "INSERT INTO member_xp (guild_id, user_id, xp, level, messages, last_xp_at) VALUES (?, ?, ?, 0, 1, ?)",
                (guild_id, user_id, max(0, amount), now),
            )
        else:
            conn.execute(
                """UPDATE member_xp SET xp = MAX(0, xp + ?), messages = messages + 1, last_xp_at = ?
                   WHERE guild_id = ? AND user_id = ?""",
                (amount, now, guild_id, user_id),
            )
        conn.commit()
        out = conn.execute("SELECT * FROM member_xp WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)).fetchone()
        return dict(out) if out else None

    @_db_locked
    def set_xp(self, guild_id: int, user_id: int, xp: int, level: int) -> None:
        conn = self._require()
        conn.execute(
            """INSERT INTO member_xp (guild_id, user_id, xp, level, messages, last_xp_at) VALUES (?, ?, ?, ?, 0, 0)
               ON CONFLICT(guild_id, user_id) DO UPDATE SET xp = excluded.xp, level = excluded.level""",
            (guild_id, user_id, max(0, int(xp)), max(0, int(level))),
        )
        conn.commit()

    @_db_locked
    def set_level(self, guild_id: int, user_id: int, level: int) -> None:
        conn = self._require()
        conn.execute("UPDATE member_xp SET level = ? WHERE guild_id = ? AND user_id = ?", (int(level), guild_id, user_id))
        conn.commit()

    @_db_locked
    def get_xp(self, guild_id: int, user_id: int) -> dict[str, Any] | None:
        conn = self._require()
        row = conn.execute("SELECT * FROM member_xp WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)).fetchone()
        if row is None:
            return None
        out = dict(row)
        out["rank"] = int(
            conn.execute(
                "SELECT COUNT(*) AS c FROM member_xp WHERE guild_id = ? AND xp > ?", (guild_id, row["xp"])
            ).fetchone()["c"]
        ) + 1
        return out

    @_db_locked
    def xp_leaderboard(self, guild_id: int, limit: int = 10, offset: int = 0) -> list[dict[str, Any]]:
        conn = self._require()
        rows = conn.execute(
            "SELECT * FROM member_xp WHERE guild_id = ? ORDER BY xp DESC LIMIT ? OFFSET ?",
            (guild_id, max(1, min(limit, 50)), max(0, offset)),
        )
        return [dict(r) for r in rows.fetchall()]

    @_db_locked
    def reset_xp(self, guild_id: int, user_id: int | None = None) -> int:
        conn = self._require()
        if user_id is None:
            cur = conn.execute("DELETE FROM member_xp WHERE guild_id = ?", (guild_id,))
        else:
            cur = conn.execute("DELETE FROM member_xp WHERE guild_id = ? AND user_id = ?", (guild_id, user_id))
        conn.commit()
        return cur.rowcount

    # --- invite tracking ---

    @_db_locked
    def record_invite_join(self, guild_id: int, member_id: int, inviter_id: int, code: str) -> None:
        conn = self._require()
        conn.execute(
            """INSERT INTO invite_joins (guild_id, member_id, inviter_id, code, joined_at, has_left) VALUES (?, ?, ?, ?, ?, 0)
               ON CONFLICT(guild_id, member_id) DO UPDATE SET inviter_id = excluded.inviter_id,
                 code = excluded.code, joined_at = excluded.joined_at, has_left = 0""",
            (guild_id, member_id, inviter_id, code, time.time()),
        )
        conn.commit()

    @_db_locked
    def mark_invite_left(self, guild_id: int, member_id: int) -> None:
        conn = self._require()
        conn.execute("UPDATE invite_joins SET has_left = 1 WHERE guild_id = ? AND member_id = ?", (guild_id, member_id))
        conn.commit()

    @_db_locked
    def invite_stats(self, guild_id: int, inviter_id: int) -> dict[str, Any]:
        conn = self._require()
        row = conn.execute(
            """SELECT COUNT(*) AS total, COALESCE(SUM(has_left), 0) AS left_count FROM invite_joins
               WHERE guild_id = ? AND inviter_id = ?""",
            (guild_id, inviter_id),
        ).fetchone()
        recent = conn.execute(
            "SELECT member_id, code, joined_at, has_left FROM invite_joins WHERE guild_id = ? AND inviter_id = ? ORDER BY joined_at DESC LIMIT 10",
            (guild_id, inviter_id),
        ).fetchall()
        return {"total": int(row["total"]), "left": int(row["left_count"]), "recent": [dict(r) for r in recent]}

    @_db_locked
    def inviter_of(self, guild_id: int, member_id: int) -> dict[str, Any] | None:
        conn = self._require()
        row = conn.execute(
            "SELECT * FROM invite_joins WHERE guild_id = ? AND member_id = ?", (guild_id, member_id)
        ).fetchone()
        return dict(row) if row else None

    @_db_locked
    def invite_leaderboard(self, guild_id: int, limit: int = 10) -> list[dict[str, Any]]:
        conn = self._require()
        rows = conn.execute(
            """SELECT inviter_id, COUNT(*) AS total, COALESCE(SUM(has_left), 0) AS left_count FROM invite_joins
               WHERE guild_id = ? AND inviter_id != 0 GROUP BY inviter_id ORDER BY (total - left_count) DESC LIMIT ?""",
            (guild_id, max(1, min(limit, 25))),
        )
        return [dict(r) for r in rows.fetchall()]

    # --- modmail ---

    @_db_locked
    def get_modmail_thread(self, guild_id: int, user_id: int) -> dict[str, Any] | None:
        conn = self._require()
        row = conn.execute(
            "SELECT * FROM modmail_threads WHERE guild_id = ? AND user_id = ? AND open = 1", (guild_id, user_id)
        ).fetchone()
        return dict(row) if row else None

    @_db_locked
    def modmail_by_thread(self, thread_id: int) -> dict[str, Any] | None:
        conn = self._require()
        row = conn.execute("SELECT * FROM modmail_threads WHERE thread_id = ? AND open = 1", (thread_id,)).fetchone()
        return dict(row) if row else None

    @_db_locked
    def open_modmail_thread(self, guild_id: int, user_id: int, thread_id: int) -> None:
        conn = self._require()
        conn.execute(
            """INSERT INTO modmail_threads (guild_id, user_id, thread_id, open, created_at) VALUES (?, ?, ?, 1, ?)
               ON CONFLICT(guild_id, user_id) DO UPDATE SET thread_id = excluded.thread_id, open = 1,
                 created_at = excluded.created_at""",
            (guild_id, user_id, thread_id, time.time()),
        )
        conn.commit()

    @_db_locked
    def close_modmail_thread(self, thread_id: int) -> bool:
        conn = self._require()
        cur = conn.execute("UPDATE modmail_threads SET open = 0 WHERE thread_id = ?", (thread_id,))
        conn.commit()
        return cur.rowcount > 0

    @_db_locked
    def list_open_modmail(self, guild_id: int) -> list[dict[str, Any]]:
        conn = self._require()
        rows = conn.execute("SELECT * FROM modmail_threads WHERE guild_id = ? AND open = 1 ORDER BY created_at DESC", (guild_id,))
        return [dict(r) for r in rows.fetchall()]

    # --- role menus ---

    @_db_locked
    def add_role_menu(
        self,
        *,
        guild_id: int,
        channel_id: int,
        message_id: int,
        style: str,
        role_ids: list[int],
        created_by: int = 0,
    ) -> int:
        conn = self._require()
        cur = conn.execute(
            """
            INSERT INTO role_menus (guild_id, channel_id, message_id, style, role_ids_json, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (guild_id, channel_id, message_id, style, json.dumps([int(r) for r in role_ids]), created_by, time.time()),
        )
        conn.commit()
        return int(cur.lastrowid or 0)

    @_db_locked
    def list_role_menus(self, guild_id: int) -> list[dict[str, Any]]:
        conn = self._require()
        rows = conn.execute("SELECT * FROM role_menus WHERE guild_id = ? ORDER BY id DESC LIMIT 50", (guild_id,))
        return [dict(r) for r in rows.fetchall()]

    @_db_locked
    def get_role_menu(self, guild_id: int, menu_id: int) -> dict[str, Any] | None:
        conn = self._require()
        row = conn.execute("SELECT * FROM role_menus WHERE guild_id = ? AND id = ?", (guild_id, menu_id)).fetchone()
        return dict(row) if row else None

    @_db_locked
    def get_role_menu_by_message(self, guild_id: int, message_id: int) -> dict[str, Any] | None:
        conn = self._require()
        row = conn.execute(
            "SELECT * FROM role_menus WHERE guild_id = ? AND message_id = ?", (guild_id, message_id)
        ).fetchone()
        return dict(row) if row else None

    @_db_locked
    def delete_role_menu(self, guild_id: int, menu_id: int) -> bool:
        conn = self._require()
        cur = conn.execute("DELETE FROM role_menus WHERE guild_id = ? AND id = ?", (guild_id, menu_id))
        conn.commit()
        return cur.rowcount > 0

    # --- housekeeping ---

    @_db_locked
    def prune(self, *, conversations_days: int = 60, actions_days: int = 120, usage_days: int = 400) -> dict[str, int]:
        """Delete old rows so the DB (and every query on it) stays small and fast."""
        conn = self._require()
        now = time.time()
        out: dict[str, int] = {}
        for table, days, extra in (
            ("conversations", conversations_days, ""),
            ("action_log", actions_days, ""),
            ("usage_log", usage_days, ""),
            ("reminders", 30, " AND fired = 1"),
            ("scheduled_jobs", 30, " AND fired = 1"),
            ("temp_actions", 30, " AND fired = 1"),
        ):
            col = "due_at" if table in {"reminders", "scheduled_jobs", "temp_actions"} else "created_at"
            cur = conn.execute(f"DELETE FROM {table} WHERE {col} < ?{extra}", (now - days * 86400,))
            out[table] = cur.rowcount
        conn.execute("DELETE FROM recurring_posts WHERE active = 0 AND created_at < ?", (now - 30 * 86400,))
        conn.commit()
        return out

    @_db_locked
    def forget_guild(self, guild_id: int) -> int:
        """Wipe everything stored for a guild (used by the `wipe_server_data` tool)."""
        conn = self._require()
        tables = [
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")
        ]
        total = 0
        for t in tables:
            cols = {c[1] for c in conn.execute(f"PRAGMA table_info({t})")}
            if "guild_id" in cols:
                total += conn.execute(f"DELETE FROM {t} WHERE guild_id = ?", (guild_id,)).rowcount
        conn.commit()
        return total

    # --- rolling conversation summaries ---

    @_db_locked
    def get_summary(self, guild_id: int, channel_id: int) -> dict[str, Any] | None:
        conn = self._require()
        row = conn.execute(
            "SELECT summary, upto_created_at, updated_at FROM conversation_summaries "
            "WHERE guild_id = ? AND channel_id = ?",
            (guild_id, channel_id),
        ).fetchone()
        return dict(row) if row else None

    @_db_locked
    def set_summary(self, guild_id: int, channel_id: int, summary: str, upto_created_at: float) -> None:
        conn = self._require()
        conn.execute(
            """
            INSERT INTO conversation_summaries (guild_id, channel_id, summary, upto_created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, channel_id) DO UPDATE SET
                summary = excluded.summary,
                upto_created_at = excluded.upto_created_at,
                updated_at = excluded.updated_at
            """,
            (guild_id, channel_id, (summary or "")[:6000], float(upto_created_at), time.time()),
        )
        conn.commit()

    @_db_locked
    def turns_after(
        self,
        guild_id: int,
        channel_id: int,
        after: float,
        limit: int = 200,
        *,
        newest: bool = False,
    ) -> list[dict[str, Any]]:
        """Conversation turns newer than `after`, returned oldest first.

        newest=True keeps the most recent `limit` turns (what prompts need); the default
        keeps the oldest `limit` (what the summarizer needs).
        """
        conn = self._require()
        order = "DESC" if newest else "ASC"
        rows = conn.execute(
            f"""
            SELECT role, user_name, content, message_id, created_at FROM conversations
            WHERE guild_id = ? AND channel_id = ? AND created_at > ?
            ORDER BY created_at {order}, id {order} LIMIT ?
            """,
            (guild_id, channel_id, float(after), max(1, min(limit, 500))),
        ).fetchall()
        out = [dict(r) for r in rows]
        if newest:
            out.reverse()
        return out

    @_db_locked
    def count_turns_after(self, guild_id: int, channel_id: int, after: float) -> int:
        conn = self._require()
        row = conn.execute(
            "SELECT COUNT(*) AS c FROM conversations WHERE guild_id = ? AND channel_id = ? AND created_at > ?",
            (guild_id, channel_id, float(after)),
        ).fetchone()
        return int(row["c"] if row else 0)

    # --- recurring announcements ---

    @_db_locked
    def add_recurring(
        self,
        *,
        guild_id: int,
        channel_id: int,
        content: str,
        interval_seconds: int,
        next_due: float,
        created_by: int,
        created_by_name: str,
    ) -> int:
        conn = self._require()
        cur = conn.execute(
            """
            INSERT INTO recurring_posts
                (guild_id, channel_id, content, interval_seconds, next_due,
                 created_by, created_by_name, active, runs, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 1, 0, ?)
            """,
            (
                guild_id,
                channel_id,
                content[:1900],
                int(interval_seconds),
                float(next_due),
                created_by,
                (created_by_name or "")[:128],
                time.time(),
            ),
        )
        conn.commit()
        return int(cur.lastrowid or 0)

    @_db_locked
    def list_recurring(self, guild_id: int) -> list[dict[str, Any]]:
        conn = self._require()
        rows = conn.execute(
            "SELECT * FROM recurring_posts WHERE guild_id = ? AND active = 1 ORDER BY next_due ASC LIMIT 50",
            (guild_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    @_db_locked
    def count_recurring(self, guild_id: int) -> int:
        conn = self._require()
        return int(
            conn.execute(
                "SELECT COUNT(*) AS c FROM recurring_posts WHERE guild_id = ? AND active = 1",
                (guild_id,),
            ).fetchone()["c"]
        )

    @_db_locked
    def cancel_recurring(self, guild_id: int, post_id: int) -> bool:
        conn = self._require()
        cur = conn.execute(
            "UPDATE recurring_posts SET active = 0 WHERE guild_id = ? AND id = ? AND active = 1",
            (guild_id, post_id),
        )
        conn.commit()
        return cur.rowcount > 0

    @_db_locked
    def due_recurring(self, now: float, limit: int = 20) -> list[dict[str, Any]]:
        conn = self._require()
        rows = conn.execute(
            "SELECT * FROM recurring_posts WHERE active = 1 AND next_due <= ? ORDER BY next_due ASC LIMIT ?",
            (float(now), limit),
        ).fetchall()
        return [dict(r) for r in rows]

    @_db_locked
    def advance_recurring(self, post_id: int, next_due: float) -> None:
        conn = self._require()
        conn.execute(
            "UPDATE recurring_posts SET next_due = ?, runs = runs + 1 WHERE id = ?",
            (float(next_due), post_id),
        )
        conn.commit()

    @_db_locked
    def deactivate_recurring(self, post_id: int) -> None:
        conn = self._require()
        conn.execute("UPDATE recurring_posts SET active = 0 WHERE id = ?", (post_id,))
        conn.commit()

    # --- server templates ---

    @_db_locked
    def save_template(self, guild_id: int, name: str, data_json: Any, created_by: int) -> None:
        conn = self._require()
        if isinstance(data_json, (dict, list)):
            raw_json = json.dumps(data_json, ensure_ascii=False)
        else:
            raw_json = str(data_json or "{}")
        conn.execute(
            """
            INSERT INTO server_templates (guild_id, name, data_json, created_by, created_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, name) DO UPDATE SET
                data_json = excluded.data_json,
                created_by = excluded.created_by,
                created_at = excluded.created_at
            """,
            (guild_id, name.strip().lower()[:64], raw_json, created_by, time.time()),
        )
        conn.commit()

    @_db_locked
    def get_template(self, guild_id: int, name: str) -> dict[str, Any] | None:
        conn = self._require()
        row = conn.execute(
            "SELECT * FROM server_templates WHERE guild_id = ? AND name = ?",
            (guild_id, name.strip().lower()),
        ).fetchone()
        return dict(row) if row else None

    @_db_locked
    def list_templates(self, guild_id: int) -> list[dict[str, Any]]:
        conn = self._require()
        rows = conn.execute(
            "SELECT name, created_by, created_at, LENGTH(data_json) AS size FROM server_templates "
            "WHERE guild_id = ? ORDER BY created_at DESC",
            (guild_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    @_db_locked
    def delete_template(self, guild_id: int, name: str) -> bool:
        conn = self._require()
        cur = conn.execute(
            "DELETE FROM server_templates WHERE guild_id = ? AND name = ?",
            (guild_id, name.strip().lower()),
        )
        conn.commit()
        return cur.rowcount > 0

    # --- birthdays ---

    @_db_locked
    def set_birthday(self, guild_id: int, user_id: int, user_name: str, month: int, day: int) -> None:
        conn = self._require()
        conn.execute(
            """
            INSERT INTO birthdays (guild_id, user_id, user_name, month, day, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, user_id) DO UPDATE SET
                user_name = excluded.user_name,
                month = excluded.month,
                day = excluded.day
            """,
            (guild_id, user_id, (user_name or "")[:128], month, day, time.time()),
        )
        conn.commit()

    @_db_locked
    def remove_birthday(self, guild_id: int, user_id: int) -> bool:
        conn = self._require()
        cur = conn.execute(
            "DELETE FROM birthdays WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        )
        conn.commit()
        return cur.rowcount > 0

    @_db_locked
    def list_birthdays(self, guild_id: int, month: int | None = None) -> list[dict[str, Any]]:
        conn = self._require()
        if month:
            rows = conn.execute(
                "SELECT * FROM birthdays WHERE guild_id = ? AND month = ? ORDER BY day ASC LIMIT 100",
                (guild_id, month),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM birthdays WHERE guild_id = ? ORDER BY month ASC, day ASC LIMIT 200",
                (guild_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    @_db_locked
    def birthdays_on(self, guild_id: int, month: int, day: int) -> list[dict[str, Any]]:
        conn = self._require()
        rows = conn.execute(
            "SELECT * FROM birthdays WHERE guild_id = ? AND month = ? AND day = ?",
            (guild_id, month, day),
        ).fetchall()
        return [dict(r) for r in rows]

    @_db_locked
    def guilds_with_birthdays(self) -> list[int]:
        conn = self._require()
        rows = conn.execute("SELECT DISTINCT guild_id FROM birthdays").fetchall()
        return [int(r["guild_id"]) for r in rows]

    # --- quarantine ---

    @_db_locked
    def save_quarantine(
        self,
        guild_id: int,
        member_id: int,
        role_ids: list[int],
        reason: str = "",
        quarantined_by: int = 0,
    ) -> None:
        conn = self._require()
        conn.execute(
            """
            INSERT INTO quarantined_members (guild_id, member_id, role_ids_json, quarantined_at, reason, quarantined_by)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, member_id) DO UPDATE SET
                role_ids_json = excluded.role_ids_json,
                quarantined_at = excluded.quarantined_at,
                reason = excluded.reason,
                quarantined_by = excluded.quarantined_by
            """,
            (guild_id, member_id, json.dumps(role_ids), time.time(), (reason or "")[:300], quarantined_by),
        )
        conn.commit()

    @_db_locked
    def get_quarantine(self, guild_id: int, member_id: int) -> dict[str, Any] | None:
        conn = self._require()
        row = conn.execute(
            "SELECT * FROM quarantined_members WHERE guild_id = ? AND member_id = ?",
            (guild_id, member_id),
        ).fetchone()
        if not row:
            return None
        res = dict(row)
        try:
            res["role_ids"] = json.loads(res.get("role_ids_json") or "[]")
        except Exception:
            res["role_ids"] = []
        return res

    @_db_locked
    def delete_quarantine(self, guild_id: int, member_id: int) -> bool:
        conn = self._require()
        cur = conn.execute(
            "DELETE FROM quarantined_members WHERE guild_id = ? AND member_id = ?",
            (guild_id, member_id),
        )
        conn.commit()
        return cur.rowcount > 0

    @_db_locked
    def list_quarantined(self, guild_id: int) -> list[dict[str, Any]]:
        conn = self._require()
        rows = conn.execute(
            "SELECT * FROM quarantined_members WHERE guild_id = ? ORDER BY quarantined_at DESC LIMIT 50",
            (guild_id,),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["role_ids"] = json.loads(d.get("role_ids_json") or "[]")
            except Exception:
                d["role_ids"] = []
            out.append(d)
        return out

    # --- server lockdowns ---

    @_db_locked
    def save_lockdown(
        self,
        guild_id: int,
        channel_ids: list[int],
        reason: str = "",
        locked_by: int = 0,
    ) -> None:
        conn = self._require()
        conn.execute(
            """
            INSERT INTO server_lockdowns (guild_id, locked_channels_json, locked_at, reason, locked_by)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                locked_channels_json = excluded.locked_channels_json,
                locked_at = excluded.locked_at,
                reason = excluded.reason,
                locked_by = excluded.locked_by
            """,
            (guild_id, json.dumps(channel_ids), time.time(), (reason or "")[:300], locked_by),
        )
        conn.commit()

    @_db_locked
    def get_lockdown(self, guild_id: int) -> dict[str, Any] | None:
        conn = self._require()
        row = conn.execute(
            "SELECT * FROM server_lockdowns WHERE guild_id = ?",
            (guild_id,),
        ).fetchone()
        if not row:
            return None
        res = dict(row)
        try:
            res["channel_ids"] = json.loads(res.get("locked_channels_json") or "[]")
        except Exception:
            res["channel_ids"] = []
        return res

    @_db_locked
    def delete_lockdown(self, guild_id: int) -> bool:
        conn = self._require()
        cur = conn.execute(
            "DELETE FROM server_lockdowns WHERE guild_id = ?",
            (guild_id,),
        )
        conn.commit()
        return cur.rowcount > 0

    # --- server FAQs ---

    @_db_locked
    def create_faq(
        self,
        guild_id: int,
        topic: str,
        question: str,
        answer: str,
        created_by: int = 0,
    ) -> int:
        conn = self._require()
        clean_topic = topic.strip().lower()[:64]
        cur = conn.execute(
            """
            INSERT INTO server_faqs (guild_id, topic, question, answer, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, topic) DO UPDATE SET
                question = excluded.question,
                answer = excluded.answer,
                created_by = excluded.created_by,
                created_at = excluded.created_at
            """,
            (guild_id, clean_topic, question.strip()[:200], answer.strip()[:2000], created_by, time.time()),
        )
        conn.commit()
        row = conn.execute(
            "SELECT id FROM server_faqs WHERE guild_id = ? AND topic = ?", (guild_id, clean_topic)
        ).fetchone()
        return int(row["id"]) if row else int(cur.lastrowid or 0)

    @_db_locked
    def get_faq(self, guild_id: int, topic: str) -> dict[str, Any] | None:
        conn = self._require()
        clean_topic = topic.strip().lower()[:64]
        row = conn.execute(
            "SELECT * FROM server_faqs WHERE guild_id = ? AND topic = ?",
            (guild_id, clean_topic),
        ).fetchone()
        return dict(row) if row else None

    @_db_locked
    def list_faqs(self, guild_id: int) -> list[dict[str, Any]]:
        conn = self._require()
        rows = conn.execute(
            "SELECT id, topic, question, answer, created_by, created_at FROM server_faqs WHERE guild_id = ? ORDER BY topic ASC LIMIT 100",
            (guild_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    @_db_locked
    def delete_faq(self, guild_id: int, topic: str) -> bool:
        conn = self._require()
        clean_topic = topic.strip().lower()[:64]
        cur = conn.execute(
            "DELETE FROM server_faqs WHERE guild_id = ? AND topic = ?",
            (guild_id, clean_topic),
        )
        conn.commit()
        return cur.rowcount > 0

    # --- memory search ---

    @_db_locked
    def search_memories(self, guild_id: int, query: str, limit: int = 20) -> list[dict[str, Any]]:
        conn = self._require()
        needle = query.strip().lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        q = f"%{needle}%"
        rows = conn.execute(
            "SELECT id, content, created_by, created_by_name, created_at FROM memories "
            "WHERE guild_id = ? AND LOWER(content) LIKE ? ESCAPE '\\' ORDER BY created_at DESC LIMIT ?",
            (guild_id, q, max(1, min(limit, 100))),
        ).fetchall()
        return [dict(r) for r in rows]



db = BotDB()

