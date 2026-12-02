"""Per-server monthly AI budget enforcement (set via set_usage_budget).

Month-to-date spend is read from usage_log once and then kept current in memory as new
usage is recorded, so checking the budget costs nothing on the hot path.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone

from zeroai.core.config import DEFAULT_MONTHLY_BUDGET_USD
from zeroai.storage.db import db

# guild_id -> (month_key, spent_usd)
_spent: dict[int, tuple[str, float]] = {}


def _month_key(now: float | None = None) -> str:
    return datetime.fromtimestamp(now or time.time(), tz=timezone.utc).strftime("%Y-%m")


def _month_start() -> float:
    now = datetime.now(timezone.utc)
    return datetime(now.year, now.month, 1, tzinfo=timezone.utc).timestamp()


async def month_spend(guild_id: int) -> float:
    key = _month_key()
    cached = _spent.get(guild_id)
    if cached is None or cached[0] != key:
        total = await db.a_usage_cost_since(guild_id, _month_start())
        _spent[guild_id] = (key, total)
        return total
    return cached[1]


def note_spend(guild_id: int, cost: float) -> None:
    """Called after every recorded completion."""
    key = _month_key()
    month, total = _spent.get(guild_id, (key, 0.0))
    if month != key:
        total = 0.0
    _spent[guild_id] = (key, total + max(0.0, float(cost or 0.0)))


async def budget_status(guild_id: int) -> tuple[float | None, float]:
    """(budget_usd or None, spent_this_month)."""
    raw = await db.a_get_setting(guild_id, "monthly_budget_usd")
    try:
        # explicit value wins (0 = unlimited); unset -> the safety default so credits can't run away
        budget = float(raw) if raw not in (None, "") else (DEFAULT_MONTHLY_BUDGET_USD or None)
    except (TypeError, ValueError):
        budget = DEFAULT_MONTHLY_BUDGET_USD or None
    return budget, await month_spend(guild_id)


async def over_budget(guild_id: int) -> tuple[bool, float | None, float]:
    budget, spent = await budget_status(guild_id)
    return (budget is not None and budget > 0 and spent >= budget), budget, spent
