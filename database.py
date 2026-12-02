from __future__ import annotations

import sqlite3
import os
import threading
import contextlib
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
_instance: "DatabaseManager | None" = None


def _resolve_db_path(db_path: str | None = None) -> str:
    raw = (db_path or os.getenv("DATABASE_PATH") or "zerox.db").strip()
    path = Path(raw)
    if not path.is_absolute():
        path = _ROOT / path
    return str(path)


def get_db() -> "DatabaseManager":
    """Shared database used by the bot and all cogs."""
    global _instance
    if _instance is None:
        _instance = DatabaseManager()
    return _instance


class DatabaseManager:
    """Thread-safe SQLite wrapper for all ZeroX persistent state."""

    def __init__(self, db_path: str | None = None):
        self.db_path = _resolve_db_path(db_path)
        self._lock = threading.Lock()
        self.init_db()

    @contextlib.contextmanager
    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=10)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA foreign_keys=ON")
            with conn:
                yield conn
        finally:
            conn.close()

    def init_db(self):
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()

            # Per-guild configuration (member role gate, channels, automod tuning)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS guild_config (
                    guild_id INTEGER PRIMARY KEY,
                    member_role_id INTEGER,
                    report_channel_id INTEGER,
                    mod_log_channel_id INTEGER,
                    muted_role_id INTEGER,
                    automod_enabled INTEGER NOT NULL DEFAULT 1,
                    automod_whole_word INTEGER NOT NULL DEFAULT 1,
                    automod_timeout_threshold INTEGER NOT NULL DEFAULT 3,
                    automod_kick_threshold INTEGER NOT NULL DEFAULT 5
                )
            """)

            # Upgrade older databases in place without deleting guild settings.
            existing_config_columns = {
                row[1] for row in cursor.execute("PRAGMA table_info(guild_config)")
            }
            config_migrations = {
                "report_channel_id": "INTEGER",
                "mod_log_channel_id": "INTEGER",
                "muted_role_id": "INTEGER",
                "automod_enabled": "INTEGER NOT NULL DEFAULT 1",
                "automod_whole_word": "INTEGER NOT NULL DEFAULT 1",
                "automod_timeout_threshold": "INTEGER NOT NULL DEFAULT 3",
                "automod_kick_threshold": "INTEGER NOT NULL DEFAULT 5",
                "autorole_id": "INTEGER",
                "welcome_channel_id": "INTEGER",
                "welcome_message": "TEXT",
                # 1 once the staff roles + #reports have been set up for this server
                "onboarded": "INTEGER NOT NULL DEFAULT 0",
            }
            for column, definition in config_migrations.items():
                if column not in existing_config_columns:
                    cursor.execute(
                        f"ALTER TABLE guild_config ADD COLUMN {column} {definition}"
                    )

            # Cached bot-tier role ids (self-healing: re-resolved by name if stale)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS guild_roles (
                    guild_id INTEGER PRIMARY KEY,
                    mod_role_id INTEGER,
                    admin_role_id INTEGER,
                    controller_role_id INTEGER
                )
            """)

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS blocked_words (
                    guild_id INTEGER,
                    word TEXT,
                    PRIMARY KEY (guild_id, word)
                )
            """)

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS warnings (
                    warn_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    guild_id INTEGER,
                    user_id INTEGER,
                    reason TEXT,
                    moderator_id INTEGER,
                    timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_warnings_guild_user ON warnings(guild_id, user_id)"
            )

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS mutes (
                    guild_id INTEGER,
                    user_id INTEGER,
                    unmute_at TEXT,
                    PRIMARY KEY (guild_id, user_id)
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_mutes_unmute_at ON mutes(unmute_at)"
            )

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS reports (
                    report_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    guild_id INTEGER,
                    reporter_id INTEGER,
                    target_id INTEGER,
                    reason TEXT,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    resolved INTEGER NOT NULL DEFAULT 0,
                    resolved_by INTEGER,
                    resolved_at DATETIME
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_reports_guild_resolved ON reports(guild_id, resolved)"
            )

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS reminders (
                    reminder_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    guild_id INTEGER,
                    channel_id INTEGER,
                    user_id INTEGER,
                    message TEXT,
                    remind_at TEXT
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_reminders_due ON reminders(remind_at)"
            )

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS afk (
                    guild_id INTEGER,
                    user_id INTEGER,
                    message TEXT,
                    since TEXT,
                    PRIMARY KEY (guild_id, user_id)
                )
            """)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS tags (
                    guild_id INTEGER,
                    name TEXT,
                    content TEXT,
                    owner_id INTEGER,
                    PRIMARY KEY (guild_id, name)
                )
            """)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS notes (
                    note_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    guild_id INTEGER,
                    user_id INTEGER,
                    author_id INTEGER,
                    note TEXT,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS suggestions (
                    suggestion_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    guild_id INTEGER,
                    user_id INTEGER,
                    text TEXT,
                    status TEXT NOT NULL DEFAULT 'open',
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS giveaways (
                    giveaway_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    guild_id INTEGER,
                    channel_id INTEGER,
                    message_id INTEGER,
                    prize TEXT,
                    winners INTEGER NOT NULL DEFAULT 1,
                    end_at TEXT,
                    ended INTEGER NOT NULL DEFAULT 0
                )
            """)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS automod_ignore (
                    guild_id INTEGER,
                    channel_id INTEGER,
                    PRIMARY KEY (guild_id, channel_id)
                )
            """)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS lockdown_channels (
                    guild_id INTEGER,
                    channel_id INTEGER,
                    PRIMARY KEY (guild_id, channel_id)
                )
            """)

            conn.commit()

    # ---------------- Guild config ----------------

    def _get_config_row(self, guild_id: int) -> dict:
        with self._lock, self._connect() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM guild_config WHERE guild_id = ?", (guild_id,))
            row = cursor.fetchone()
            if row:
                return dict(row)
            cursor.execute("INSERT INTO guild_config (guild_id) VALUES (?)", (guild_id,))
            conn.commit()
            cursor.execute("SELECT * FROM guild_config WHERE guild_id = ?", (guild_id,))
            return dict(cursor.fetchone())

    def _set_config_field(self, guild_id: int, field: str, value):
        self._get_config_row(guild_id)  # ensure row exists
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                f"UPDATE guild_config SET {field} = ? WHERE guild_id = ?", (value, guild_id)
            )
            conn.commit()

    def is_onboarded(self, guild_id: int) -> bool:
        return bool(self._get_config_row(guild_id).get("onboarded"))

    def set_onboarded(self, guild_id: int, value: bool = True):
        self._set_config_field(guild_id, "onboarded", 1 if value else 0)

    def set_member_role(self, guild_id: int, role_id):
        self._set_config_field(guild_id, "member_role_id", role_id)

    def get_member_role(self, guild_id: int):
        return self._get_config_row(guild_id).get("member_role_id")

    def set_report_channel(self, guild_id: int, channel_id):
        self._set_config_field(guild_id, "report_channel_id", channel_id)

    def get_report_channel(self, guild_id: int):
        return self._get_config_row(guild_id).get("report_channel_id")

    def set_mod_log_channel(self, guild_id: int, channel_id):
        self._set_config_field(guild_id, "mod_log_channel_id", channel_id)

    def get_mod_log_channel(self, guild_id: int):
        return self._get_config_row(guild_id).get("mod_log_channel_id")

    def set_muted_role(self, guild_id: int, role_id):
        self._set_config_field(guild_id, "muted_role_id", role_id)

    def get_muted_role(self, guild_id: int):
        return self._get_config_row(guild_id).get("muted_role_id")

    def get_automod_settings(self, guild_id: int) -> dict:
        row = self._get_config_row(guild_id)
        return {
            "enabled": bool(row.get("automod_enabled", 1)),
            "whole_word": bool(row.get("automod_whole_word", 1)),
            "timeout_threshold": row.get("automod_timeout_threshold", 3),
            "kick_threshold": row.get("automod_kick_threshold", 5),
        }

    def set_automod_enabled(self, guild_id: int, enabled: bool):
        self._set_config_field(guild_id, "automod_enabled", int(enabled))

    def set_automod_whole_word(self, guild_id: int, enabled: bool):
        self._set_config_field(guild_id, "automod_whole_word", int(enabled))

    def set_automod_thresholds(self, guild_id: int, timeout_at: int, kick_at: int):
        self._get_config_row(guild_id)
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE guild_config SET automod_timeout_threshold = ?, automod_kick_threshold = ? WHERE guild_id = ?",
                (timeout_at, kick_at, guild_id),
            )
            conn.commit()

    def set_autorole(self, guild_id: int, role_id):
        self._set_config_field(guild_id, "autorole_id", role_id)

    def get_autorole(self, guild_id: int):
        return self._get_config_row(guild_id).get("autorole_id")

    def set_welcome_channel(self, guild_id: int, channel_id):
        self._set_config_field(guild_id, "welcome_channel_id", channel_id)

    def get_welcome_channel(self, guild_id: int):
        return self._get_config_row(guild_id).get("welcome_channel_id")

    def set_welcome_message(self, guild_id: int, message):
        self._set_config_field(guild_id, "welcome_message", message)

    def get_welcome_message(self, guild_id: int):
        return self._get_config_row(guild_id).get("welcome_message")

    # ---------------- Cached tier roles ----------------

    def get_guild_roles(self, guild_id: int):
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT mod_role_id, admin_role_id, controller_role_id FROM guild_roles WHERE guild_id = ?",
                (guild_id,),
            )
            return cursor.fetchone()

    def set_guild_roles(self, guild_id: int, mod_role_id, admin_role_id, controller_role_id):
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO guild_roles (guild_id, mod_role_id, admin_role_id, controller_role_id)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(guild_id) DO UPDATE SET
                    mod_role_id = excluded.mod_role_id,
                    admin_role_id = excluded.admin_role_id,
                    controller_role_id = excluded.controller_role_id
            """, (guild_id, mod_role_id, admin_role_id, controller_role_id))
            conn.commit()

    # ---------------- Blocked words ----------------

    def add_blocked_word(self, guild_id: int, word: str) -> bool:
        word = word.strip().lower()
        try:
            with self._lock, self._connect() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "INSERT INTO blocked_words (guild_id, word) VALUES (?, ?)",
                    (guild_id, word),
                )
                conn.commit()
            return True
        except sqlite3.IntegrityError:
            return False

    def remove_blocked_word(self, guild_id: int, word: str) -> bool:
        word = word.strip().lower()
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM blocked_words WHERE guild_id = ? AND word = ?", (guild_id, word)
            )
            conn.commit()
            return cursor.rowcount > 0

    def get_blocked_words(self, guild_id: int) -> list:
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT word FROM blocked_words WHERE guild_id = ?", (guild_id,))
            return [row[0] for row in cursor.fetchall()]

    # ---------------- Warnings ----------------

    def add_warning(self, guild_id: int, user_id: int, reason: str, moderator_id: int) -> int:
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO warnings (guild_id, user_id, reason, moderator_id) VALUES (?, ?, ?, ?)",
                (guild_id, user_id, reason, moderator_id),
            )
            conn.commit()
        return self.get_warning_count(guild_id, user_id)

    def get_warnings(self, guild_id: int, user_id: int) -> list:
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT warn_id, reason, moderator_id, timestamp
                FROM warnings WHERE guild_id = ? AND user_id = ?
                ORDER BY timestamp DESC
            """, (guild_id, user_id))
            return [
                {"warn_id": r[0], "reason": r[1], "moderator_id": r[2], "timestamp": r[3]}
                for r in cursor.fetchall()
            ]

    def get_warning_count(self, guild_id: int, user_id: int) -> int:
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT COUNT(*) FROM warnings WHERE guild_id = ? AND user_id = ?",
                (guild_id, user_id),
            )
            return cursor.fetchone()[0]

    def clear_warnings(self, guild_id: int, user_id: int) -> int:
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM warnings WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)
            )
            conn.commit()
            return cursor.rowcount

    # ---------------- Mutes (custom Muted role, long-duration) ----------------

    def add_mute(self, guild_id: int, user_id: int, unmute_at_iso: str):
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO mutes (guild_id, user_id, unmute_at) VALUES (?, ?, ?)
                ON CONFLICT(guild_id, user_id) DO UPDATE SET unmute_at = excluded.unmute_at
            """, (guild_id, user_id, unmute_at_iso))
            conn.commit()

    def remove_mute(self, guild_id: int, user_id: int):
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM mutes WHERE guild_id = ? AND user_id = ?", (guild_id, user_id))
            conn.commit()

    def get_expired_mutes(self, now_iso: str) -> list:
        from datetime import datetime, timezone

        try:
            now = datetime.fromisoformat(now_iso)
        except ValueError:
            now = datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)

        expired = []
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT guild_id, user_id, unmute_at FROM mutes")
            rows = cursor.fetchall()
        for guild_id, user_id, unmute_at in rows:
            try:
                when = datetime.fromisoformat(str(unmute_at))
            except (TypeError, ValueError):
                expired.append((guild_id, user_id))
                continue
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            if when <= now:
                expired.append((guild_id, user_id))
        return expired

    # ---------------- Reports ----------------

    def add_report(self, guild_id: int, reporter_id: int, target_id: int, reason: str) -> int:
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO reports (guild_id, reporter_id, target_id, reason) VALUES (?, ?, ?, ?)",
                (guild_id, reporter_id, target_id, reason),
            )
            conn.commit()
            return cursor.lastrowid

    def get_open_reports(self, guild_id: int) -> list:
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT report_id, reporter_id, target_id, reason, created_at
                FROM reports WHERE guild_id = ? AND resolved = 0
                ORDER BY created_at ASC
            """, (guild_id,))
            return cursor.fetchall()

    def resolve_report(self, guild_id: int, report_id: int, resolved_by: int) -> bool:
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE reports SET resolved = 1, resolved_by = ?, resolved_at = CURRENT_TIMESTAMP
                WHERE guild_id = ? AND report_id = ? AND resolved = 0
            """, (resolved_by, guild_id, report_id))
            conn.commit()
            return cursor.rowcount > 0

    # ---------------- Reminders ----------------

    def add_reminder(
        self,
        guild_id: int,
        channel_id: int,
        user_id: int,
        message: str,
        remind_at_iso: str,
    ) -> int:
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO reminders (guild_id, channel_id, user_id, message, remind_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (guild_id, channel_id, user_id, message, remind_at_iso),
            )
            conn.commit()
            return cursor.lastrowid

    def get_due_reminders(self, now_iso: str) -> list:
        from datetime import datetime, timezone

        try:
            now = datetime.fromisoformat(now_iso)
        except ValueError:
            now = datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)

        due = []
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT reminder_id, guild_id, channel_id, user_id, message, remind_at
                FROM reminders
                """
            )
            rows = cursor.fetchall()
        for reminder_id, guild_id, channel_id, user_id, message, remind_at in rows:
            try:
                when = datetime.fromisoformat(str(remind_at))
            except (TypeError, ValueError):
                due.append((reminder_id, guild_id, channel_id, user_id, message))
                continue
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            if when <= now:
                due.append((reminder_id, guild_id, channel_id, user_id, message))
        return due

    def remove_reminder(self, reminder_id: int):
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM reminders WHERE reminder_id = ?", (reminder_id,))
            conn.commit()

    def delete_warning(self, guild_id: int, warn_id: int) -> bool:
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM warnings WHERE guild_id = ? AND warn_id = ?",
                (guild_id, warn_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    def set_afk(self, guild_id: int, user_id: int, message: str, since: str):
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO afk (guild_id, user_id, message, since) VALUES (?, ?, ?, ?)
                ON CONFLICT(guild_id, user_id) DO UPDATE SET message = excluded.message, since = excluded.since
                """,
                (guild_id, user_id, message, since),
            )
            conn.commit()

    def get_afk(self, guild_id: int, user_id: int):
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT message, since FROM afk WHERE guild_id = ? AND user_id = ?",
                (guild_id, user_id),
            )
            return cursor.fetchone()

    def clear_afk(self, guild_id: int, user_id: int) -> bool:
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM afk WHERE guild_id = ? AND user_id = ?", (guild_id, user_id))
            conn.commit()
            return cursor.rowcount > 0

    def set_tag(self, guild_id: int, name: str, content: str, owner_id: int) -> bool:
        name = name.strip().lower()
        try:
            with self._lock, self._connect() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "INSERT INTO tags (guild_id, name, content, owner_id) VALUES (?, ?, ?, ?)",
                    (guild_id, name, content, owner_id),
                )
                conn.commit()
            return True
        except sqlite3.IntegrityError:
            return False

    def get_tag(self, guild_id: int, name: str):
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT content, owner_id FROM tags WHERE guild_id = ? AND name = ?",
                (guild_id, name.strip().lower()),
            )
            return cursor.fetchone()

    def delete_tag(self, guild_id: int, name: str) -> bool:
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM tags WHERE guild_id = ? AND name = ?",
                (guild_id, name.strip().lower()),
            )
            conn.commit()
            return cursor.rowcount > 0

    def list_tags(self, guild_id: int) -> list:
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT name FROM tags WHERE guild_id = ? ORDER BY name", (guild_id,))
            return [row[0] for row in cursor.fetchall()]

    def add_note(self, guild_id: int, user_id: int, author_id: int, note: str) -> int:
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO notes (guild_id, user_id, author_id, note) VALUES (?, ?, ?, ?)",
                (guild_id, user_id, author_id, note),
            )
            conn.commit()
            return cursor.lastrowid

    def get_notes(self, guild_id: int, user_id: int) -> list:
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT note_id, author_id, note, created_at
                FROM notes WHERE guild_id = ? AND user_id = ?
                ORDER BY note_id DESC
                """,
                (guild_id, user_id),
            )
            return cursor.fetchall()

    def delete_note(self, guild_id: int, note_id: int) -> bool:
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM notes WHERE guild_id = ? AND note_id = ?",
                (guild_id, note_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    def add_suggestion(self, guild_id: int, user_id: int, text: str) -> int:
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO suggestions (guild_id, user_id, text) VALUES (?, ?, ?)",
                (guild_id, user_id, text),
            )
            conn.commit()
            return cursor.lastrowid

    def list_suggestions(self, guild_id: int, status: str = "open") -> list:
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT suggestion_id, user_id, text, status, created_at
                FROM suggestions WHERE guild_id = ? AND status = ?
                ORDER BY suggestion_id DESC
                """,
                (guild_id, status),
            )
            return cursor.fetchall()

    def set_suggestion_status(self, guild_id: int, suggestion_id: int, status: str) -> bool:
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE suggestions SET status = ? WHERE guild_id = ? AND suggestion_id = ?",
                (status, guild_id, suggestion_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    def add_giveaway(self, guild_id: int, channel_id: int, message_id: int, prize: str, winners: int, end_at: str) -> int:
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO giveaways (guild_id, channel_id, message_id, prize, winners, end_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (guild_id, channel_id, message_id, prize, winners, end_at),
            )
            conn.commit()
            return cursor.lastrowid

    def get_due_giveaways(self, now_iso: str) -> list:
        from datetime import datetime, timezone

        try:
            now = datetime.fromisoformat(now_iso)
        except ValueError:
            now = datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        due = []
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT giveaway_id, guild_id, channel_id, message_id, prize, winners, end_at
                FROM giveaways WHERE ended = 0
                """
            )
            rows = cursor.fetchall()
        for row in rows:
            try:
                when = datetime.fromisoformat(str(row[6]))
            except (TypeError, ValueError):
                due.append(row[:6])
                continue
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            if when <= now:
                due.append(row[:6])
        return due

    def get_giveaway(self, giveaway_id: int):
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT giveaway_id, guild_id, channel_id, message_id, prize, winners, ended
                FROM giveaways WHERE giveaway_id = ?
                """,
                (giveaway_id,),
            )
            return cursor.fetchone()

    def end_giveaway(self, giveaway_id: int):
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("UPDATE giveaways SET ended = 1 WHERE giveaway_id = ?", (giveaway_id,))
            conn.commit()

    def ignore_automod_channel(self, guild_id: int, channel_id: int) -> bool:
        try:
            with self._lock, self._connect() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "INSERT INTO automod_ignore (guild_id, channel_id) VALUES (?, ?)",
                    (guild_id, channel_id),
                )
                conn.commit()
            return True
        except sqlite3.IntegrityError:
            return False

    def unignore_automod_channel(self, guild_id: int, channel_id: int) -> bool:
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM automod_ignore WHERE guild_id = ? AND channel_id = ?",
                (guild_id, channel_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    def is_automod_ignored(self, guild_id: int, channel_id: int) -> bool:
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT 1 FROM automod_ignore WHERE guild_id = ? AND channel_id = ?",
                (guild_id, channel_id),
            )
            return cursor.fetchone() is not None

    def get_ignored_channels(self, guild_id: int) -> list:
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT channel_id FROM automod_ignore WHERE guild_id = ?",
                (guild_id,),
            )
            return [row[0] for row in cursor.fetchall()]

    def add_lockdown_channel(self, guild_id: int, channel_id: int):
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT OR IGNORE INTO lockdown_channels (guild_id, channel_id) VALUES (?, ?)",
                (guild_id, channel_id),
            )
            conn.commit()

    def get_lockdown_channels(self, guild_id: int) -> list:
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT channel_id FROM lockdown_channels WHERE guild_id = ?",
                (guild_id,),
            )
            return [row[0] for row in cursor.fetchall()]

    def clear_lockdown(self, guild_id: int):
        with self._lock, self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM lockdown_channels WHERE guild_id = ?", (guild_id,))
            conn.commit()
