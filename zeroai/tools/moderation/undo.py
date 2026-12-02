"""Undo / rollback of ZeroX's own actions.

Every tool call is written to action_log (arguments + JSON result). Reversible tools put
the ids and *previous* values they need into their result, so undo restores the exact
old state instead of guessing by name. Actions performed by an undo are logged as
already-undone, so "undo" twice never flip-flops the same change back and forth.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Awaitable, Callable

import discord

from zeroai.storage.db import db
from zeroai.tools.common import result_json
from zeroai.tools.perms import refuse

log = logging.getLogger("zeroai.tools.moderation.undo")

# How far back "undo" looks for the latest reversible action
_LOOKBACK = 100

Reverser = Callable[["_Ctx"], Awaitable[str]]


class _Ctx:
    """Everything a reverser needs about the logged action."""

    def __init__(
        self,
        guild: discord.Guild,
        requester: discord.Member,
        current_channel: Any,
        row: dict[str, Any],
    ) -> None:
        self.guild = guild
        self.requester = requester
        self.current_channel = current_channel
        self.row = row
        self.args = _loads(row.get("arguments"))
        self.res = _loads(row.get("result"))

    def pick(self, *keys: str) -> Any:
        """First non-empty value among result keys, then argument keys."""
        for src in (self.res, self.args):
            for k in keys:
                v = src.get(k)
                if v not in (None, ""):
                    return v
        return None

    async def run(self, tool: str, arguments: dict[str, Any]) -> str:
        from zeroai.tools.registry.dispatch import run_tool

        return await run_tool(
            tool,
            arguments,
            guild=self.guild,
            requester=self.requester,
            current_channel=self.current_channel,
            as_undo=True,
        )


def _loads(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    try:
        data = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _channel(ctx: _Ctx) -> Any:
    cid = ctx.pick("channel_id")
    if cid and str(cid).isdigit():
        ch = ctx.guild.get_channel(int(cid)) or ctx.guild.get_thread(int(cid))
        if ch is not None:
            return ch
    return None


async def _restore_everyone_bits(ctx: _Ctx) -> str:
    """lock/unlock/hide/unhide → put @everyone's previous bits back exactly."""
    ch = _channel(ctx)
    prev = ctx.res.get("prev")
    if ch is None or not isinstance(prev, dict):
        # Older log rows without ids/prev: fall back to the opposite tool
        opposite = {
            "lock_channel": "unlock_channel",
            "unlock_channel": "lock_channel",
            "hide_channel": "unhide_channel",
            "unhide_channel": "hide_channel",
        }[ctx.row["tool"]]
        return await ctx.run(opposite, {"channel": ctx.pick("channel_id", "channel")})
    everyone = ctx.guild.default_role
    ow = ch.overwrites_for(everyone)
    for bit, value in prev.items():
        if hasattr(ow, bit):
            setattr(ow, bit, value)
    await ch.set_permissions(everyone, overwrite=None if ow.is_empty() else ow, reason="ZeroX undo")
    return result_json(True, action="restore_overwrite", channel=ch.name)


async def _undo_ban(ctx: _Ctx) -> str:
    uid = ctx.pick("member_id", "member")
    if not uid:
        return refuse("could not tell who was banned")
    return await ctx.run("unban_member", {"user": str(uid)})


async def _undo_timeout(ctx: _Ctx) -> str:
    return await ctx.run("remove_timeout", {"member": str(ctx.pick("member_id", "member"))})


async def _undo_rank(ctx: _Ctx) -> str:
    return await ctx.run(
        "unrank", {"member": str(ctx.pick("member_id", "member")), "role": str(ctx.pick("role_id", "role"))}
    )


async def _undo_unrank(ctx: _Ctx) -> str:
    return await ctx.run(
        "rank", {"member": str(ctx.pick("member_id", "member")), "role": str(ctx.pick("role_id", "role"))}
    )


async def _undo_create_channel(ctx: _Ctx) -> str:
    cid = ctx.res.get("id")
    ch = ctx.guild.get_channel(int(cid)) if cid and str(cid).isdigit() else None
    if ch is None:
        # Never delete "some channel with that name" — it might be a different, older one
        return refuse("the created channel no longer exists (or the log has no id for it)")
    await ch.delete(reason=f"ZeroX undo of action #{ctx.row['id']}")
    return result_json(True, action="delete_channel", channel=ch.name)


async def _undo_create_role(ctx: _Ctx) -> str:
    rid = ctx.res.get("id")
    role = ctx.guild.get_role(int(rid)) if rid and str(rid).isdigit() else None
    if role is None:
        return refuse("the created role no longer exists (or the log has no id for it)")
    return await ctx.run("delete_role", {"role": str(role.id), "reason": f"undo of action #{ctx.row['id']}"})


async def _undo_slowmode(ctx: _Ctx) -> str:
    prev = ctx.res.get("previous", 0)
    return await ctx.run("set_slowmode", {"channel": ctx.pick("channel_id", "channel"), "seconds": int(prev or 0)})


async def _undo_nickname(ctx: _Ctx) -> str:
    return await ctx.run(
        "change_nickname", {"member": str(ctx.pick("member_id", "member")), "nickname": ctx.res.get("previous")}
    )


async def _undo_setting(ctx: _Ctx) -> str:
    key = ctx.pick("key")
    if not key:
        return refuse("no key found to undo setting")
    prev = ctx.res.get("previous")
    if prev is None:
        await db.a_delete_setting(ctx.guild.id, key)
        return result_json(True, action="delete_setting", key=key)
    await db.a_set_setting(ctx.guild.id, key, prev, updated_by=ctx.requester.id)
    return result_json(True, action="restore_setting", key=key)


async def _undo_memory(ctx: _Ctx) -> str:
    mid = ctx.res.get("memory_id")
    if not mid:
        return refuse("could not determine memory id")
    await db.a_delete_memory(ctx.guild.id, int(mid))
    return result_json(True, action="forget", memory_id=mid)


async def _undo_alias(ctx: _Ctx) -> str:
    name = ctx.pick("name")
    if not name:
        return refuse("no alias name found")
    await db.a_delete_alias(ctx.guild.id, name)
    return result_json(True, action="remove_alias", name=name)


async def _undo_reminder(ctx: _Ctx) -> str:
    rid = ctx.res.get("reminder_id")
    if not rid:
        return refuse("could not determine reminder id")
    await db.a_cancel_reminder(ctx.guild.id, int(rid))
    return result_json(True, action="cancel_reminder", reminder_id=rid)


async def _undo_edit_channel(ctx: _Ctx) -> str:
    ch = _channel(ctx) or (ctx.guild.get_channel(int(ctx.res["id"])) if str(ctx.res.get("id", "")).isdigit() else None)
    prev = ctx.res.get("previous")
    if ch is None or not isinstance(prev, dict) or not prev:
        return refuse("no previous channel values recorded for that edit")
    opts: dict[str, Any] = {}
    for k, v in prev.items():
        if k == "category":
            opts["category"] = ctx.guild.get_channel(int(v)) if v else None
        else:
            opts[k] = v
    await ch.edit(**opts, reason="ZeroX undo edit_channel")  # type: ignore[union-attr]
    return result_json(True, action="restore_channel", channel=ch.name, restored=list(opts))


async def _undo_edit_role(ctx: _Ctx) -> str:
    rid = ctx.res.get("id")
    role = ctx.guild.get_role(int(rid)) if rid and str(rid).isdigit() else None
    prev = ctx.res.get("previous")
    if role is None or not isinstance(prev, dict) or not prev:
        return refuse("no previous role values recorded for that edit")
    opts = dict(prev)
    if "colour" in opts:
        opts["colour"] = discord.Colour(int(opts["colour"]))
    if "permissions" in opts:
        opts["permissions"] = discord.Permissions(int(opts["permissions"]))
    await role.edit(**opts, reason="ZeroX undo")
    return result_json(True, action="restore_role", role=role.name, restored=list(opts))


def _simple(tool: str, *, keys: tuple[str, ...] = ("member_id", "member"), param: str = "member") -> Reverser:
    async def _run(ctx: _Ctx) -> str:
        return await ctx.run(tool, {param: ctx.pick(*keys)} if keys else {})

    return _run


def _undo_reaction_role(ctx: _Ctx) -> Awaitable[str]:
    return ctx.run(
        "remove_reaction_role",
        {"emoji": ctx.pick("emoji"), "role": ctx.pick("role_id", "role"), "message_id": ctx.pick("message_id")},
    )


REVERSERS: dict[str, Reverser] = {
    "ban_member": _undo_ban,
    "tempban_member": _undo_ban,
    "softban_member": lambda ctx: _refuse_async("softban already unbanned them — nothing to undo"),
    "timeout_member": _undo_timeout,
    "lock_channel": _restore_everyone_bits,
    "unlock_channel": _restore_everyone_bits,
    "hide_channel": _restore_everyone_bits,
    "unhide_channel": _restore_everyone_bits,
    "rank": _undo_rank,
    "temprole_member": _undo_rank,
    "unrank": _undo_unrank,
    "create_channel": _undo_create_channel,
    "create_text_channel": _undo_create_channel,
    "create_voice_channel": _undo_create_channel,
    "create_announcement_channel": _undo_create_channel,
    "create_forum_channel": _undo_create_channel,
    "create_category": _undo_create_channel,
    "clone_channel": _undo_create_channel,
    "create_role": _undo_create_role,
    "copy_role": _undo_create_role,
    "edit_channel": _undo_edit_channel,
    "edit_role": _undo_edit_role,
    "set_role_permissions": _undo_edit_role,
    "set_slowmode": _undo_slowmode,
    "change_nickname": _undo_nickname,
    "remember": _undo_memory,
    "set_setting": _undo_setting,
    "set_alias": _undo_alias,
    "create_reminder": _undo_reminder,
    "enable_raid_mode": _simple("disable_raid_mode", keys=()),
    "disable_raid_mode": _simple("enable_raid_mode", keys=()),
    "lockdown_server": _simple("unlockdown_server", keys=()),
    "watch_member": _simple("unwatch_member"),
    "quarantine_member": _simple("unquarantine_member"),
    "pin_sticky": _simple("clear_sticky", keys=("channel_id", "channel"), param="channel"),
    "add_reaction_role": _undo_reaction_role,
    "lock_category": _simple("unlock_category", keys=("category",), param="category"),
    "unlock_category": _simple("lock_category", keys=("category",), param="category"),
}

_NOT_UNDOABLE = {
    "kick_member": "kicks can't be undone — the bot can't force someone to rejoin (create_invite and send it to them)",
    "purge_messages": "deleted messages are gone for good",
    "purge_user_messages": "deleted messages are gone for good",
    "delete_message": "deleted messages are gone for good",
    "delete_channel": "deleted channels can't be restored (restore_server_template can rebuild layout)",
    "delete_role": "deleted roles can't be restored (restore_server_template can rebuild them)",
}


async def _refuse_async(msg: str) -> str:
    return refuse(msg)


async def undo_last_action(
    guild: discord.Guild,
    action_id: int | str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **_: Any,
) -> str:
    """Reverse the latest reversible ZeroX action (or a specific action_id)."""
    if requester is None:
        return refuse("internal: missing requester")

    if action_id is not None and str(action_id).strip():
        try:
            aid = int(str(action_id).strip().lstrip("#"))
        except ValueError:
            return refuse("action_id must be an integer")
        row = await db.a_get_action(guild.id, aid)
        if row is None:
            return refuse(f"action #{aid} not found")
        if row.get("undone"):
            return refuse(f"action #{aid} was already undone")
        if not row.get("ok"):
            return refuse(f"action #{aid} failed originally — nothing to undo")
    else:
        actions = await db.a_recent_actions(guild.id, limit=_LOOKBACK)
        row = next(
            (a for a in actions if a.get("ok") and not a.get("undone") and a.get("tool") in REVERSERS),
            None,
        )
        if row is None:
            return refuse("no undoable actions in recent history")

    tool = str(row.get("tool"))
    reverser = REVERSERS.get(tool)
    if reverser is None:
        return refuse(_NOT_UNDOABLE.get(tool, f"{tool} can't be automatically reversed"))

    ctx = _Ctx(guild, requester, current_channel, row)
    try:
        outcome = await reverser(ctx)
    except discord.Forbidden:
        return refuse("bot forbidden from reversing that")
    except discord.HTTPException as exc:
        return refuse(f"discord error while undoing: {exc}")

    if _loads(outcome).get("ok") is False:
        return refuse(f"undo of #{row['id']} ({tool}) failed: {_loads(outcome).get('error')}")

    await db.a_mark_action_undone(guild.id, int(row["id"]))
    return result_json(
        True,
        action="undo",
        reversed_action_id=row["id"],
        reversed_tool=tool,
        originally_by=row.get("actor_name"),
        outcome=_loads(outcome) or outcome,
    )


async def list_undoable_actions(
    guild: discord.Guild,
    limit: int | str | None = 10,
    **_: Any,
) -> str:
    """Recent actions that undo_last_action can reverse (newest first)."""
    try:
        cap = max(1, min(int(limit or 10), 25))
    except (TypeError, ValueError):
        cap = 10
    actions = await db.a_recent_actions(guild.id, limit=_LOOKBACK)
    rows = [
        {
            "id": a["id"],
            "tool": a["tool"],
            "by": a.get("actor_name"),
            "at": a.get("created_at"),
        }
        for a in actions
        if a.get("ok") and not a.get("undone") and a.get("tool") in REVERSERS
    ][:cap]
    return result_json(True, action="list_undoable_actions", count=len(rows), actions=rows)
