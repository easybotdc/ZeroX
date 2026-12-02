"""Pure helpers: durations, text splitting, permission aliases, warning policy, schedule start."""

from __future__ import annotations

import time

import pytest

from zeroai.tools.common import normalize_perm_list, parse_message_ref
from zeroai.tools.community.scheduling import _parse_start
from zeroai.tools.moderation.warnings import _parse_policy
from zeroai.utils.resolve import parse_duration_seconds
from zeroai.utils.text import clean_model_text, split_message


@pytest.mark.parametrize(
    ("raw", "secs"),
    [("10m", 600), ("1h30m", 5400), ("2 hours", 7200), ("45", 45), (90, 90), ("1w", 604800), ("garbage", None)],
)
def test_parse_duration(raw: object, secs: int | None) -> None:
    assert parse_duration_seconds(raw) == secs


def test_split_message_respects_limit() -> None:
    text = ("word " * 1200).strip()
    chunks = split_message(text, 2000)
    assert all(len(c) <= 2000 for c in chunks)
    assert " ".join(chunks).split() == text.split()


def test_clean_model_text_strips_whole_fence() -> None:
    assert clean_model_text("```\nhello\n```") == "hello"
    assert clean_model_text("use `code` here") == "use `code` here"


def test_perm_aliases_and_raw_flags() -> None:
    assert normalize_perm_list("chat, see, manage_threads") == ["send_messages", "view_channel", "manage_threads"]


def test_message_ref_parsing() -> None:
    assert parse_message_ref("https://discord.com/channels/1/22/333333333333333333") == (333333333333333333, 22)
    assert parse_message_ref("123456789012345678") == (123456789012345678, None)
    assert parse_message_ref("nope") == (None, None)


def test_warning_policy_parsing() -> None:
    rules, err = _parse_policy("5:kick, 3:timeout:1h, 7:ban")
    assert err is None
    assert [r["count"] for r in rules] == [3, 5, 7]
    assert rules[0]["seconds"] == 3600
    assert _parse_policy("3:explode")[1]


def test_schedule_start() -> None:
    now = time.time()
    assert abs(_parse_start("2h") - (now + 7200)) < 5
    t = _parse_start("09:00")
    assert t is not None and now < t <= now + 86400
    assert _parse_start("2000-01-01T00:00") is None  # in the past
    assert _parse_start("whenever") is None
