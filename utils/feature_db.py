"""Storage for the all-in-one feature pack (safety, economy+, engagement, toolkit) in zerox.db.

Small helpers over the same SQLite file the rest of the non-AI bot uses. Coin movements go through
`coins()` so they share the economy's lock and run in one transaction (no double spending).
"""

from __future__ import annotations

import json
import time
from contextlib import contextmanager
from typing import Any, Iterator

from database import get_db
from utils import economy_db as eco

_db = get_db()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS zx_kv (guild_id INTEGER NOT NULL, key TEXT NOT NULL, value TEXT, PRIMARY KEY (guild_id, key));
CREATE TABLE IF NOT EXISTS zx_tempbans (guild_id INTEGER NOT NULL, user_id INTEGER NOT NULL, until REAL NOT NULL, reason TEXT,
    PRIMARY KEY (guild_id, user_id));
CREATE TABLE IF NOT EXISTS zx_activity (guild_id INTEGER NOT NULL, user_id INTEGER NOT NULL, day TEXT NOT NULL,
    messages INTEGER NOT NULL DEFAULT 0, voice_min INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (guild_id, user_id, day));
CREATE TABLE IF NOT EXISTS zx_guild_daily (guild_id INTEGER NOT NULL, day TEXT NOT NULL, joins INTEGER NOT NULL DEFAULT 0,
    leaves INTEGER NOT NULL DEFAULT 0, messages INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (guild_id, day));
CREATE TABLE IF NOT EXISTS zx_profiles (guild_id INTEGER NOT NULL, user_id INTEGER NOT NULL, bio TEXT, rep INTEGER NOT NULL DEFAULT 0,
    last_rep REAL NOT NULL DEFAULT 0, PRIMARY KEY (guild_id, user_id));
CREATE TABLE IF NOT EXISTS zx_user_tz (user_id INTEGER PRIMARY KEY, tz TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS zx_items (guild_id INTEGER NOT NULL, user_id INTEGER NOT NULL, item TEXT NOT NULL, qty INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, user_id, item));
CREATE TABLE IF NOT EXISTS zx_effects (guild_id INTEGER NOT NULL, user_id INTEGER NOT NULL, effect TEXT NOT NULL, until REAL NOT NULL,
    PRIMARY KEY (guild_id, user_id, effect));
CREATE TABLE IF NOT EXISTS zx_pets (guild_id INTEGER NOT NULL, user_id INTEGER NOT NULL, kind TEXT NOT NULL, name TEXT NOT NULL,
    level INTEGER NOT NULL DEFAULT 1, xp INTEGER NOT NULL DEFAULT 0, fed_at REAL NOT NULL, played_at REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, user_id));
CREATE TABLE IF NOT EXISTS zx_lottery (guild_id INTEGER NOT NULL, user_id INTEGER NOT NULL, tickets INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, user_id));
CREATE TABLE IF NOT EXISTS zx_quests (guild_id INTEGER NOT NULL, user_id INTEGER NOT NULL, day TEXT NOT NULL, data TEXT NOT NULL,
    PRIMARY KEY (guild_id, user_id));
CREATE TABLE IF NOT EXISTS zx_backups (id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL, name TEXT NOT NULL,
    created REAL NOT NULL, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS zx_events (id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL, channel_id INTEGER NOT NULL,
    message_id INTEGER, title TEXT NOT NULL, description TEXT, start REAL NOT NULL, creator_id INTEGER NOT NULL,
    reminded INTEGER NOT NULL DEFAULT 0, rsvps TEXT NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS zx_giveaways (id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL, channel_id INTEGER NOT NULL,
    message_id INTEGER, prize TEXT NOT NULL, winners INTEGER NOT NULL, ends REAL NOT NULL, req_role INTEGER, bonus_role INTEGER,
    host_id INTEGER NOT NULL, ended INTEGER NOT NULL DEFAULT 0, entrants TEXT NOT NULL DEFAULT '[]', winner_ids TEXT NOT NULL DEFAULT '[]');
CREATE TABLE IF NOT EXISTS zx_feeds (id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL, kind TEXT NOT NULL,
    source TEXT NOT NULL, label TEXT, channel_id INTEGER NOT NULL, message TEXT, seen TEXT NOT NULL DEFAULT '[]', primed INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS zx_appeals (id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
    text TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open', created REAL NOT NULL);
"""

_ready = False


def _ensure() -> None:
    global _ready
    if _ready:
        return
    with _db._lock, _db._connect() as conn:
        conn.executescript(_SCHEMA)
    _ready = True


@contextmanager
def tx() -> Iterator[Any]:
    """One locked transaction (commits on success, rolls back on error)."""
    _ensure()
    eco._ensure()
    with _db._lock, _db._connect() as conn:
        conn.row_factory = _dict_row
        yield conn


def _dict_row(cursor: Any, row: tuple) -> dict[str, Any]:
    return {d[0]: row[i] for i, d in enumerate(cursor.description)}


def q(sql: str, params: tuple = ()) -> list[dict[str, Any]]:
    with tx() as conn:
        return conn.execute(sql, params).fetchall()


def one(sql: str, params: tuple = ()) -> dict[str, Any] | None:
    rows = q(sql, params)
    return rows[0] if rows else None


def x(sql: str, params: tuple = ()) -> int:
    """Run a write; returns lastrowid."""
    with tx() as conn:
        return conn.execute(sql, params).lastrowid or 0


# ---------- per-guild settings ----------

def kv_get(guild_id: int, key: str, default: Any = None) -> Any:
    row = one("SELECT value FROM zx_kv WHERE guild_id = ? AND key = ?", (guild_id, key))
    if row is None or row["value"] is None:
        return default
    try:
        return json.loads(row["value"])
    except json.JSONDecodeError:
        return default


def kv_set(guild_id: int, key: str, value: Any) -> None:
    if value is None:
        x("DELETE FROM zx_kv WHERE guild_id = ? AND key = ?", (guild_id, key))
    else:
        x("INSERT INTO zx_kv (guild_id, key, value) VALUES (?, ?, ?) ON CONFLICT(guild_id, key) DO UPDATE SET value = excluded.value",
          (guild_id, key, json.dumps(value)))


def kv_guilds(key: str) -> list[tuple[int, Any]]:
    out = []
    for r in q("SELECT guild_id, value FROM zx_kv WHERE key = ?", (key,)):
        try:
            out.append((int(r["guild_id"]), json.loads(r["value"])))
        except (TypeError, json.JSONDecodeError):
            pass
    return out


# ---------- coins ----------

def wallet(conn: Any, guild_id: int, user_id: int) -> int:
    conn.execute("INSERT OR IGNORE INTO eco_accounts (guild_id, user_id) VALUES (?, ?)", (guild_id, user_id))
    return int(conn.execute("SELECT wallet FROM eco_accounts WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)).fetchone()["wallet"])


def move(conn: Any, guild_id: int, user_id: int, delta: int) -> int:
    """Change a wallet inside an open transaction; refuses to go below zero."""
    new = wallet(conn, guild_id, user_id) + int(delta)
    if new < 0:
        raise eco.EconomyError("not enough coins in your wallet")
    conn.execute("UPDATE eco_accounts SET wallet = ? WHERE guild_id = ? AND user_id = ?", (new, guild_id, user_id))
    return new


def pay(guild_id: int, user_id: int, delta: int) -> int:
    with tx() as conn:
        return move(conn, guild_id, user_id, delta)


# ---------- items & effects ----------

def item_qty(conn: Any, guild_id: int, user_id: int, item: str) -> int:
    r = conn.execute("SELECT qty FROM zx_items WHERE guild_id = ? AND user_id = ? AND item = ?", (guild_id, user_id, item)).fetchone()
    return int(r["qty"]) if r else 0


def give_item(conn: Any, guild_id: int, user_id: int, item: str, qty: int) -> int:
    new = item_qty(conn, guild_id, user_id, item) + int(qty)
    if new < 0:
        raise eco.EconomyError(f"you don't have enough **{item}**")
    conn.execute("INSERT INTO zx_items (guild_id, user_id, item, qty) VALUES (?, ?, ?, ?) "
                 "ON CONFLICT(guild_id, user_id, item) DO UPDATE SET qty = excluded.qty", (guild_id, user_id, item, new))
    conn.execute("DELETE FROM zx_items WHERE qty <= 0")
    return new


def items(guild_id: int, user_id: int) -> dict[str, int]:
    return {r["item"]: int(r["qty"]) for r in q("SELECT item, qty FROM zx_items WHERE guild_id = ? AND user_id = ? ORDER BY item",
                                                 (guild_id, user_id))}


def set_effect(guild_id: int, user_id: int, effect: str, seconds: float) -> None:
    x("INSERT INTO zx_effects (guild_id, user_id, effect, until) VALUES (?, ?, ?, ?) "
      "ON CONFLICT(guild_id, user_id, effect) DO UPDATE SET until = excluded.until", (guild_id, user_id, effect, time.time() + seconds))


def has_effect(guild_id: int, user_id: int, effect: str) -> bool:
    r = one("SELECT until FROM zx_effects WHERE guild_id = ? AND user_id = ? AND effect = ?", (guild_id, user_id, effect))
    return bool(r and r["until"] > time.time())


def consume_effect(guild_id: int, user_id: int, effect: str) -> bool:
    """Use up an effect once (e.g. a padlock). True if one was active."""
    with tx() as conn:
        r = conn.execute("SELECT until FROM zx_effects WHERE guild_id = ? AND user_id = ? AND effect = ?",
                         (guild_id, user_id, effect)).fetchone()
        conn.execute("DELETE FROM zx_effects WHERE guild_id = ? AND user_id = ? AND effect = ?", (guild_id, user_id, effect))
        return bool(r and r["until"] > time.time())


# ---------- activity ----------

def today() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


def bump_activity(guild_id: int, user_id: int, *, messages: int = 0, voice_min: int = 0) -> None:
    day = today()
    with tx() as conn:
        conn.execute("INSERT INTO zx_activity (guild_id, user_id, day, messages, voice_min) VALUES (?, ?, ?, ?, ?) "
                     "ON CONFLICT(guild_id, user_id, day) DO UPDATE SET messages = messages + excluded.messages, "
                     "voice_min = voice_min + excluded.voice_min", (guild_id, user_id, day, messages, voice_min))
        if messages:
            conn.execute("INSERT INTO zx_guild_daily (guild_id, day, messages) VALUES (?, ?, ?) "
                         "ON CONFLICT(guild_id, day) DO UPDATE SET messages = messages + excluded.messages", (guild_id, day, messages))


def bump_guild(guild_id: int, *, joins: int = 0, leaves: int = 0) -> None:
    x("INSERT INTO zx_guild_daily (guild_id, day, joins, leaves) VALUES (?, ?, ?, ?) ON CONFLICT(guild_id, day) DO UPDATE SET "
      "joins = joins + excluded.joins, leaves = leaves + excluded.leaves", (guild_id, today(), joins, leaves))


def since_day(days: int) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(time.time() - days * 86400))


def top_activity(guild_id: int, days: int | None, column: str = "messages", limit: int = 10) -> list[dict[str, Any]]:
    if column not in {"messages", "voice_min"}:
        raise ValueError(column)
    where, params = ("AND day > ?", (guild_id, since_day(days))) if days else ("", (guild_id,))
    return q(f"SELECT user_id, SUM({column}) AS total FROM zx_activity WHERE guild_id = ? {where} "
             f"GROUP BY user_id HAVING total > 0 ORDER BY total DESC LIMIT {int(limit)}", params)
