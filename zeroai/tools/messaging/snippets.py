"""Named canned text stored in SQLite — not send_message and not macros."""

from __future__ import annotations

import re
from typing import Any

import discord

from zeroai.core.config import DISCORD_MAX_CHARS
from zeroai.storage.db import db
from zeroai.tools.common import result_json
from zeroai.tools.perms import bot_member, refuse
from zeroai.utils.resolve import resolve_channel

_NAME_RE = re.compile(r"^[a-z0-9_-]{1,32}$")
_MAX_SNIPPETS = 40
_MAX_CONTENT = 2000


def _norm_name(raw: str | None) -> str | None:
    if not raw:
        return None
    name = str(raw).strip().lower().replace(" ", "_")
    name = re.sub(r"[^a-z0-9_-]", "", name)
    return name if _NAME_RE.fullmatch(name) else None


def _messageable(ch: Any) -> discord.abc.Messageable | None:
    if isinstance(ch, (discord.TextChannel, discord.Thread, discord.VoiceChannel, discord.StageChannel)):
        return ch
    return None


async def save_snippet(
    guild: discord.Guild,
    name: str | None = None,
    content: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    if requester is None:
        return refuse("internal: missing requester")
    clean = _norm_name(name)
    if not clean:
        return refuse("invalid snippet name — use 1–32 lowercase letters, numbers, _ or -")
    text = (content or "").strip()
    if not text:
        return refuse("snippet content is required")
    if len(text) > _MAX_CONTENT:
        return refuse(f"snippet content too long (max {_MAX_CONTENT})")

    existing = await db.a_list_snippets(guild.id)
    names = {str(r.get("name") or "") for r in existing}
    if clean not in names and len(existing) >= _MAX_SNIPPETS:
        return refuse(f"this server already has {_MAX_SNIPPETS} snippets")

    await db.a_upsert_snippet(
        guild_id=guild.id,
        name=clean,
        content=text,
        created_by=requester.id,
        created_by_name=getattr(requester, "display_name", None) or requester.name,
    )
    return result_json(
        True,
        action="save_snippet",
        name=clean,
        chars=len(text),
        replaced=clean in names,
    )


async def post_snippet(
    guild: discord.Guild,
    name: str | None = None,
    channel: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    """Send stored canned text as ZeroX. Does not accept freeform / media like send_message."""
    if requester is None:
        return refuse("internal: missing requester")
    clean = _norm_name(name)
    if not clean:
        return refuse("invalid snippet name")
    row = await db.a_get_snippet(guild.id, clean)
    if row is None:
        return refuse(f"no snippet named {clean}")
    text = str(row.get("content") or "").strip()
    if not text:
        return refuse("snippet is empty")
    if len(text) > DISCORD_MAX_CHARS:
        text = text[:DISCORD_MAX_CHARS]

    ch = resolve_channel(guild, channel, fallback=current_channel)
    target = _messageable(ch)
    if target is None:
        return refuse("channel not found / not messageable")

    me = bot_member(guild)
    if me is None:
        return refuse("bot member not available")
    perms = ch.permissions_for(me)  # type: ignore[union-attr]
    if not (perms.send_messages or perms.administrator):
        return refuse("bot lacks Send Messages in that channel")

    try:
        msg = await target.send(  # type: ignore[union-attr]
            text,
            allowed_mentions=discord.AllowedMentions(everyone=False, users=True, roles=True),
        )
    except discord.Forbidden:
        return refuse("bot forbidden from posting in that channel")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    return result_json(
        True,
        action="post_snippet",
        name=clean,
        message_id=str(msg.id),
        channel_id=str(msg.channel.id),
        jump_url=msg.jump_url,
    )


async def list_snippets(
    guild: discord.Guild,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    rows = await db.a_list_snippets(guild.id)
    out = []
    for r in rows:
        body = str(r.get("content") or "")
        out.append(
            {
                "name": r.get("name"),
                "chars": len(body),
                "preview": body[:160],
                "by": r.get("created_by_name"),
            }
        )
    return result_json(True, action="list_snippets", count=len(out), snippets=out)


async def delete_snippet(
    guild: discord.Guild,
    name: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    if requester is None:
        return refuse("internal: missing requester")
    clean = _norm_name(name)
    if not clean:
        return refuse("invalid snippet name")
    ok = await db.a_delete_snippet(guild.id, clean)
    if not ok:
        return refuse(f"no snippet named {clean}")
    return result_json(True, action="delete_snippet", name=clean)
