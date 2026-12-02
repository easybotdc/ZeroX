"""File exports posted straight into the channel (CSV member lists, channel transcripts).

Exports are uploaded as attachments instead of being pasted into the AI context — they'd
cost thousands of tokens and the model can't hand anyone a file anyway.
"""

from __future__ import annotations

import csv
import io
from typing import Any

import discord

from zeroai.tools.common import messageable, result_json
from zeroai.tools.perms import refuse
from zeroai.utils.resolve import resolve_channel, resolve_role

_MAX_TRANSCRIPT = 2000


async def _upload(channel: Any, data: bytes, filename: str, content: str) -> int | None:
    if channel is None or not hasattr(channel, "send"):
        return None
    try:
        msg = await channel.send(
            content,
            file=discord.File(io.BytesIO(data), filename=filename),
            allowed_mentions=discord.AllowedMentions.none(),
        )
    except discord.HTTPException:
        return None
    return msg.id


async def export_members(
    guild: discord.Guild,
    role: str | None = None,
    include_bots: bool | str | None = False,
    *,
    current_channel: Any = None,
    **_: Any,
) -> str:
    """Upload a CSV of members (optionally only those with `role`): id, name, joined, roles…"""
    from zeroai.tools.common import parse_bool

    members = list(guild.members)
    label = "all"
    if role:
        r = resolve_role(guild, role)
        if r is None:
            return refuse("role not found")
        members = list(r.members)
        label = r.name
    if not parse_bool(include_bots, False):
        members = [m for m in members if not m.bot]

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["id", "username", "display_name", "bot", "joined_at", "account_created", "top_role", "roles"])
    for m in sorted(members, key=lambda x: x.joined_at or x.created_at):
        writer.writerow(
            [
                m.id,
                m.name,
                m.display_name,
                m.bot,
                m.joined_at.isoformat() if m.joined_at else "",
                m.created_at.isoformat(),
                m.top_role.name,
                "; ".join(r.name for r in m.roles if not r.is_default()),
            ]
        )
    msg_id = await _upload(
        current_channel,
        buf.getvalue().encode("utf-8"),
        f"members-{guild.id}.csv",
        f"📄 member export ({label}, {len(members)} rows)",
    )
    if msg_id is None:
        return refuse("couldn't upload the file here (need Attach Files)")
    return result_json(True, action="export_members", rows=len(members), role=label, posted_file=True)


async def export_channel_transcript(
    guild: discord.Guild,
    channel: str | None = None,
    limit: int | str | None = 500,
    *,
    current_channel: Any = None,
    **_: Any,
) -> str:
    """Upload a .txt transcript of a channel's recent messages (evidence / archiving)."""
    src = messageable(resolve_channel(guild, channel, fallback=current_channel))
    if src is None:
        return refuse("channel not found / not messageable")
    try:
        cap = max(1, min(int(limit or 500), _MAX_TRANSCRIPT))
    except (TypeError, ValueError):
        cap = 500
    lines: list[str] = []
    try:
        async for msg in src.history(limit=cap, oldest_first=False):
            body = msg.content or ""
            if msg.attachments:
                body += " " + " ".join(a.url for a in msg.attachments)
            if msg.embeds and not body:
                body = "[embed] " + (msg.embeds[0].title or msg.embeds[0].description or "")[:200]
            lines.append(f"[{msg.created_at:%Y-%m-%d %H:%M}] {msg.author} ({msg.author.id}): {body}")
    except discord.HTTPException as exc:
        return refuse(f"couldn't read that channel: {exc}")
    lines.reverse()
    name = getattr(src, "name", str(src.id))
    header = f"#{name} — {len(lines)} messages\n\n"
    msg_id = await _upload(
        current_channel,
        (header + "\n".join(lines)).encode("utf-8"),
        f"transcript-{name}.txt",
        f"🗂️ transcript of #{name} ({len(lines)} messages)",
    )
    if msg_id is None:
        return refuse("couldn't upload the file here (need Attach Files)")
    return result_json(True, action="export_channel_transcript", channel=name, messages=len(lines), posted_file=True)
