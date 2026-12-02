"""Servers the bot was already in get their staff roles set up on startup (no join event ever fired)."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def test_onboard_existing_guilds(monkeypatch, tmp_path):
    monkeypatch.setenv("DISCORD_TOKEN", "x")
    asyncio.set_event_loop(asyncio.new_event_loop())  # py-cord's Bot() wants a current loop on import
    import main

    done = {111}
    calls = []

    async def fake_onboard(guild, *, announce=True):
        calls.append((guild.id, announce))
        return True

    monkeypatch.setattr(main, "onboard_guild", fake_onboard)
    monkeypatch.setattr(main.db, "is_onboarded", lambda gid: gid in done)
    import utils.staff_roles as staff

    ordered = []

    async def fake_order(guild):
        ordered.append(guild.id)
        return True

    monkeypatch.setattr(staff, "order_staff_roles", fake_order)
    monkeypatch.setattr(
        staff, "find_staff_role",
        lambda guild, name: next((r for r in guild.roles if r.name.lower() == name.lower()), None),
    )
    role = lambda n: SimpleNamespace(name=n)  # noqa: E731
    guilds = [
        SimpleNamespace(id=111, name="already", roles=[]),
        SimpleNamespace(id=222, name="fresh", roles=[role("@everyone")]),
        SimpleNamespace(id=333, name="urchin-era", roles=[role("Bot Mod"), role("Bot Admin"), role("Bot Controller")]),
    ]
    monkeypatch.setattr(type(main.bot), "guilds", property(lambda self: guilds))
    asyncio.run(main.onboard_existing_guilds())
    # fresh server: full setup + welcome post; server that already had the roles: marked quietly
    assert calls == [(222, True), (333, False)]
    assert ordered == [111]  # already-onboarded servers still get their role order fixed


def test_only_one_welcome_sender(monkeypatch):
    """The AI side never posts welcome messages; only the non-AI !welcome system does."""
    import inspect

    from zeroai.bot import events
    from zeroai.tools.registry.dispatch import HANDLERS

    src = inspect.getsource(events.on_member_join)
    assert "welcome_text" not in src and "welcome_channel_id" not in src
    assert "set_welcome_channel" not in HANDLERS and "set_welcome_text" not in HANDLERS


def test_custom_slash_commands_are_not_auto_deleted(monkeypatch):
    """py-cord's auto-sync wiped AI-made server commands the first time someone used one."""
    monkeypatch.setenv("DISCORD_TOKEN", "x")
    asyncio.set_event_loop(asyncio.new_event_loop())
    import main

    assert main.bot.auto_sync_commands is False


def test_custom_command_cannot_shadow_builtin(monkeypatch):
    import json as _json

    from zeroai.tools.automation import slash_commands as sc

    monkeypatch.setattr(sc, "builtin_slash_names", lambda: {"help", "ping"})
    req = SimpleNamespace(id=1, display_name="a", name="a")
    out = _json.loads(asyncio.run(sc.create_slash_command(SimpleNamespace(id=1), name="help", code="await reply('x')", requester=req)))
    assert not out["ok"] and "built-in" in out["error"]
