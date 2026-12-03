"""Economy storage: money can't be duplicated or go negative, cooldowns, streaks, shop, robbing, bank."""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


@pytest.fixture
def eco(tmp_path, monkeypatch):
    from database import DatabaseManager
    from utils import economy_db

    monkeypatch.setattr(economy_db, "_db", DatabaseManager(str(tmp_path / "eco.db")))
    monkeypatch.setattr(economy_db, "_ready", False)
    return economy_db


G, A, B = 1, 10, 20


def test_daily_cooldown_and_streak(eco, monkeypatch):
    wallet, streak = eco.claim(G, A, "daily", 86400, 250)
    assert (wallet, streak) == (250, 1)
    with pytest.raises(eco.CooldownError):
        eco.claim(G, A, "daily", 86400, 250)
    real = time.time
    monkeypatch.setattr(eco.time, "time", lambda: real() + 86400 + 5)  # next day → streak 2, +25 bonus
    wallet, streak = eco.claim(G, A, "daily", 86400, 250)
    assert streak == 2 and wallet == 250 + 275


def test_transfer_never_overdraws(eco):
    eco.add(G, A, 100)
    with pytest.raises(eco.EconomyError):
        eco.transfer(G, A, B, 150)
    eco.transfer(G, A, B, 60)
    assert eco.account(G, A)["wallet"] == 40 and eco.account(G, B)["wallet"] == 60
    with pytest.raises(eco.EconomyError):
        eco.transfer(G, A, A, 1)
    with pytest.raises(eco.EconomyError):
        eco.add(G, A, -1000)  # wallets can't go negative


def test_bank_and_rob(eco):
    eco.add(G, A, 1000)
    eco.add(G, B, 500)
    acc = eco.bank_move(G, A, None, True)  # deposit all
    assert acc["wallet"] == 0 and acc["bank"] == 1000
    with pytest.raises(eco.EconomyError):  # A's wallet is empty — bank is safe from robbers
        eco.rob(G, B, A, cooldown=1800, success=True, share=0.5, fine_share=0.15)
    eco.bank_move(G, A, 300, False)
    res = eco.rob(G, B, A, cooldown=1800, success=True, share=0.5, fine_share=0.15)
    assert res["success"] and res["amount"] == 150
    assert eco.account(G, A)["wallet"] == 150 and eco.account(G, B)["wallet"] == 650
    with pytest.raises(eco.CooldownError):
        eco.rob(G, B, A, cooldown=1800, success=True, share=0.5, fine_share=0.15)


def test_shop_buy_and_refund(eco):
    item_id = eco.shop_add(G, "VIP", 500, None, "shiny")
    item = eco.find_item(G, "vip")
    assert item and item["id"] == item_id and eco.find_item(G, f"#{item_id}")
    with pytest.raises(eco.EconomyError):
        eco.buy(G, A, item)  # broke
    eco.add(G, A, 600)
    assert eco.buy(G, A, item) == 100
    assert eco.inventory(G, A)[0]["qty"] == 1
    eco.refund(G, A, item)
    assert eco.account(G, A)["wallet"] == 600 and eco.inventory(G, A) == []
    assert eco.shop_remove(G, item_id) and eco.shop_items(G) == []


def test_parse_amount():
    from cogs.economy import parse_amount

    assert parse_amount("500") == 500 and parse_amount("1.5k") == 1500 and parse_amount("2m") == 2_000_000
    assert parse_amount("all") is None
    for bad in ("-5", "0", "abc"):
        with pytest.raises(ValueError):
            parse_amount(bad)


def test_wordle_scoring_handles_repeats():
    from cogs.arcade import WORDLE_WORDS, wordle_score

    assert wordle_score("apple", "apple") == "🟩" * 5
    assert wordle_score("allee", "apple") == "🟩🟨⬛⬛🟩"
    assert all(len(w) == 5 and w.isalpha() for w in WORDLE_WORDS)
