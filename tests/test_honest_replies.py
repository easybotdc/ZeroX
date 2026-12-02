"""The AI must never post fake excuses or raw tool-call markup (regression for the 'ZeroX lied' bug)."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import discord

from zeroai.ai.agent import Agent
from zeroai.ai.context import plan_for
from zeroai.ai.textcalls import parse_text_tool_calls

DSML = (
    '<｜DSML｜function_calls>\n'
    '<｜DSML｜invoke name="create_slash_command">\n'
    '<｜DSML｜parameter name="name" string="true">randomphone</｜DSML｜parameter>\n'
    '<｜DSML｜parameter name="options" string="false">[{"type": "string", "name": "brand", "required": true}]</｜DSML｜parameter>\n'
    '<｜DSML｜parameter name="code" string="true">import random as _r\nDATA = {"apple": []}</｜DSML｜parameter>\n'
    '</｜DSML｜invoke>\n'
    '</｜DSML｜function_calls>'
)
# same thing, but with ASCII bars and spaces like the Discord screenshot, and cut off mid-parameter
DSML_CUT = '< | DSML |  invoke name="create_slash_command">\n< | DSML |  parameter name="code" string="true">DATA = {"apple": ['


def test_parse_dsml_into_real_call():
    calls, visible, broken = parse_text_tool_calls("on it!\n" + DSML)
    assert not broken and visible == "on it!"
    assert calls[0]["function"]["name"] == "create_slash_command"
    args = json.loads(calls[0]["function"]["arguments"])
    assert args["name"] == "randomphone" and args["options"][0]["name"] == "brand"
    assert args["code"].startswith("import random")


def test_cut_off_dsml_is_flagged_not_posted():
    calls, visible, broken = parse_text_tool_calls(DSML_CUT)
    assert broken and calls == [] and visible == ""


def test_tool_call_tags():
    calls, _, broken = parse_text_tool_calls('<tool_call>{"name": "list_roles", "arguments": {}}</tool_call>')
    assert not broken and calls[0]["function"]["name"] == "list_roles"


class Client:
    def __init__(self, replies):
        self.replies = list(replies)
        self.config = SimpleNamespace(reasoning_effort="")
        self.max_tokens_seen = []

    async def complete(self, messages, **kw):
        self.max_tokens_seen.append(kw.get("max_tokens"))
        return self.replies.pop(0)


def _msg(content, finish="stop"):
    return {"choices": [{"message": {"content": content}, "finish_reason": finish}]}


def _run(client):
    m = MagicMock(spec=discord.Member)
    m.id = 5
    m.guild = SimpleNamespace(id=1, owner_id=5)
    m.guild_permissions = SimpleNamespace(administrator=True)
    m.roles = []
    return asyncio.run(
        Agent(client).run(
            system_prompt="s", user_payload="Message: x", user_text="make /randomphone", guild=SimpleNamespace(id=1),
            requester=m, current_channel=None, source_message=None, model="m", plan=plan_for("m", 0),
        )
    )


FAKE_EXCUSES = ("lagging", "brb", "hiccup", "brain", "glitched", "freeze")


def test_cut_off_twice_gives_honest_message_never_markup():
    client = Client([_msg(DSML_CUT, "length"), _msg(DSML_CUT, "length")])
    res = _run(client)
    assert "DSML" not in res.text and "cut off" in res.text
    assert not any(w in res.text.lower() for w in FAKE_EXCUSES)
    assert client.max_tokens_seen[1] and client.max_tokens_seen[1] > 3000  # retried with more room


def test_empty_answer_is_honest():
    res = _run(Client([_msg("", "stop")]))
    assert "empty answer" in res.text and not any(w in res.text.lower() for w in FAKE_EXCUSES)


def test_dsml_text_runs_the_tool(monkeypatch):
    ran = []

    async def fake_run_tool(name, arguments, **kw):
        ran.append((name, json.loads(arguments)))
        return json.dumps({"ok": True, "action": name})

    monkeypatch.setattr("zeroai.ai.agent.run_tool", fake_run_tool)
    res = _run(Client([_msg(DSML), _msg("made /randomphone")]))
    assert ran and ran[0][0] == "create_slash_command" and ran[0][1]["name"] == "randomphone"
    assert res.text == "made /randomphone"


def _call_msg(args_text, finish="stop"):
    return {"choices": [{"message": {"content": "", "tool_calls": [
        {"id": "c1", "type": "function", "function": {"name": "purge_messages", "arguments": args_text}}]},
        "finish_reason": finish}]}


def test_cut_off_tool_call_is_retried_not_run(monkeypatch):
    ran = []

    async def fake_run_tool(name, arguments, **kw):
        ran.append(arguments)
        return json.dumps({"ok": True})

    monkeypatch.setattr("zeroai.ai.agent.run_tool", fake_run_tool)
    client = Client([_call_msg('{"count": 5', "length"), _call_msg('{"count": 5}'), _msg("purged 5")])
    res = _run(client)
    assert ran == ['{"count": 5}'] and res.text == "purged 5"
    assert client.max_tokens_seen[1] and client.max_tokens_seen[1] > 6000


def test_invalid_json_arguments_never_run_with_defaults(monkeypatch):
    ran = []

    async def fake_run_tool(name, arguments, **kw):
        ran.append(arguments)
        return json.dumps({"ok": True})

    monkeypatch.setattr("zeroai.ai.agent.run_tool", fake_run_tool)
    res = _run(Client([_call_msg('{"count": 5,,}'), _msg("couldn't run it, retrying is needed")]))
    assert ran == []  # purge was NOT run with {} defaults
    assert res.text
