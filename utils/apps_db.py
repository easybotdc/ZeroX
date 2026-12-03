"""Storage for Appy-style applications: forms (questions, review channel, accept role) and submissions."""

from __future__ import annotations

import json
import time
from typing import Any

from database import get_db

_db = get_db()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS app_forms (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    questions TEXT NOT NULL DEFAULT '[]',
    review_channel_id INTEGER,
    accept_role_id INTEGER,
    is_open INTEGER NOT NULL DEFAULT 1,
    UNIQUE (guild_id, name)
);
CREATE TABLE IF NOT EXISTS app_submissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    form_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    answers TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    reviewer_id INTEGER,
    reason TEXT,
    created_at REAL NOT NULL,
    reviewed_at REAL
);
CREATE INDEX IF NOT EXISTS idx_app_sub_lookup ON app_submissions(guild_id, form_id, user_id, status);
"""

MAX_QUESTIONS = 25
_ready = False


class AppError(Exception):
    pass


def _ensure() -> None:
    global _ready
    if not _ready:
        with _db._lock, _db._connect() as conn:
            conn.executescript(_SCHEMA)
        _ready = True


def _form(row) -> dict[str, Any]:
    i, g, n, q, ch, role, is_open = row
    return {"id": i, "guild_id": g, "name": n, "questions": json.loads(q or "[]"), "review_channel_id": ch,
            "accept_role_id": role, "open": bool(is_open)}


_FORM_COLS = "id, guild_id, name, questions, review_channel_id, accept_role_id, is_open"


def create_form(guild_id: int, name: str) -> dict[str, Any]:
    _ensure()
    name = name.strip()[:40]
    if not name:
        raise AppError("give the application a name")
    with _db._lock, _db._connect() as conn:
        if conn.execute("SELECT 1 FROM app_forms WHERE guild_id = ? AND lower(name) = lower(?)", (guild_id, name)).fetchone():
            raise AppError(f"an application called {name} already exists")
        if conn.execute("SELECT COUNT(*) FROM app_forms WHERE guild_id = ?", (guild_id,)).fetchone()[0] >= 25:
            raise AppError("this server already has 25 applications — delete one first")
        cur = conn.execute("INSERT INTO app_forms (guild_id, name) VALUES (?, ?)", (guild_id, name))
        return get_form(guild_id, cur.lastrowid, conn=conn)


def get_form(guild_id: int, key: int | str, *, conn=None) -> dict[str, Any] | None:
    _ensure()

    def run(c):
        if isinstance(key, int) or str(key).isdigit():
            row = c.execute(f"SELECT {_FORM_COLS} FROM app_forms WHERE guild_id = ? AND id = ?", (guild_id, int(key))).fetchone()
        else:
            row = c.execute(f"SELECT {_FORM_COLS} FROM app_forms WHERE guild_id = ? AND lower(name) = lower(?)",
                            (guild_id, str(key).strip())).fetchone()
        return _form(row) if row else None

    if conn is not None:
        return run(conn)
    with _db._lock, _db._connect() as c:
        return run(c)


def list_forms(guild_id: int) -> list[dict[str, Any]]:
    _ensure()
    with _db._lock, _db._connect() as conn:
        return [_form(r) for r in conn.execute(f"SELECT {_FORM_COLS} FROM app_forms WHERE guild_id = ? ORDER BY name", (guild_id,))]


def update_form(guild_id: int, form_id: int, **fields: Any) -> None:
    _ensure()
    allowed = {"questions", "review_channel_id", "accept_role_id", "is_open"}
    sets, vals = [], []
    for k, v in fields.items():
        if k not in allowed:
            continue
        sets.append(f"{k} = ?")
        vals.append(json.dumps(v) if k == "questions" else v)
    if not sets:
        return
    with _db._lock, _db._connect() as conn:
        conn.execute(f"UPDATE app_forms SET {', '.join(sets)} WHERE guild_id = ? AND id = ?", (*vals, guild_id, form_id))


def delete_form(guild_id: int, form_id: int) -> None:
    _ensure()
    with _db._lock, _db._connect() as conn:
        conn.execute("DELETE FROM app_forms WHERE guild_id = ? AND id = ?", (guild_id, form_id))
        conn.execute("DELETE FROM app_submissions WHERE guild_id = ? AND form_id = ?", (guild_id, form_id))


def has_pending(guild_id: int, form_id: int, user_id: int) -> bool:
    _ensure()
    with _db._lock, _db._connect() as conn:
        return conn.execute(
            "SELECT 1 FROM app_submissions WHERE guild_id = ? AND form_id = ? AND user_id = ? AND status = 'pending'",
            (guild_id, form_id, user_id),
        ).fetchone() is not None


def submit(guild_id: int, form_id: int, user_id: int, answers: list[dict[str, str]]) -> int:
    _ensure()
    with _db._lock, _db._connect() as conn:
        if conn.execute(
            "SELECT 1 FROM app_submissions WHERE guild_id = ? AND form_id = ? AND user_id = ? AND status = 'pending'",
            (guild_id, form_id, user_id),
        ).fetchone():
            raise AppError("you already have an application waiting for review")
        cur = conn.execute(
            "INSERT INTO app_submissions (guild_id, form_id, user_id, answers, created_at) VALUES (?, ?, ?, ?, ?)",
            (guild_id, form_id, user_id, json.dumps(answers), time.time()),
        )
        return int(cur.lastrowid)


def get_submission(sub_id: int) -> dict[str, Any] | None:
    _ensure()
    with _db._lock, _db._connect() as conn:
        row = conn.execute(
            "SELECT id, guild_id, form_id, user_id, answers, status, reviewer_id, reason FROM app_submissions WHERE id = ?",
            (sub_id,),
        ).fetchone()
    if not row:
        return None
    i, g, f, u, a, st, rv, rs = row
    return {"id": i, "guild_id": g, "form_id": f, "user_id": u, "answers": json.loads(a), "status": st,
            "reviewer_id": rv, "reason": rs}


def decide(sub_id: int, status: str, reviewer_id: int, reason: str | None) -> bool:
    """Mark a pending submission accepted/denied. False if someone already reviewed it."""
    _ensure()
    with _db._lock, _db._connect() as conn:
        cur = conn.execute(
            "UPDATE app_submissions SET status = ?, reviewer_id = ?, reason = ?, reviewed_at = ? WHERE id = ? AND status = 'pending'",
            (status, reviewer_id, (reason or "")[:500], time.time(), sub_id),
        )
        return cur.rowcount > 0


def pending(guild_id: int, form_id: int | None = None) -> list[dict[str, Any]]:
    _ensure()
    q = "SELECT id, form_id, user_id, created_at FROM app_submissions WHERE guild_id = ? AND status = 'pending'"
    args: list[Any] = [guild_id]
    if form_id is not None:
        q += " AND form_id = ?"
        args.append(form_id)
    with _db._lock, _db._connect() as conn:
        return [{"id": i, "form_id": f, "user_id": u, "created_at": c} for i, f, u, c in conn.execute(q + " ORDER BY created_at", args)]
