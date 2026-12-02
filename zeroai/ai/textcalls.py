"""Recover tool calls that a model wrote as plain text instead of structured `tool_calls`.

Some providers (notably some DeepSeek hosts) occasionally return the model's native tool-call
markup inside `content`, e.g.

    <｜DSML｜invoke name="create_slash_command">
    <｜DSML｜parameter name="name" string="true">randomphone</｜DSML｜parameter>
    <｜DSML｜parameter name="options" string="false">[...]</｜DSML｜parameter>
    </｜DSML｜invoke>

Posting that to Discord is a bug. parse_text_tool_calls() turns it back into real calls, and reports
when the markup is present but cut off (the model ran out of output room), so the caller can retry
instead of leaking half a tool call into chat.
"""

from __future__ import annotations

import json
import re
from typing import Any

_BAR = r"\s*[|｜]\s*"
_DSML_ANY = re.compile(rf"<\s*/?{_BAR}DSML{_BAR}", re.IGNORECASE)
_INVOKE = re.compile(rf"<{_BAR}DSML{_BAR}invoke\s+name\s*=\s*\"([^\"]+)\"\s*>", re.IGNORECASE)
_PARAM_OPEN = re.compile(
    rf"<{_BAR}DSML{_BAR}parameter\s+name\s*=\s*\"([^\"]+)\"(?:\s+string\s*=\s*\"(true|false)\")?\s*>",
    re.IGNORECASE,
)
_PARAM_CLOSE = re.compile(rf"<\s*/{_BAR}DSML{_BAR}parameter\s*>", re.IGNORECASE)
_BLOCK_END = re.compile(rf"<\s*/{_BAR}DSML{_BAR}(?:invoke|function_calls)\s*>", re.IGNORECASE)

# Hermes / Qwen style: <tool_call>{"name": "...", "arguments": {...}}</tool_call>
_TOOL_CALL_TAG = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.DOTALL)
_TOOL_CALL_OPEN = re.compile(r"<tool_call>", re.IGNORECASE)


def has_tool_markup(text: str) -> bool:
    return bool(text) and bool(_DSML_ANY.search(text) or _TOOL_CALL_OPEN.search(text))


def _value(raw: str, is_string: str | None) -> Any:
    if (is_string or "true").lower() == "true":
        return raw
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return raw


def _parse_dsml(text: str) -> tuple[list[dict[str, Any]], bool]:
    """Returns (calls, truncated)."""
    calls: list[dict[str, Any]] = []
    truncated = False
    invokes = list(_INVOKE.finditer(text))
    for i, inv in enumerate(invokes):
        body_end = invokes[i + 1].start() if i + 1 < len(invokes) else len(text)
        body = text[inv.end():body_end]
        args: dict[str, Any] = {}
        pos = 0
        while True:
            m = _PARAM_OPEN.search(body, pos)
            if not m:
                break
            close = _PARAM_CLOSE.search(body, m.end())
            if not close:
                truncated = True  # parameter opened but never closed: output was cut off
                break
            args[m.group(1)] = _value(body[m.end():close.start()], m.group(2))
            pos = close.end()
        if i == len(invokes) - 1 and not _BLOCK_END.search(body) and not truncated:
            # last invoke without its closing tag is fine only if every parameter closed
            truncated = bool(_PARAM_OPEN.search(body, pos))
        if truncated:
            break
        calls.append(
            {
                "id": f"textcall-{len(calls)}",
                "type": "function",
                "function": {"name": inv.group(1).strip(), "arguments": json.dumps(args, ensure_ascii=False)},
            }
        )
    return calls, truncated


def _parse_tool_call_tags(text: str) -> tuple[list[dict[str, Any]], bool]:
    calls: list[dict[str, Any]] = []
    for m in _TOOL_CALL_TAG.finditer(text):
        try:
            obj = json.loads(m.group(1))
        except json.JSONDecodeError:
            return calls, True
        name = str(obj.get("name") or "").strip()
        if not name:
            continue
        args = obj.get("arguments", obj.get("parameters", {}))
        calls.append(
            {
                "id": f"textcall-{len(calls)}",
                "type": "function",
                "function": {"name": name, "arguments": args if isinstance(args, str) else json.dumps(args)},
            }
        )
    opened = len(_TOOL_CALL_OPEN.findall(text))
    return calls, opened > len(list(_TOOL_CALL_TAG.finditer(text)))


def parse_text_tool_calls(text: str) -> tuple[list[dict[str, Any]], str, bool]:
    """(calls, visible_text_without_markup, truncated)."""
    if not has_tool_markup(text):
        return [], text, False
    if _DSML_ANY.search(text):
        calls, truncated = _parse_dsml(text)
        first = _DSML_ANY.search(text)
        visible = text[: first.start()].strip() if first else ""
    else:
        calls, truncated = _parse_tool_call_tags(text)
        first = _TOOL_CALL_OPEN.search(text)
        visible = text[: first.start()].strip() if first else ""
    if not calls and not truncated:
        truncated = True  # markup we couldn't read is never safe to post
    return calls, visible, truncated
