"""Arcane-style XP boosters, Appy-style applications, birthday parsing and the command→feature bridge."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def test_parse_birthday():
    from cogs.community import parse_birthday

    assert parse_birthday("12-25") == (12, 25)
    assert parse_birthday("25/12") == (12, 25)
    assert parse_birthday("Dec 25") == (12, 25)
    assert parse_birthday("25 December") == (12, 25)
    assert parse_birthday("feb 29") == (2, 29)
    assert parse_birthday("feb 30") is None and parse_birthday("13-40") is None and parse_birthday("soon") is None


@pytest.fixture
def apps(tmp_path, monkeypatch):
    from database import DatabaseManager
    from utils import apps_db

    monkeypatch.setattr(apps_db, "_db", DatabaseManager(str(tmp_path / "apps.db")))
    monkeypatch.setattr(apps_db, "_ready", False)
    return apps_db


def test_application_lifecycle(apps):
    form = apps.create_form(1, "Staff")
    with pytest.raises(apps.AppError):
        apps.create_form(1, "staff")  # names are unique, case-insensitive
    apps.update_form(1, form["id"], questions=["Age?", "Why?"], review_channel_id=55)
    form = apps.get_form(1, "STAFF")
    assert form["questions"] == ["Age?", "Why?"] and form["review_channel_id"] == 55 and form["open"]
    sub = apps.submit(1, form["id"], 7, [{"q": "Age?", "a": "17"}])
    assert apps.has_pending(1, form["id"], 7)
    with pytest.raises(apps.AppError):
        apps.submit(1, form["id"], 7, [])  # one pending application at a time
    assert apps.decide(sub, "accepted", 99, "")
    assert not apps.decide(sub, "denied", 98, "too late")  # can't be reviewed twice
    assert apps.get_submission(sub)["status"] == "accepted" and not apps.has_pending(1, form["id"], 7)
    apps.delete_form(1, form["id"])
    assert apps.get_form(1, "Staff") is None and apps.get_submission(sub) is None


def test_xp_boosters_and_no_xp_roles(monkeypatch):
    import random

    from zeroai.tools.community import leveling

    class FakeMember:
        def __init__(self, roles):
            self.roles, self.id = roles, 42

    gained = []

    async def fake_add_xp(gid, uid, amount, min_interval):
        gained.append(amount)
        return None  # no level-up

    monkeypatch.setattr(leveling.db, "a_add_xp", fake_add_xp, raising=False)
    monkeypatch.setattr(random, "randint", lambda a, b: 20)
    monkeypatch.setattr(leveling.discord, "Member", FakeMember)
    booster, muted = SimpleNamespace(id=5), SimpleNamespace(id=6)

    def msg(roles, ch=1):
        return SimpleNamespace(guild=SimpleNamespace(id=1), channel=SimpleNamespace(id=ch), author=FakeMember(roles))

    cfg = {"xp": 20, "boosts": {"5": 2, "9": 1.5}, "ignore_roles": ["6"]}
    asyncio.run(leveling.on_message_xp(msg([booster]), cfg))
    asyncio.run(leveling.on_message_xp(msg([booster], ch=9), cfg))
    asyncio.run(leveling.on_message_xp(msg([muted]), cfg))
    assert gained == [40, 60]  # ×2 role booster, then ×2 × ×1.5 channel; the no-XP role earns nothing


def test_toolbridge_sets_requester_and_parses(monkeypatch):
    from utils import toolbridge
    from zeroai.tools.perms import CURRENT_REQUESTER
    from zeroai.tools.registry import dispatch

    seen = {}

    async def fake_tool(guild, requester=None, current_channel=None, source_message=None, **kw):
        seen["requester"] = CURRENT_REQUESTER.get()
        seen["kw"] = kw
        return json.dumps({"ok": True, "done": 1})

    monkeypatch.setitem(dispatch.HANDLERS, "fake_tool", fake_tool)
    author = SimpleNamespace(id=1)
    ctx = SimpleNamespace(bot=SimpleNamespace(get_cog=lambda n: None), guild=SimpleNamespace(id=1), author=author,
                          channel=None, message=None)
    out = asyncio.run(toolbridge.call_tool(ctx, "fake_tool", a=1, b=None))
    assert out == {"ok": True, "done": 1} and seen["requester"] is author and seen["kw"] == {"a": 1}
    assert asyncio.run(toolbridge.call_tool(ctx, "missing_tool"))["ok"] is False
