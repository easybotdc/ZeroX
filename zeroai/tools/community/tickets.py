"""Private staff ticket text channels — not generic create_text_channel."""

from __future__ import annotations

import re
from typing import Any

import discord

from zeroai.storage.db import db
from zeroai.tools.common import resolve_category, result_json
from zeroai.tools.perms import bot_member, can_manage_channel, refuse
from zeroai.utils.resolve import resolve_channel, resolve_member

_SETTING_KEY = "ticket_category_id"
_MAX_OPEN = 25
_DEFAULT_CATEGORY = "tickets"


def _slug(text: str) -> str:
    raw = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return (raw or "open")[:80]


def _as_int(raw: Any) -> int | None:
    if raw is None or raw == "":
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _ticket_overwrites(
    guild: discord.Guild,
    me: discord.Member,
    opener: discord.Member,
    extra: discord.Member | None,
) -> dict[Any, discord.PermissionOverwrite]:
    hidden = discord.PermissionOverwrite(view_channel=False, send_messages=False)
    shown = discord.PermissionOverwrite(
        view_channel=True,
        send_messages=True,
        read_message_history=True,
        attach_files=True,
        embed_links=True,
    )
    bot_ow = discord.PermissionOverwrite(
        view_channel=True,
        send_messages=True,
        read_message_history=True,
        manage_channels=True,
        manage_messages=True,
        attach_files=True,
        embed_links=True,
    )
    mapping: dict[Any, discord.PermissionOverwrite] = {
        guild.default_role: hidden,
        opener: shown,
        me: bot_ow,
    }
    if extra is not None and extra.id not in {opener.id, me.id}:
        mapping[extra] = shown
    for role in guild.roles:
        if role.is_default() or role.managed or role in mapping:
            continue
        perms = role.permissions
        if perms.administrator or perms.kick_members or perms.ban_members or perms.manage_guild:
            mapping[role] = shown
    return mapping


async def _ticket_category(guild: discord.Guild) -> discord.CategoryChannel | None:
    stored = await db.a_get_setting(guild.id, _SETTING_KEY)
    cid = _as_int(stored)
    if cid is not None:
        ch = guild.get_channel(cid)
        if isinstance(ch, discord.CategoryChannel):
            return ch
        try:
            fetched = await guild.fetch_channel(cid)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            fetched = None
        if isinstance(fetched, discord.CategoryChannel):
            return fetched
    return None


async def setup_ticket_category(
    guild: discord.Guild,
    name: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    if requester is None:
        return refuse("internal: missing requester")
    me = bot_member(guild)
    if me is None or not (me.guild_permissions.manage_channels or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Channels")

    label = (name or "").strip() or _DEFAULT_CATEGORY
    cat, _cerr = resolve_category(guild, label)
    created = False
    if cat is None:
        try:
            cat = await guild.create_category(
                name=label[:100],
                reason=f"ZeroX setup_ticket_category by {requester}",
            )
            created = True
        except discord.Forbidden:
            return refuse("bot forbidden from creating a category")
        except discord.HTTPException as exc:
            return refuse(f"discord error: {exc}")

    await db.a_set_setting(guild.id, _SETTING_KEY, str(cat.id), updated_by=requester.id)
    return result_json(
        True,
        action="setup_ticket_category",
        category=cat.name,
        category_id=str(cat.id),
        created=created,
    )


async def open_staff_ticket(
    guild: discord.Guild,
    topic: str | None = None,
    member: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    """Open a private staff text channel hidden from @everyone."""
    if requester is None:
        return refuse("internal: missing requester")
    subject = (topic or "").strip()
    if not subject:
        return refuse("topic is required")
    subject = subject[:1024]

    open_count = await db.a_count_open_tickets(guild.id)
    if open_count >= _MAX_OPEN:
        return refuse(f"this server already has {_MAX_OPEN} open tickets")

    me = bot_member(guild)
    if me is None:
        return refuse("bot member not available")
    if not (me.guild_permissions.manage_channels or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Channels")

    cat = await _ticket_category(guild)
    if cat is None:
        return refuse("no ticket category — run setup_ticket_category first")

    about: discord.Member | None = None
    if member and str(member).strip():
        about = await resolve_member(guild, member)
        if about is None:
            return refuse("member not found")

    overwrites = _ticket_overwrites(guild, me, requester, about)
    ch_name = f"ticket-{_slug(subject)}"[:100]
    try:
        ch = await guild.create_text_channel(
            name=ch_name,
            category=cat,
            topic=subject,
            overwrites=overwrites,
            reason=f"ZeroX open_staff_ticket by {requester}",
        )
    except discord.Forbidden:
        return refuse("bot forbidden from creating a ticket channel")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    tid = await db.a_add_ticket(
        guild_id=guild.id,
        channel_id=ch.id,
        opener_id=requester.id,
        opener_name=getattr(requester, "display_name", None) or requester.name,
        topic=subject,
    )
    if tid:
        try:
            await ch.edit(name=f"ticket-{int(tid)}"[:100], reason="ZeroX ticket id")
        except (discord.Forbidden, discord.HTTPException, TypeError, ValueError):
            pass

    lines = [f"Staff ticket from {requester.mention}", f"Topic: {subject}"]
    if about is not None:
        lines.append(f"About: {about.mention}")
    try:
        await ch.send(
            "\n".join(lines),
            allowed_mentions=discord.AllowedMentions(everyone=False, users=True, roles=False),
        )
    except discord.HTTPException:
        pass

    return result_json(
        True,
        action="open_staff_ticket",
        ticket_id=tid,
        channel=ch.name,
        channel_id=str(ch.id),
        topic=subject[:200],
        about=str(about) if about else None,
    )


async def close_staff_ticket(
    guild: discord.Guild,
    channel: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    """Close the DB row for a ticket channel, then delete that channel."""
    if requester is None:
        return refuse("internal: missing requester")
    ch = resolve_channel(guild, channel, fallback=current_channel)
    if ch is None or isinstance(ch, discord.Thread):
        return refuse("ticket channel not found")
    if not isinstance(ch, discord.TextChannel):
        return refuse("close_staff_ticket only deletes private ticket text channels")

    row = await db.a_get_ticket_by_channel(guild.id, ch.id)
    if row is None:
        return refuse("that channel is not an open staff ticket")

    tid = _as_int(row.get("id") if isinstance(row, dict) else None)
    if tid is None:
        return refuse("ticket row is missing an id")

    ok, why = can_manage_channel(guild, ch)
    if not ok:
        return refuse(why)

    transcript_posted = await _post_transcript(guild, ch, tid, row)
    await db.a_close_ticket(guild.id, tid)
    try:
        await ch.delete(reason=f"ZeroX close_staff_ticket by {requester}")
    except discord.Forbidden:
        return refuse("ticket closed in db but bot forbidden from deleting the channel")
    except discord.HTTPException as exc:
        return refuse(f"ticket closed in db but discord error deleting channel: {exc}")

    return result_json(
        True,
        action="close_staff_ticket",
        ticket_id=tid,
        channel_id=str(ch.id),
        topic=(row.get("topic") if isinstance(row, dict) else None),
        transcript_posted=transcript_posted,
    )


async def _post_transcript(
    guild: discord.Guild,
    ch: discord.TextChannel,
    tid: int,
    row: dict[str, Any],
) -> bool:
    """Save the ticket's messages as a .txt in the modlog channel before the channel is deleted."""
    import io

    raw = await db.a_get_setting(guild.id, "modlog_channel_id")
    log_ch = guild.get_channel(int(raw)) if raw and str(raw).isdigit() else None
    if log_ch is None or not hasattr(log_ch, "send"):
        return False
    lines: list[str] = []
    try:
        async for msg in ch.history(limit=500, oldest_first=True):
            stamp = msg.created_at.strftime("%Y-%m-%d %H:%M")
            body = msg.content or ""
            if msg.attachments:
                body += " " + " ".join(a.url for a in msg.attachments)
            lines.append(f"[{stamp}] {msg.author}: {body}")
    except discord.HTTPException:
        return False
    header = f"Ticket #{tid} — {row.get('topic') or ''}\nOpened by {row.get('opener_name')}\n\n"
    data = (header + "\n".join(lines)).encode("utf-8")
    try:
        await log_ch.send(
            f"🗂️ transcript for ticket #{tid}",
            file=discord.File(io.BytesIO(data), filename=f"ticket-{tid}.txt"),
            allowed_mentions=discord.AllowedMentions.none(),
        )
    except discord.HTTPException:
        return False
    return True


async def list_staff_tickets(
    guild: discord.Guild,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    rows = await db.a_list_open_tickets(guild.id)
    out = []
    for r in rows:
        out.append(
            {
                "id": r.get("id"),
                "topic": (r.get("topic") or "")[:160],
                "channel_id": str(r.get("channel_id") or ""),
                "opener": r.get("opener_name"),
                "opener_id": str(r.get("opener_id") or ""),
            }
        )
    return result_json(
        True,
        action="list_staff_tickets",
        count=len(out),
        max_open=_MAX_OPEN,
        tickets=out,
    )
