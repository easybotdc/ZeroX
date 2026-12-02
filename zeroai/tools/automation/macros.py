"""Named tool sequences (macros) — run from chat without creating a slash command."""

from __future__ import annotations

import json
import re
from typing import Any

import discord

from zeroai.slash.sync import substitute_vars
from zeroai.storage.db import db
from zeroai.tools.common import result_json
from zeroai.tools.perms import refuse

_NAME_RE = re.compile(r"^[a-z0-9_-]{1,32}$")
_MAX_MACROS = 40
_MAX_ACTIONS = 15
_BLOCKED = frozenset(
    {
        "create_slash_command",
        "edit_slash_command",
        "delete_slash_command",
        "list_slash_commands",
        "create_macro",
        "run_macro",
        "delete_macro",
        "list_macros",
        "schedule_tool",
        "load_tools",
        "list_tools",
    }
)


def _norm_name(raw: str | None) -> str | None:
    if not raw:
        return None
    name = str(raw).strip().lower().replace(" ", "_")
    name = re.sub(r"[^a-z0-9_-]", "", name)
    return name if _NAME_RE.fullmatch(name) else None


def _parse_actions(raw: Any) -> tuple[list[dict[str, Any]] | None, str | None]:
    if raw is None:
        return None, "actions required"
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return None, "actions must be a JSON array of {tool, arguments}"
    if not isinstance(raw, list) or not raw:
        return None, "actions must be a non-empty array"
    if len(raw) > _MAX_ACTIONS:
        return None, f"max {_MAX_ACTIONS} actions per macro"

    from zeroai.tools.registry.dispatch import HANDLERS

    out: list[dict[str, Any]] = []
    for i, step in enumerate(raw):
        if not isinstance(step, dict):
            return None, f"actions[{i}] must be an object"
        tool = str(step.get("tool") or step.get("name") or "").strip()
        if not tool:
            return None, f"actions[{i}] missing tool"
        if tool in _BLOCKED:
            return None, f"can't embed {tool} in a macro"
        if tool not in HANDLERS:
            return None, f"unknown tool in actions[{i}]: {tool}"
        args = step.get("arguments") if "arguments" in step else step.get("args")
        if args is None:
            args = {k: v for k, v in step.items() if k not in {"tool", "name", "arguments", "args"}}
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except json.JSONDecodeError:
                return None, f"actions[{i}].arguments must be an object"
        if not isinstance(args, dict):
            args = {}
        out.append({"tool": tool, "arguments": args})
    return out, None


async def create_macro(
    guild: discord.Guild,
    name: str | None = None,
    actions: Any = None,
    description: str | None = None,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    if requester is None:
        return refuse("internal: missing requester")
    clean = _norm_name(name)
    if not clean:
        return refuse("invalid macro name — use 1–32 lowercase letters, numbers, _ or -")
    parsed, err = _parse_actions(actions)
    if err or parsed is None:
        return refuse(err or "invalid actions")
    existing = await db.a_list_macros(guild.id)
    if clean not in {r["name"] for r in existing} and len(existing) >= _MAX_MACROS:
        return refuse(f"max {_MAX_MACROS} macros per server")
    await db.a_upsert_macro(
        guild_id=guild.id,
        name=clean,
        description=(description or "")[:200],
        actions=parsed,
        created_by=requester.id,
        created_by_name=getattr(requester, "display_name", None) or requester.name,
    )
    return result_json(
        True,
        action="create_macro",
        name=clean,
        steps=[a["tool"] for a in parsed],
        note="Run later with run_macro name=...",
    )


async def list_macros(guild: discord.Guild, **_: Any) -> str:
    rows = await db.a_list_macros(guild.id)
    out = []
    for r in rows:
        try:
            acts = json.loads(r.get("actions_json") or "[]")
        except json.JSONDecodeError:
            acts = []
        out.append(
            {
                "name": r["name"],
                "description": r["description"],
                "tools": [a.get("tool") for a in acts if isinstance(a, dict)],
            }
        )
    return result_json(True, action="list_macros", count=len(out), macros=out)


async def delete_macro(
    guild: discord.Guild,
    name: str | None = None,
    **_: Any,
) -> str:
    clean = _norm_name(name)
    if not clean:
        return refuse("invalid macro name")
    ok = await db.a_delete_macro(guild.id, clean)
    if not ok:
        return refuse(f"no macro named {clean}")
    return result_json(True, action="delete_macro", name=clean)


async def run_macro(
    guild: discord.Guild,
    name: str | None = None,
    details: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    source_message: discord.Message | None = None,
    **_: Any,
) -> str:
    if requester is None:
        return refuse("internal: missing requester")
    clean = _norm_name(name)
    if not clean:
        return refuse("invalid macro name")
    row = await db.a_get_macro(guild.id, clean)
    if row is None:
        return refuse(f"no macro named {clean}")
    try:
        actions = json.loads(row.get("actions_json") or "[]")
    except json.JSONDecodeError:
        return refuse("macro actions are corrupt — recreate it")
    if not isinstance(actions, list) or not actions:
        return refuse("macro has no actions")

    from zeroai.tools.registry.dispatch import run_tool

    vars_ = {"details": details or ""}
    lines: list[str] = []
    all_ok = True
    for step in actions:
        if not isinstance(step, dict):
            continue
        tool = str(step.get("tool") or "")
        args = substitute_vars(step.get("arguments") or {}, vars_)
        result = await run_tool(
            tool,
            args,
            guild=guild,
            requester=requester,
            current_channel=current_channel,
            source_message=source_message,
        )
        ok = True
        err = None
        try:
            parsed = json.loads(result) if isinstance(result, str) else {}
            if isinstance(parsed, dict):
                ok = parsed.get("ok", True) is not False
                err = parsed.get("error")
        except (json.JSONDecodeError, TypeError):
            pass
        if ok:
            lines.append(f"✓ {tool}")
        else:
            all_ok = False
            lines.append(f"✗ {tool}: {err or 'failed'}")
    return result_json(
        all_ok,
        action="run_macro",
        name=clean,
        summary=" · ".join(lines) if lines else "no steps",
        error=None if all_ok else "one or more steps failed",
    )
