"""SQLite store: async wrappers, ordering, undo tracking, escaping, retention."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from zeroai.storage.db import BotDB


@pytest.fixture()
def db(tmp_path: Path) -> BotDB:
    d = BotDB(tmp_path / "t.db")
    d.open()
    yield d
    d.close()


def test_async_twin_exists_for_every_used_name(db: BotDB) -> None:
    import re

    root = Path(__file__).resolve().parents[1] / "zeroai"
    used: set[str] = set()
    for p in root.rglob("*.py"):
        if p.name == "db.py":
            continue  # its docstring mentions db.a_foo as an example
        used |= set(re.findall(r"db\.a_(\w+)", p.read_text(encoding="utf-8")))
    missing = [u for u in used if not callable(getattr(BotDB, BotDB._ASYNC_ALIASES.get(u, u), None))]
    assert missing == []


def test_newest_turns_in_order_even_with_same_timestamp(db: BotDB) -> None:
    async def go() -> list[str]:
        for i in range(30):
            await db.a_add_message(guild_id=1, channel_id=5, user_id=1, user_name="u", role="user", content=f"m{i}", message_id=i)
        rows = await db.a_turns_after(1, 5, after=0, limit=5, newest=True)
        return [r["content"] for r in rows]

    assert asyncio.run(go()) == ["m25", "m26", "m27", "m28", "m29"]


def test_undo_flag(db: BotDB) -> None:
    aid = db.log_action(guild_id=1, actor_id=2, actor_name="x", tool="rank", arguments={}, result="{}")
    assert db.get_action(1, aid)["undone"] == 0
    assert db.mark_action_undone(1, aid)
    assert db.get_action(1, aid)["undone"] == 1
    undo_row = db.log_action(guild_id=1, actor_id=2, actor_name="x", tool="unrank", undone=True)
    assert db.get_action(1, undo_row)["undone"] == 1


def test_memory_search_escapes_wildcards(db: BotDB) -> None:
    db.add_memory(guild_id=1, content="100% sure", created_by=1, created_by_name="a")
    db.add_memory(guild_id=1, content="1000 things", created_by=1, created_by_name="a")
    assert [m["content"] for m in db.search_memories(1, "100%")] == ["100% sure"]


def test_faq_upsert_keeps_id(db: BotDB) -> None:
    a = db.create_faq(1, "rules", "q", "a")
    b = db.create_faq(1, "rules", "q2", "a2")
    assert a == b


def test_json_settings_and_prune(db: BotDB) -> None:
    db.set_json_setting(1, "_log_config", {"channel_id": "5", "events": ["message_delete"]})
    assert db.get_json_setting(1, "_log_config")["events"] == ["message_delete"]
    assert db.guilds_with_setting("_log_config") == [1]
    db.set_json_setting(1, "_log_config", None)
    assert db.get_json_setting(1, "_log_config", {}) == {}
    assert isinstance(db.prune(), dict)


def test_forget_guild(db: BotDB) -> None:
    db.add_memory(guild_id=7, content="x", created_by=1, created_by_name="a")
    db.set_setting(7, "k", "v")
    assert db.forget_guild(7) >= 2
    assert db.list_memories(7) == []
