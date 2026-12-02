"""Slash-command sandbox: known escapes must be rejected, normal code must run."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from zeroai.slash import sandbox
from zeroai.slash.sandbox import validate_slash_code

ESCAPES = [
    # the original reported escapes
    "return str(random._os.getcwd())",
    "m = await send('x')\nreturn m._state.http.token",
    # classic object-graph walks
    "return ().__class__.__mro__[1].__subclasses__()",
    "return (1).__reduce__()",
    "return [c for c in ().__class__.__base__.__subclasses__()]",
    # imports in every shape
    "import os",
    "from os import system",
    "return __import__('os')",
    # dynamic access / evaluation
    "return getattr(send, 'cr_frame')",
    "return eval('1+1')",
    "exec('x=1')",
    "return globals()",
    "return vars()",
    "return type(send)",
    "return open('x').read()",
    # frame walking without dunders
    "c = send('x')\nreturn c.cr_frame.f_back.f_locals",
    "async def g():\n    yield 1\nreturn g().ag_frame",
    "def g():\n    yield 1\nreturn g().gi_frame.f_back",
    # str.format attribute traversal
    "return '{0.channel_id}'.format(send)",
    "return '{x}'.format_map({'x': 1})",
    # private names / name mangling
    "return random._SafeRandom__rng",
    "_x = 1",
    "def f(_a):\n    return _a",
    # class definitions (could define dunder hooks)
    "class A:\n    pass",
    "global send",
]


@pytest.mark.parametrize("code", ESCAPES)
def test_escapes_rejected(code: str) -> None:
    assert validate_slash_code(code) is not None, code


OK_CODE = [
    "await send('hello')",
    "await send('__bold underline__ is fine in strings')",
    "n = random.randint(1, 6)\nawait reply(f'you rolled {n}')",
    "for i in range(3):\n    await send(str(i))",
    "x = [i * 2 for i in range(10) if i % 2]\nreturn sum(x)",
    "e = make_embed(title='hi', description='there')\nawait send_embed(e)",
    "if options.get('user'):\n    await reply(options['user'].mention)",
]


@pytest.mark.parametrize("code", OK_CODE)
def test_normal_code_validates(code: str) -> None:
    assert validate_slash_code(code) is None, code


class _FakeChannel:
    id = 42
    name = "general"
    mention = "<#42>"

    def __init__(self) -> None:
        self.sent: list[Any] = []

    async def send(self, content: Any = None, **kwargs: Any) -> Any:
        self.sent.append(content)
        # a stand-in for discord.Message carrying something secret
        return SimpleNamespace(id=1, channel=self, jump_url="u", content=content, _state="SECRET")


def _run(code: str) -> tuple[bool, str, _FakeChannel]:
    guild = SimpleNamespace(id=1, name="g", member_count=3, stickers=[])
    member = SimpleNamespace(id=2, name="m", display_name="m", mention="<@2>", nick=None)
    ch = _FakeChannel()
    ok, summary, _n = asyncio.run(
        sandbox.run_slash_code(code, guild=guild, channel=ch, member=member, current_channel=None)  # type: ignore[arg-type]
    )
    return ok, summary, ch


def test_send_returns_plain_data() -> None:
    ok, summary, ch = _run("m = await send('hi')\nreturn m.id")
    assert ok, summary
    assert ch.sent[0] == "hi"


def test_infinite_loop_is_stopped() -> None:
    ok, summary, _ = _run("while True:\n    pass")
    assert not ok and "stopped" in summary


def test_nested_comprehension_bomb_is_stopped() -> None:
    ok, summary, _ = _run("return len([0 for a in range(100000) for b in range(100000)])")
    assert not ok and "stopped" in summary


def test_huge_range_refused() -> None:
    ok, summary, _ = _run("return len(range(10**9))")
    assert not ok
