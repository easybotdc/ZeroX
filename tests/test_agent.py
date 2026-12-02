"""Agent loop behaviour with a fake model and fake tools (no network, no Discord)."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest

from zeroai.ai import agent as agent_mod
from zeroai.ai.context import plan_for


def _call(name: str, args: dict[str, Any], cid: str) -> dict[str, Any]:
    return {"id": cid, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


class FakeClient:
    """Plays back scripted assistant messages, one per complete() call."""

    def __init__(self, script: list[dict[str, Any]]) -> None:
        self.script = list(script)
        self.calls: list[dict[str, Any]] = []

    async def complete(self, messages: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
        self.calls.append({"messages": list(messages), **kwargs})
        msg = self.script.pop(0) if self.script else {"content": "done"}
        return {"choices": [{"message": msg}]}


@pytest.fixture()
def fake_tools(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, float, float]]:
    log: list[tuple[str, float, float]] = []

    async def run_tool(name: str, arguments: Any, **_: Any) -> str:
        loop = asyncio.get_running_loop()
        start = loop.time()
        await asyncio.sleep(0.05)
        log.append((name, start, loop.time()))
        return json.dumps({"ok": True, "action": name, "n": len(log)})

    monkeypatch.setattr(agent_mod, "run_tool", run_tool)
    return log


def _run(client: FakeClient, text: str = "do stuff") -> agent_mod.ChatResult:
    guild = SimpleNamespace(id=1)
    return asyncio.run(
        agent_mod.Agent(client).run(  # type: ignore[arg-type]
            system_prompt="sys",
            user_payload=f"Message: {text}",
            user_text=text,
            guild=guild,  # type: ignore[arg-type]
            requester=SimpleNamespace(id=2),  # type: ignore[arg-type]
            current_channel=None,
            source_message=None,
            model="x/y",
            plan=plan_for("x/y"),
        )
    )


def test_plain_reply(fake_tools: list) -> None:
    res = _run(FakeClient([{"content": "hey!"}]))
    assert res.text == "hey!" and res.tools_used == []


def test_reads_parallel_writes_sequential(fake_tools: list) -> None:
    client = FakeClient(
        [
            {
                "content": "",
                "tool_calls": [
                    _call("list_roles", {}, "a"),
                    _call("list_channels", {}, "b"),
                    _call("create_role", {"name": "x"}, "c"),
                    _call("rank", {"member": "bob", "role": "x"}, "d"),
                ],
            },
            {"content": "made the role and gave it to bob"},
        ]
    )
    res = _run(client)
    assert res.text.startswith("made the role")
    by = {n: (s, e) for n, s, e in fake_tools}
    # the two reads overlapped
    assert by["list_channels"][0] < by["list_roles"][1]
    # create_role finished before rank started (ordered writes)
    assert by["create_role"][1] <= by["rank"][0]
    # tool results go back in the original call order
    tool_msgs = [m for m in client.calls[1]["messages"] if m.get("role") == "tool"]
    assert [m["tool_call_id"] for m in tool_msgs] == ["a", "b", "c", "d"]


def test_read_cache_dropped_after_write(fake_tools: list) -> None:
    client = FakeClient(
        [
            {"content": "", "tool_calls": [_call("list_roles", {}, "a")]},
            {"content": "", "tool_calls": [_call("create_role", {"name": "x"}, "b")]},
            {"content": "", "tool_calls": [_call("list_roles", {}, "c")]},
            {"content": "ok"},
        ]
    )
    _run(client)
    assert [n for n, _s, _e in fake_tools].count("list_roles") == 2  # second read was NOT served stale


def test_repeated_identical_calls_stop_the_loop(fake_tools: list) -> None:
    same = {"content": "", "tool_calls": [_call("kick_member", {"member": "bob"}, "a")]}
    client = FakeClient([same, dict(same), {"content": "summary"}])
    res = _run(client)
    assert res.text == "summary"
    assert [n for n, _s, _e in fake_tools].count("kick_member") == 2


def test_load_tools_attaches_schemas(fake_tools: list) -> None:
    client = FakeClient(
        [
            {"content": "", "tool_calls": [_call("load_tools", {"names": "create_stats_channel"}, "a")]},
            {"content": "", "tool_calls": [_call("create_stats_channel", {"kind": "members"}, "b")]},
            {"content": "done"},
        ]
    )
    _run(client, "add a member counter")
    names = {t["function"]["name"] for t in client.calls[1]["tools"]}
    assert "create_stats_channel" in names


def test_summary_round_forbids_tool_calls(fake_tools: list) -> None:
    looping = [{"content": "", "tool_calls": [_call("list_roles", {"i": i}, f"c{i}")]} for i in range(10)]
    client = FakeClient(looping + [{"content": "final"}])
    res = _run(client)
    assert client.calls[-1]["tool_choice"] == "none"
    assert res.text  # never empty
