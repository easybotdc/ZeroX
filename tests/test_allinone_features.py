"""Feature pack: feeds, conversions, casino maths, time parsing, image cards, storage, items, quests."""

from __future__ import annotations

import json
import random
import sys
import time
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

RSS = """<?xml version="1.0"?><rss version="2.0"><channel><title>x</title>
<item><title>Second</title><link>https://ex.com/2</link><guid>g2</guid></item>
<item><title>First</title><link>https://ex.com/1</link><guid>g1</guid></item></channel></rss>"""
ATOM = """<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">
<entry><id>yt:video:abc</id><title>New video</title><link rel="alternate" href="https://youtu.be/abc"/></entry></feed>"""


def test_parse_feed_rss_and_atom():
    from cogs.toolkit import parse_feed

    assert parse_feed(RSS) == [{"id": "g2", "title": "Second", "link": "https://ex.com/2"},
                               {"id": "g1", "title": "First", "link": "https://ex.com/1"}]
    assert parse_feed(ATOM) == [{"id": "yt:video:abc", "title": "New video", "link": "https://youtu.be/abc"}]


def test_convert_units_and_safe_url():
    from cogs.toolkit import convert_units, safe_url

    assert convert_units(1, "km", "m") == pytest.approx(1000)
    assert convert_units(100, "c", "f") == pytest.approx(212)
    assert convert_units(1, "miles", "km") == pytest.approx(1.609344)
    assert convert_units(1, "kg", "km") is None
    assert safe_url("https://example.com/feed.xml")
    for bad in ("http://localhost:8080/x", "http://127.0.0.1/", "http://192.168.1.4/", "file:///etc/passwd", "ftp://x.com"):
        assert not safe_url(bad), bad


def test_casino_payouts():
    from cogs.economy_plus import resolve_casino

    class Fixed(random.Random):
        def __init__(self, ints, choices):
            super().__init__(0)
            self._ints, self._choices = list(ints), list(choices)

        def randint(self, a, b):
            return self._ints.pop(0)

        def choice(self, seq):
            return self._choices.pop(0)

    assert resolve_casino("dice", "4", Fixed([4], []))[0] == 5.0
    assert resolve_casino("dice", "3", Fixed([4], []))[0] == 0.0
    assert resolve_casino("roulette", "red", Fixed([1], []))[0] == 2.0      # 1 is red
    assert resolve_casino("roulette", "black", Fixed([1], []))[0] == 0.0
    assert resolve_casino("roulette", "green", Fixed([0], []))[0] == 14.0
    assert resolve_casino("roulette", "17", Fixed([17], []))[0] == 36.0
    assert resolve_casino("roulette", "even", Fixed([0], []))[0] == 0.0     # zero is not even here
    assert resolve_casino("coinflip", "h", Fixed([], ["heads"]))[0] == 2.0
    assert resolve_casino("slots", "", Fixed([], ["7️⃣"] * 3))[0] == 10.0
    assert resolve_casino("slots", "", Fixed([], ["🍒", "🍒", "🍋"]))[0] == 1.5


def test_parse_when_and_tz():
    from cogs.engagement import parse_tz, parse_when

    rome = parse_tz("Europe/Rome")
    assert rome.key == "Europe/Rome" and parse_tz("rome").key == "Europe/Rome"
    assert parse_tz("UTC+2").key == "Etc/GMT-2" and parse_tz("nowhere") is None
    t = parse_when("2030-05-01 18:30", ZoneInfo("UTC"))
    assert t == pytest.approx(1903890600)
    assert abs(parse_when("in 2h", ZoneInfo("UTC")) - (time.time() + 7200)) < 5
    assert parse_when("tomorrow 9pm", ZoneInfo("UTC")) > time.time()
    assert parse_when("whenever", ZoneInfo("UTC")) is None


def test_image_cards_are_png():
    from cogs.safety import captcha_image
    from utils.cards import rank_card, welcome_card

    for buf in (rank_card("Alex", None, 3, 120, 255, 1, 900), welcome_card("Alex", b"not an image", "Server", 42), captcha_image("AB3CD")):
        assert buf.read(8) == b"\x89PNG\r\n\x1a\n"


@pytest.fixture
def fdb(tmp_path, monkeypatch):
    from database import DatabaseManager
    from utils import economy_db, feature_db

    dbm = DatabaseManager(str(tmp_path / "f.db"))
    for mod in (economy_db, feature_db):
        monkeypatch.setattr(mod, "_db", dbm)
        monkeypatch.setattr(mod, "_ready", False)
    return feature_db


def test_kv_coins_items_effects(fdb):
    from utils import economy_db as eco

    fdb.kv_set(1, "filters", {"caps": True})
    assert fdb.kv_get(1, "filters") == {"caps": True} and fdb.kv_guilds("filters") == [(1, {"caps": True})]
    fdb.kv_set(1, "filters", None)
    assert fdb.kv_get(1, "filters", "none") == "none"
    assert fdb.pay(1, 7, 500) == 500
    with pytest.raises(eco.EconomyError):
        fdb.pay(1, 7, -501)
    with fdb.tx() as conn:
        assert fdb.give_item(conn, 1, 7, "padlock", 2) == 2
    with pytest.raises(eco.EconomyError), fdb.tx() as conn:
        fdb.give_item(conn, 1, 7, "padlock", -3)
    assert fdb.items(1, 7) == {"padlock": 2}  # the failed transaction rolled back
    fdb.set_effect(1, 7, "padlock", 60)
    assert fdb.has_effect(1, 7, "padlock") and fdb.consume_effect(1, 7, "padlock") and not fdb.has_effect(1, 7, "padlock")


def test_activity_leaderboard(fdb):
    fdb.bump_activity(1, 5, messages=3)
    fdb.bump_activity(1, 6, messages=9, voice_min=2)
    fdb.bump_activity(2, 5, messages=50)
    assert [(r["user_id"], r["total"]) for r in fdb.top_activity(1, 7)] == [(6, 9), (5, 3)]
    assert [(r["user_id"], r["total"]) for r in fdb.top_activity(1, None, "voice_min")] == [(6, 2)]


def test_quests_pay_rewards_once(fdb):
    from cogs.economy_plus import QUEST_BONUS, EconomyPlus

    cog = EconomyPlus.__new__(EconomyPlus)  # no bot needed for the storage logic
    data = {"list": [{"k": "fish", "n": 2, "p": 0, "r": 100}, {"k": "work", "n": 1, "p": 0, "r": 50},
                     {"k": "daily", "n": 1, "p": 0, "r": 70}], "bonus": False}
    fdb.x("INSERT INTO zx_quests (guild_id, user_id, day, data) VALUES (?, ?, ?, ?)", (1, 9, fdb.today(), json.dumps(data)))
    assert cog._progress(1, 9, "fish") == []
    assert len(cog._progress(1, 9, "fish")) == 1 and cog._progress(1, 9, "fish") == []
    cog._progress(1, 9, "work")
    done = cog._progress(1, 9, "daily")
    assert any("All quests" in d for d in done)
    with fdb.tx() as conn:
        assert fdb.wallet(conn, 1, 9) == 100 + 50 + 70 + QUEST_BONUS


def test_find_item_and_help_italian():
    from cogs.economy_plus import find_item
    from cogs.help import COMMANDS_METADATA

    assert find_item("rod") == "fishing rod" and find_item("Padlock") == "padlock" and find_item("o") is None
    it = json.loads((ROOT / "locales" / "it.json").read_text(encoding="utf-8"))
    names = {c["name"] for cmds in COMMANDS_METADATA.values() for c in cmds}
    assert names <= set(it), sorted(names - set(it))
