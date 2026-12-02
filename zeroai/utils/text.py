"""Small text helpers: mention stripping, reply splitting, fence cleanup."""

from __future__ import annotations

import re
from typing import Iterable

from zeroai.core.config import DISCORD_MAX_CHARS

# Accidental markdown fences the model sometimes wraps around replies / JSON.
_FENCE_RE = re.compile(
    r"^```(?:json|text|markdown|md)?\s*\n?(.*?)\n?```\s*$",
    re.DOTALL | re.IGNORECASE,
)


def strip_bot_mention(content: str, bot_user_id: int) -> str:
    """
    Remove only this bot's <@id> / <@!id> mentions from message text.
    Other user/role/channel mentions are kept so the model can resolve them.
    """
    if not content:
        return ""
    pattern = re.compile(rf"<@!?{bot_user_id}>\s*", re.IGNORECASE)
    return pattern.sub("", content).strip()


def clean_model_text(text: str) -> str:
    """Strip wrapping markdown code fences from model output if the whole reply is fenced."""
    if not text:
        return ""
    stripped = text.strip()
    match = _FENCE_RE.match(stripped)
    if match:
        return match.group(1).strip()
    return stripped


def split_message(text: str, limit: int = DISCORD_MAX_CHARS) -> list[str]:
    """
    Split `text` into chunks that fit Discord's character limit.

    Prefers splitting on newlines, then spaces; hard-cuts as a last resort.
    """
    if not text:
        return []
    text = text.strip()
    if len(text) <= limit:
        return [text]

    chunks: list[str] = []
    remaining = text
    while remaining:
        if len(remaining) <= limit:
            chunks.append(remaining)
            break

        window = remaining[:limit]
        # Prefer paragraph / line break
        split_at = window.rfind("\n")
        if split_at < limit // 3:
            split_at = window.rfind(" ")
        if split_at < limit // 3:
            split_at = limit

        chunks.append(remaining[:split_at].rstrip())
        remaining = remaining[split_at:].lstrip()

    return [c for c in chunks if c]


# Honest fallback when a request fails and no more specific reason is known.
# (MimicBot used random fake excuses like "my discord is lagging" here — they read as lies.)
GENERIC_FAIL_REPLY = (
    "⚠️ That request failed on my side, so I don't have an answer. "
    "The bot console has the error; try again, or rephrase it."
)
API_FAIL_REPLIES: tuple[str, ...] = (GENERIC_FAIL_REPLY,)


def pick_fail_reply(seed: int | None = None) -> str:
    """The honest generic failure line (kept as a function for existing callers)."""
    return GENERIC_FAIL_REPLY


def describe_error(exc: BaseException) -> str:
    """Short, user-safe description of an exception for a Discord reply."""
    name = type(exc).__name__
    detail = str(exc).strip().replace("\n", " ")
    if len(detail) > 160:
        detail = detail[:159] + "…"
    return f"{name}: {detail}" if detail else name


def truncate(text: str, max_len: int = 500) -> str:
    if len(text) <= max_len:
        return text
    return text[: max_len - 1].rstrip() + "…"


def join_lines(lines: Iterable[str]) -> str:
    return "\n".join(line for line in lines if line is not None)


_CUSTOM_EMOJI_RE = re.compile(r"^<a?:(?P<name>\w+):(?P<id>\d+)>$")


def emoji_equiv_keys(value: object) -> set[str]:
    """All string forms that mean the same Discord emoji (unicode or custom id)."""
    keys: set[str] = set()
    if value is None:
        return keys
    eid = getattr(value, "id", None)
    name = getattr(value, "name", None)
    if eid:
        keys.add(str(eid))
        if name:
            keys.add(f"{name}:{eid}")
            keys.add(f"<:{name}:{eid}>")
            keys.add(f"<a:{name}:{eid}>")
    text = str(value).strip()
    if not text:
        return keys
    keys.add(text)
    custom = _CUSTOM_EMOJI_RE.match(text)
    if custom:
        keys.add(custom.group("id"))
        keys.add(f"{custom.group('name')}:{custom.group('id')}")
        keys.add(f"<:{custom.group('name')}:{custom.group('id')}>")
        keys.add(f"<a:{custom.group('name')}:{custom.group('id')}>")
        return keys
    if ":" in text and not text.startswith("<"):
        tail = text.rsplit(":", 1)[-1]
        if tail.isdigit():
            keys.add(tail)
    if text.isdigit():
        keys.add(text)
    return keys


def emoji_matches(stored: str | None, incoming: object) -> bool:
    if not stored:
        return False
    return bool(emoji_equiv_keys(stored) & emoji_equiv_keys(incoming))
