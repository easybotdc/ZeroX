"""Anti-runaway guards for the AI: per-user cooldown + sliding-window limits, per-server hourly limit.

These never limit *spending* (your OpenRouter credits are the cap) — they stop accidental loops,
key-mashing, a hijacked admin account or a bot/webhook storm from burning requests.
In-memory only; limits reset on restart. A limit of 0 disables that check.
"""

from __future__ import annotations

import os
import time
from collections import deque


def _num(name: str, default: float) -> float:
    try:
        return max(0.0, float(os.getenv(name) or default))
    except ValueError:
        return default


USER_COOLDOWN_SECONDS = _num("ZEROX_AI_USER_COOLDOWN", 3)  # min gap between one person's requests
USER_LIMIT = int(_num("ZEROX_AI_USER_LIMIT", 20))  # requests per user per 10 minutes
USER_WINDOW = 600.0
GUILD_LIMIT = int(_num("ZEROX_AI_GUILD_HOURLY_LIMIT", 150))  # requests per server per hour
GUILD_WINDOW = 3600.0

_user_hits: dict[tuple[int, int], deque[float]] = {}
_guild_hits: dict[int, deque[float]] = {}


def _prune(q: deque[float], window: float, now: float) -> None:
    while q and now - q[0] >= window:
        q.popleft()


def check_and_record(guild_id: int, user_id: int, now: float | None = None) -> float:
    """Record a request. Returns 0 if allowed, otherwise seconds until the next one would be (not recorded)."""
    now = time.monotonic() if now is None else now
    uq = _user_hits.setdefault((guild_id, user_id), deque())
    gq = _guild_hits.setdefault(guild_id, deque())
    _prune(uq, USER_WINDOW, now)
    _prune(gq, GUILD_WINDOW, now)

    wait = 0.0
    if USER_COOLDOWN_SECONDS and uq and now - uq[-1] < USER_COOLDOWN_SECONDS:
        wait = max(wait, USER_COOLDOWN_SECONDS - (now - uq[-1]))
    if USER_LIMIT and len(uq) >= USER_LIMIT:
        wait = max(wait, USER_WINDOW - (now - uq[0]))
    if GUILD_LIMIT and len(gq) >= GUILD_LIMIT:
        wait = max(wait, GUILD_WINDOW - (now - gq[0]))
    if wait > 0:
        return wait
    uq.append(now)
    gq.append(now)
    return 0.0


def describe_wait(seconds: float) -> str:
    s = int(seconds + 0.999)
    return f"{s}s" if s < 90 else f"{(s + 59) // 60} min"
