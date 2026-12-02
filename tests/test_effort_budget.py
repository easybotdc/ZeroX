"""Adaptive reasoning effort + default monthly budget cap."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

from zeroai.ai.effort import pick_effort
from zeroai.ai.openrouter import OpenRouterClient
from zeroai.core.config import Config


def test_pick_effort():
    assert pick_effort("lock this channel") == "low"
    assert pick_effort("timeout alex for 10 minutes for spamming") == "medium"
    assert pick_effort("set up a full support ticket system with categories") == "high"
    assert pick_effort("audit every channel's permissions and tell me what's risky") == "high"
    assert pick_effort("") == "medium"


def test_auto_effort_payload():
    c = OpenRouterClient(Config("t", "k", "anthropic/claude-haiku-5.5", "p", "", reasoning_effort="auto"), None)
    msgs = [{"role": "user", "content": "x"}]
    kw = dict(tools=None, with_tools=False, max_tokens=None, model="anthropic/claude-haiku-5.5")
    assert c._payload(msgs, **kw)["reasoning"]["effort"] == "medium"  # auto without an override
    assert c._payload(msgs, effort="high", **kw)["reasoning"]["effort"] == "high"
    assert "temperature" not in c._payload(msgs, **kw)  # Claude + thinking: no temperature


def test_default_budget_cap(monkeypatch):
    from zeroai.ai import budget

    monkeypatch.setattr(budget.db, "a_get_setting", AsyncMock(return_value=None))
    monkeypatch.setattr(budget.db, "a_usage_cost_since", AsyncMock(return_value=5.5))
    budget._spent.clear()
    over, cap, spent = asyncio.run(budget.over_budget(123))
    assert not over and cap is None and spent == 5.5  # no default cap: your credits are the limit

    monkeypatch.setattr(budget.db, "a_get_setting", AsyncMock(return_value="5"))
    budget._spent.clear()
    over, cap, _ = asyncio.run(budget.over_budget(123))
    assert over and cap == 5.0  # an admin-set budget is still honoured


def test_rate_limits(monkeypatch):
    from zeroai.ai import ratelimit as rl

    monkeypatch.setattr(rl, "USER_COOLDOWN_SECONDS", 3)
    monkeypatch.setattr(rl, "USER_LIMIT", 3)
    monkeypatch.setattr(rl, "GUILD_LIMIT", 5)
    rl._user_hits.clear()
    rl._guild_hits.clear()
    assert rl.check_and_record(1, 10, now=100.0) == 0
    assert 0 < rl.check_and_record(1, 10, now=101.0) <= 2  # cooldown
    assert rl.check_and_record(1, 10, now=104.0) == 0
    assert rl.check_and_record(1, 10, now=108.0) == 0
    wait = rl.check_and_record(1, 10, now=112.0)  # 4th in 10 min for the same user
    assert wait > 400
    assert rl.check_and_record(1, 11, now=112.0) == 0  # other users unaffected
    assert rl.describe_wait(30) == "30s" and rl.describe_wait(300) == "5 min"
