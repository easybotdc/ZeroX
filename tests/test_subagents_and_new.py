"""Subagent delegation, new power tools and arcade helpers (no Discord / OpenRouter connection)."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import discord

from zeroai.ai import subagents
from zeroai.ai.agent import Agent
from zeroai.ai.context import plan_for
from zeroai.tools.registry import dispatch


class FakeClient:
    """Lead asks to delegate on its first call; everyone else answers in plain text."""

    def __init__(self) -> None:
        self.config = SimpleNamespace(reasoning_effort="")
        self.calls: list[str] = []
        self.concurrent = 0
        self.max_concurrent = 0

    async def complete(self, messages, **kw):
        first_user = next(m["content"] for m in messages if m["role"] == "user")
        is_sub = "YOUR SUBTASK" in first_user
        tool_names = {(t.get("function") or {}).get("name") for t in (kw.get("tools") or [])}
        self.calls.append("sub" if is_sub else "lead")
        if is_sub:
            assert "delegate_tasks" not in tool_names  # subagents can't delegate
            self.concurrent += 1
            self.max_concurrent = max(self.max_concurrent, self.concurrent)
            await asyncio.sleep(0.05)
            self.concurrent -= 1
            task = first_user.split("YOUR SUBTASK", 1)[1]
            return {"choices": [{"message": {"content": f"done:{task.strip()}"}}], "usage": {"prompt_tokens": 10}}
        if not any(m.get("role") == "tool" for m in messages):
            args = json.dumps({"tasks": ["make tickets", "make leveling", "make rules channel"]})
            return {
                "choices": [
                    {"message": {"content": "", "tool_calls": [
                        {"id": "c1", "type": "function", "function": {"name": "delegate_tasks", "arguments": args}}
                    ]}}
                ]
            }
        return {"choices": [{"message": {"content": "all three are set up"}}]}


def _member():
    m = MagicMock(spec=discord.Member)
    m.id = 5
    m.bot = False
    m.guild = SimpleNamespace(id=1, owner_id=5)
    m.guild_permissions = SimpleNamespace(administrator=True)
    m.roles = []
    m.display_name = m.name = "admin"
    return m


def test_lead_delegates_to_parallel_subagents(monkeypatch):
    async def no_log(**_):
        return None

    monkeypatch.setattr("zeroai.storage.db.db.a_log_action", no_log, raising=False)
    client = FakeClient()
    member = _member()
    guild = SimpleNamespace(id=1)
    member.guild = guild
    member.guild.owner_id = 5
    result = asyncio.run(
        Agent(client).run(
            system_prompt="sys",
            user_payload="Server: x\nFrom: admin\nNow: t\nMessage: set up tickets and also leveling and rules",
            user_text="set up tickets and also leveling and rules",
            guild=guild,
            requester=member,
            current_channel=None,
            source_message=None,
            model="anthropic/claude-haiku-5.5",
            plan=plan_for("anthropic/claude-haiku-5.5", 0),
        )
    )
    assert result.text == "all three are set up"
    assert client.calls.count("sub") == 3
    assert client.max_concurrent == 3  # really parallel
    assert "delegate_tasks" in result.tools_used


def test_delegate_guards():
    out = asyncio.run(subagents.run_subagents(["a", "b"], guild=None, requester=None, current_channel=None, source_message=None))
    assert not out["ok"] and "inside an AI request" in out["error"]
    tok = subagents.CURRENT_AGENT.set({"depth": 1})
    try:
        out = asyncio.run(subagents.run_subagents(["a", "b"], guild=None, requester=None, current_channel=None, source_message=None))
        assert not out["ok"] and "can't delegate further" in out["error"]
    finally:
        subagents.CURRENT_AGENT.reset(tok)
    tok = subagents.CURRENT_AGENT.set({"depth": 0, "system_prompt": "s"})
    try:
        assert "at least 1" in asyncio.run(subagents.run_subagents([], guild=None, requester=None, current_channel=None, source_message=None))["error"]
        assert "max 15" in asyncio.run(subagents.run_subagents([f"t{i}" for i in range(16)], guild=None, requester=None, current_channel=None, source_message=None))["error"]
    finally:
        subagents.CURRENT_AGENT.reset(tok)


def test_new_tools_registered():
    for name in ("delegate_tasks", "create_color_roles", "bulk_rename_channels", "role_stats",
                 "post_server_stats_card", "delete_empty_categories", "move_messages"):
        assert name in dispatch.HANDLERS
    assert "role_stats" in dispatch.READ_ONLY_TOOLS
    assert "move_messages" not in dispatch.READ_ONLY_TOOLS


def test_color_roles_dry_run():
    from zeroai.tools.guild.power import create_color_roles

    guild = SimpleNamespace(roles=[SimpleNamespace(name="Red")])
    data = json.loads(asyncio.run(create_color_roles(guild, palette="rainbow")))
    assert data["dry_run"] and "Red" in data["already_exist"] and len(data["would_create"]) == 7
    data = json.loads(asyncio.run(create_color_roles(guild, colors="Ruby=#E0115F, bad, Sky=87CEEB")))
    assert [c["name"] for c in data["would_create"]] == ["Ruby", "Sky"]


def test_bulk_rename_preview():
    from zeroai.tools.guild.power import bulk_rename_channels

    chans = [SimpleNamespace(name="general"), SimpleNamespace(name="💬-memes")]
    guild = SimpleNamespace(channels=chans)
    data = json.loads(asyncio.run(bulk_rename_channels(guild, add_prefix="💬-")))
    assert data["dry_run"] and data["changes"] == [{"channel": "general", "new_name": "💬-general"}]


def test_arcade_helpers():
    from cogs.arcade import _FLIP, _card_value

    assert _card_value(["A♠", "K♥"]) == 21
    assert _card_value(["A♠", "A♥", "9♦"]) == 21
    assert _card_value(["K♠", "Q♥", "5♦"]) == 25
    assert "hello".translate(_FLIP)[::-1] == "ollǝɥ"


def test_single_big_job_can_be_delegated(monkeypatch):
    """One difficult task (e.g. a slash command with lots of code) goes to its own subagent."""

    class OneJobClient(FakeClient):
        async def complete(self, messages, **kw):
            first_user = next(m["content"] for m in messages if m["role"] == "user")
            if "YOUR SUBTASK" in first_user:
                self.calls.append("sub")
                return {"choices": [{"message": {"content": "built /randomphone in 3 parts"}}]}
            self.calls.append("lead")
            if not any(m.get("role") == "tool" for m in messages):
                assert "delegate_tasks" in {(t.get("function") or {}).get("name") for t in kw.get("tools") or []}
                args = json.dumps({"tasks": ["build /randomphone with a brand picker"]})
                return {"choices": [{"message": {"content": "", "tool_calls": [
                    {"id": "c1", "type": "function", "function": {"name": "delegate_tasks", "arguments": args}}]}}]}
            return {"choices": [{"message": {"content": "done — /randomphone is live"}}]}

    async def no_log(**_):
        return None

    monkeypatch.setattr("zeroai.storage.db.db.a_log_action", no_log, raising=False)
    client = OneJobClient()
    member = _member()
    guild = SimpleNamespace(id=1)
    res = asyncio.run(
        Agent(client).run(
            system_prompt="sys", user_payload="Message: create a command called randomphone",
            user_text="create a command called randomphone", guild=guild, requester=member,
            current_channel=None, source_message=None, model="m", plan=plan_for("m", 0),
        )
    )
    assert client.calls.count("sub") == 1 and res.text == "done — /randomphone is live"


def test_slash_code_can_be_appended_in_parts(monkeypatch):
    from zeroai.tools.automation import slash_commands as sc

    store = {"code": "DATA = {}", "description": "x", "ephemeral": 0}
    saved = {}

    async def get(gid, name):
        return dict(store)

    async def upsert(**kw):
        saved.update(kw)

    async def sync(gid):
        return 1

    monkeypatch.setattr(sc.db, "a_get_slash_command", get, raising=False)
    monkeypatch.setattr(sc.db, "a_upsert_slash_command", upsert, raising=False)
    monkeypatch.setattr(sc, "sync_guild_slash_commands", sync)
    req = SimpleNamespace(id=1, display_name="a", name="a")
    out = json.loads(asyncio.run(sc.edit_slash_command(SimpleNamespace(id=1), name="randomphone",
                                                       append_code="DATA['apple'] = ['iPhone 16']", requester=req)))
    assert out["ok"] and saved["code"] == "DATA = {}\n\nDATA['apple'] = ['iPhone 16']"
    bad = json.loads(asyncio.run(sc.edit_slash_command(SimpleNamespace(id=1), name="randomphone",
                                                       append_code="DATA['x'] = [", requester=req)))
    assert not bad["ok"] and "complete statements" in bad["error"]


def test_find_duplicate_roles_and_bulk_nickname_preview():
    from zeroai.tools.guild import housekeeping as hk

    def role(name, perms, colour, members=()):
        return SimpleNamespace(name=name, id=hash(name) % 1000, managed=False, members=list(members),
                               permissions=SimpleNamespace(value=perms), colour=SimpleNamespace(value=colour),
                               is_default=lambda: False)

    guild = SimpleNamespace(roles=[role("Mod", 8, 1), role("mod", 0, 2), role("Helper", 4, 3), role("Support", 4, 3)])
    data = json.loads(asyncio.run(hk.find_duplicate_roles(guild)))
    assert len(data["same_name"]) == 1 and len(data["same_permissions_and_colour"]) == 1

    m = SimpleNamespace(bot=False, name="alex", global_name="Alex", nick=None, display_name="Alex")
    staff = role("Staff", 0, 0, [m])
    g2 = SimpleNamespace(roles=[staff])
    import zeroai.tools.guild.housekeeping as mod
    orig_resolve, orig_can = mod.resolve_role, mod.can_change_nickname
    mod.resolve_role = lambda g, q: staff
    mod.can_change_nickname = lambda g, r, t: (True, "")
    try:
        data = json.loads(asyncio.run(hk.bulk_nickname(g2, requester=None, role="Staff", pattern="[Staff] {name}")))
        assert data["dry_run"] and data["changes"] == [{"member": "Alex", "new_nick": "[Staff] Alex"}]
        bad = json.loads(asyncio.run(hk.bulk_nickname(g2, requester=None, role="Staff", pattern="Staff")))
        assert not bad["ok"]
    finally:
        mod.resolve_role, mod.can_change_nickname = orig_resolve, orig_can
