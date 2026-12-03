"""Economy storage (coins, bank, cooldowns, shop, inventory) in zerox.db.

Every money movement runs inside one SQLite transaction under the database lock, so balances can't
go negative or be double-spent by two commands racing each other.
"""

from __future__ import annotations

import time
from typing import Any

from database import get_db

_db = get_db()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS eco_accounts (
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    wallet INTEGER NOT NULL DEFAULT 0,
    bank INTEGER NOT NULL DEFAULT 0,
    last_daily REAL NOT NULL DEFAULT 0,
    last_weekly REAL NOT NULL DEFAULT 0,
    last_work REAL NOT NULL DEFAULT 0,
    last_rob REAL NOT NULL DEFAULT 0,
    daily_streak INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, user_id)
);
CREATE TABLE IF NOT EXISTS eco_shop (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    price INTEGER NOT NULL,
    role_id INTEGER,
    description TEXT
);
CREATE INDEX IF NOT EXISTS idx_eco_shop_guild ON eco_shop(guild_id);
CREATE TABLE IF NOT EXISTS eco_inventory (
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    item_id INTEGER NOT NULL,
    qty INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, user_id, item_id)
);
"""

_ready = False


def _ensure() -> None:
    global _ready
    if _ready:
        return
    with _db._lock, _db._connect() as conn:
        conn.executescript(_SCHEMA)
    _ready = True


class EconomyError(Exception):
    """A user-facing reason a money operation was refused."""


def _row(conn, guild_id: int, user_id: int) -> dict[str, Any]:
    conn.execute("INSERT OR IGNORE INTO eco_accounts (guild_id, user_id) VALUES (?, ?)", (guild_id, user_id))
    cur = conn.execute(
        "SELECT wallet, bank, last_daily, last_weekly, last_work, last_rob, daily_streak "
        "FROM eco_accounts WHERE guild_id = ? AND user_id = ?",
        (guild_id, user_id),
    )
    w, b, ld, lw, lwk, lr, streak = cur.fetchone()
    return {"wallet": w, "bank": b, "last_daily": ld, "last_weekly": lw, "last_work": lwk, "last_rob": lr, "streak": streak}


def account(guild_id: int, user_id: int) -> dict[str, Any]:
    _ensure()
    with _db._lock, _db._connect() as conn:
        return _row(conn, guild_id, user_id)


def add(guild_id: int, user_id: int, amount: int, *, allow_negative: bool = False) -> int:
    """Change a wallet by `amount`; returns the new wallet. Refuses to go below zero unless allowed."""
    _ensure()
    with _db._lock, _db._connect() as conn:
        acc = _row(conn, guild_id, user_id)
        new = acc["wallet"] + int(amount)
        if new < 0 and not allow_negative:
            raise EconomyError("not enough coins in the wallet")
        new = max(new, 0)
        conn.execute("UPDATE eco_accounts SET wallet = ? WHERE guild_id = ? AND user_id = ?", (new, guild_id, user_id))
        return new


def claim(guild_id: int, user_id: int, kind: str, cooldown: float, amount: int) -> tuple[int, float]:
    """Timed reward (daily/weekly/work). Returns (new wallet, 0) or raises with the seconds left."""
    _ensure()
    col = {"daily": "last_daily", "weekly": "last_weekly", "work": "last_work"}[kind]
    now = time.time()
    with _db._lock, _db._connect() as conn:
        acc = _row(conn, guild_id, user_id)
        left = acc[col] + cooldown - now
        if left > 0:
            raise CooldownError(left)
        streak = acc["streak"]
        if kind == "daily":
            # streak continues if claimed within 48h of the last claim, else resets
            streak = streak + 1 if now - acc["last_daily"] < 2 * 86400 else 1
            amount += min(streak - 1, 7) * 25
        conn.execute(
            f"UPDATE eco_accounts SET wallet = wallet + ?, {col} = ?, daily_streak = ? WHERE guild_id = ? AND user_id = ?",
            (amount, now, streak, guild_id, user_id),
        )
        return acc["wallet"] + amount, streak


class CooldownError(Exception):
    def __init__(self, seconds_left: float):
        super().__init__(seconds_left)
        self.seconds_left = seconds_left


def transfer(guild_id: int, from_id: int, to_id: int, amount: int) -> None:
    if amount <= 0:
        raise EconomyError("amount must be positive")
    if from_id == to_id:
        raise EconomyError("you can't pay yourself")
    _ensure()
    with _db._lock, _db._connect() as conn:
        src = _row(conn, guild_id, from_id)
        _row(conn, guild_id, to_id)
        if src["wallet"] < amount:
            raise EconomyError(f"you only have {src['wallet']:,} coins in your wallet")
        conn.execute("UPDATE eco_accounts SET wallet = wallet - ? WHERE guild_id = ? AND user_id = ?", (amount, guild_id, from_id))
        conn.execute("UPDATE eco_accounts SET wallet = wallet + ? WHERE guild_id = ? AND user_id = ?", (amount, guild_id, to_id))


def bank_move(guild_id: int, user_id: int, amount: int | None, to_bank: bool) -> dict[str, Any]:
    """Deposit (to_bank) or withdraw; amount None = everything."""
    _ensure()
    with _db._lock, _db._connect() as conn:
        acc = _row(conn, guild_id, user_id)
        have = acc["wallet"] if to_bank else acc["bank"]
        amt = have if amount is None else int(amount)
        if amt <= 0:
            raise EconomyError("nothing to move")
        if amt > have:
            raise EconomyError(f"you only have {have:,} coins in your {'wallet' if to_bank else 'bank'}")
        sign = 1 if to_bank else -1
        conn.execute(
            "UPDATE eco_accounts SET wallet = wallet - ?, bank = bank + ? WHERE guild_id = ? AND user_id = ?",
            (sign * amt, sign * amt, guild_id, user_id),
        )
        return _row(conn, guild_id, user_id) | {"moved": amt}


def rob(guild_id: int, robber_id: int, target_id: int, *, cooldown: float, success: bool, share: float, fine_share: float) -> dict[str, Any]:
    """Resolve a robbery atomically. Only wallets can be robbed; banks are safe."""
    if robber_id == target_id:
        raise EconomyError("you can't rob yourself")
    _ensure()
    now = time.time()
    with _db._lock, _db._connect() as conn:
        robber = _row(conn, guild_id, robber_id)
        target = _row(conn, guild_id, target_id)
        left = robber["last_rob"] + cooldown - now
        if left > 0:
            raise CooldownError(left)
        if target["wallet"] < 100:
            raise EconomyError("they have less than 100 coins in their wallet — not worth it")
        if robber["wallet"] < 50:
            raise EconomyError("you need at least 50 coins to attempt a robbery")
        conn.execute("UPDATE eco_accounts SET last_rob = ? WHERE guild_id = ? AND user_id = ?", (now, guild_id, robber_id))
        if success:
            stolen = max(1, int(target["wallet"] * share))
            conn.execute("UPDATE eco_accounts SET wallet = wallet - ? WHERE guild_id = ? AND user_id = ?", (stolen, guild_id, target_id))
            conn.execute("UPDATE eco_accounts SET wallet = wallet + ? WHERE guild_id = ? AND user_id = ?", (stolen, guild_id, robber_id))
            return {"success": True, "amount": stolen}
        fine = max(1, int(robber["wallet"] * fine_share))
        conn.execute("UPDATE eco_accounts SET wallet = wallet - ? WHERE guild_id = ? AND user_id = ?", (fine, guild_id, robber_id))
        conn.execute("UPDATE eco_accounts SET wallet = wallet + ? WHERE guild_id = ? AND user_id = ?", (fine, guild_id, target_id))
        return {"success": False, "amount": fine}


def leaderboard(guild_id: int, limit: int = 10) -> list[tuple[int, int]]:
    _ensure()
    with _db._lock, _db._connect() as conn:
        cur = conn.execute(
            "SELECT user_id, wallet + bank AS total FROM eco_accounts WHERE guild_id = ? AND wallet + bank > 0 "
            "ORDER BY total DESC LIMIT ?",
            (guild_id, limit),
        )
        return [(int(u), int(t)) for u, t in cur.fetchall()]


# ---------- shop ----------

def shop_items(guild_id: int) -> list[dict[str, Any]]:
    _ensure()
    with _db._lock, _db._connect() as conn:
        cur = conn.execute(
            "SELECT id, name, price, role_id, description FROM eco_shop WHERE guild_id = ? ORDER BY price, id", (guild_id,)
        )
        return [{"id": i, "name": n, "price": p, "role_id": r, "description": d} for i, n, p, r, d in cur.fetchall()]


def shop_add(guild_id: int, name: str, price: int, role_id: int | None, description: str | None) -> int:
    _ensure()
    with _db._lock, _db._connect() as conn:
        count = conn.execute("SELECT COUNT(*) FROM eco_shop WHERE guild_id = ?", (guild_id,)).fetchone()[0]
        if count >= 25:
            raise EconomyError("the shop is full (25 items) — remove one first")
        cur = conn.execute(
            "INSERT INTO eco_shop (guild_id, name, price, role_id, description) VALUES (?, ?, ?, ?, ?)",
            (guild_id, name[:60], int(price), role_id, (description or "")[:200]),
        )
        return int(cur.lastrowid)


def shop_remove(guild_id: int, item_id: int) -> bool:
    _ensure()
    with _db._lock, _db._connect() as conn:
        cur = conn.execute("DELETE FROM eco_shop WHERE guild_id = ? AND id = ?", (guild_id, item_id))
        conn.execute("DELETE FROM eco_inventory WHERE guild_id = ? AND item_id = ?", (guild_id, item_id))
        return cur.rowcount > 0


def find_item(guild_id: int, query: str) -> dict[str, Any] | None:
    q = (query or "").strip().lower().lstrip("#")
    items = shop_items(guild_id)
    if q.isdigit():
        return next((i for i in items if i["id"] == int(q)), None)
    exact = [i for i in items if i["name"].lower() == q]
    if exact:
        return exact[0]
    partial = [i for i in items if q and q in i["name"].lower()]
    return partial[0] if len(partial) == 1 else None


def buy(guild_id: int, user_id: int, item: dict[str, Any]) -> int:
    """Charge the price and add the item to the inventory; returns the new wallet."""
    _ensure()
    with _db._lock, _db._connect() as conn:
        acc = _row(conn, guild_id, user_id)
        if acc["wallet"] < item["price"]:
            raise EconomyError(f"that costs {item['price']:,} coins and you have {acc['wallet']:,} in your wallet")
        conn.execute("UPDATE eco_accounts SET wallet = wallet - ? WHERE guild_id = ? AND user_id = ?", (item["price"], guild_id, user_id))
        conn.execute(
            "INSERT INTO eco_inventory (guild_id, user_id, item_id, qty) VALUES (?, ?, ?, 1) "
            "ON CONFLICT(guild_id, user_id, item_id) DO UPDATE SET qty = qty + 1",
            (guild_id, user_id, item["id"]),
        )
        return acc["wallet"] - item["price"]


def refund(guild_id: int, user_id: int, item: dict[str, Any]) -> None:
    """Undo a purchase (e.g. the role couldn't be given)."""
    _ensure()
    with _db._lock, _db._connect() as conn:
        conn.execute("UPDATE eco_accounts SET wallet = wallet + ? WHERE guild_id = ? AND user_id = ?", (item["price"], guild_id, user_id))
        conn.execute(
            "UPDATE eco_inventory SET qty = MAX(qty - 1, 0) WHERE guild_id = ? AND user_id = ? AND item_id = ?",
            (guild_id, user_id, item["id"]),
        )


def inventory(guild_id: int, user_id: int) -> list[dict[str, Any]]:
    _ensure()
    with _db._lock, _db._connect() as conn:
        cur = conn.execute(
            "SELECT s.id, s.name, i.qty, s.role_id FROM eco_inventory i JOIN eco_shop s ON s.id = i.item_id "
            "WHERE i.guild_id = ? AND i.user_id = ? AND i.qty > 0 ORDER BY s.name",
            (guild_id, user_id),
        )
        return [{"id": a, "name": b, "qty": c, "role_id": d} for a, b, c, d in cur.fetchall()]
