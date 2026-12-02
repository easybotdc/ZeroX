"""Modmail: members DM the bot → a private staff thread; staff replies in the thread go back by DM.

In a modmail thread: messages starting with "//" are internal notes (not sent), and "!close"
closes the conversation. Runtime hooks: handle_dm (DMs to the bot) and handle_thread_message.
"""

from __future__ import annotations

import logging
import time
from typing import Any

import discord

from zeroai.bot import features
from zeroai.storage.db import db
from zeroai.tools.common import result_json
from zeroai.tools.perms import bot_member, refuse
from zeroai.utils.resolve import resolve_channel, resolve_role

log = logging.getLogger("zeroai.modmail")
_last_dm: dict[int, float] = {}


async def setup_modmail(
    guild: discord.Guild,
    channel: str | None = None,
    staff_role: str | None = None,
    greeting: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: Any = None,
    **_: Any,
) -> str:
    """Members can DM the bot to reach staff. Each conversation becomes a thread in `channel` (staff-only)."""
    if requester is None:
        return refuse("internal: missing requester")
    ch = resolve_channel(guild, channel, fallback=current_channel)
    if not isinstance(ch, (discord.TextChannel, discord.ForumChannel)):
        return refuse("modmail needs a staff-only text or forum channel")
    me = bot_member(guild)
    perms = ch.permissions_for(me) if me else None
    if perms is None or not (perms.administrator or (perms.create_public_threads and perms.send_messages_in_threads)):
        return refuse("bot needs Create Public Threads + Send Messages in Threads there")
    if ch.permissions_for(guild.default_role).view_channel:
        warn = "⚠️ that channel is visible to @everyone — make it staff-only so DMs stay private"
    else:
        warn = None
    staff = resolve_role(guild, staff_role) if staff_role else None
    cfg = {
        "channel_id": str(ch.id),
        "staff_role_id": str(staff.id) if staff else None,
        "greeting": (greeting or "Thanks for your message! The staff team will reply here soon.")[:500],
    }
    await db.a_set_json_setting(guild.id, features.MODMAIL_KEY, cfg, updated_by=requester.id)
    features.invalidate(guild.id)
    return result_json(True, action="setup_modmail", channel=ch.name, staff_role=staff.name if staff else None, warning=warn)


async def disable_modmail(guild: discord.Guild, **_: Any) -> str:
    await db.a_set_json_setting(guild.id, features.MODMAIL_KEY, None)
    features.invalidate(guild.id)
    return result_json(True, action="disable_modmail")


async def list_modmail(guild: discord.Guild, **_: Any) -> str:
    rows = await db.a_list_open_modmail(guild.id)
    out = []
    for r in rows:
        m = guild.get_member(int(r["user_id"]))
        out.append({"user": str(m) if m else str(r["user_id"]), "thread_id": str(r["thread_id"]), "opened": r["created_at"]})
    return result_json(True, action="list_modmail", open=len(out), conversations=out)


async def close_modmail(
    guild: discord.Guild,
    thread: str | None = None,
    *,
    current_channel: Any = None,
    **_: Any,
) -> str:
    th = resolve_channel(guild, thread, fallback=current_channel) if thread else current_channel
    row = await db.a_modmail_by_thread(getattr(th, "id", 0))
    if row is None:
        return refuse("that isn't an open modmail thread")
    await _close(guild, th, row, by="staff")
    return result_json(True, action="close_modmail", thread_id=str(th.id))


async def _close(guild: discord.Guild, thread: Any, row: dict[str, Any], *, by: str) -> None:
    await db.a_close_modmail_thread(int(row["thread_id"]))
    user = guild.get_member(int(row["user_id"]))
    if user is not None:
        try:
            await user.send(f"📭 Your conversation with **{guild.name}** staff was closed. DM me again any time.")
        except discord.HTTPException:
            pass
    if isinstance(thread, discord.Thread):
        try:
            await thread.send(f"🔒 closed by {by}")
            await thread.edit(archived=True, locked=True)
        except discord.HTTPException:
            pass


async def handle_dm(bot: discord.Client, message: discord.Message) -> None:
    """A user DMed the bot: route it to the modmail thread of a server they share with it."""
    user = message.author
    now = time.monotonic()
    if now - _last_dm.get(user.id, 0.0) < 1.0:
        return  # simple flood guard
    _last_dm[user.id] = now

    candidates: list[tuple[discord.Guild, dict[str, Any]]] = []
    for guild in bot.guilds:
        if guild.get_member(user.id) is None:
            continue
        cfg = (await features.get(guild.id)).modmail
        if cfg:
            candidates.append((guild, cfg))
    if not candidates:
        return
    # Prefer a server where this user already has an open conversation
    chosen = None
    for guild, cfg in candidates:
        if await db.a_get_modmail_thread(guild.id, user.id):
            chosen = (guild, cfg)
            break
    guild, cfg = chosen or candidates[0]

    parent = guild.get_channel(int(cfg["channel_id"]))
    if parent is None:
        return
    row = await db.a_get_modmail_thread(guild.id, user.id)
    thread = guild.get_thread(int(row["thread_id"])) if row else None
    body = (message.content or "")[:1900]
    files = "\n".join(a.url for a in message.attachments)
    text = f"**{user}** ({user.id}):\n{body}" + (f"\n{files}" if files else "")
    try:
        if thread is None:
            staff = guild.get_role(int(cfg["staff_role_id"])) if cfg.get("staff_role_id") else None
            header = (f"{staff.mention} " if staff else "") + f"📬 new modmail from {user.mention} — reply here; `//` = internal note, `!close` to end."
            if isinstance(parent, discord.ForumChannel):
                created = await parent.create_thread(name=f"modmail-{user.name}"[:100], content=header[:2000])
                thread = created.thread if hasattr(created, "thread") else created
            else:
                thread = await parent.create_thread(name=f"modmail-{user.name}"[:100], type=discord.ChannelType.public_thread)
                await thread.send(header[:2000], allowed_mentions=discord.AllowedMentions(roles=True, users=False))
            await db.a_open_modmail_thread(guild.id, user.id, thread.id)
            await user.send(f"📨 Connected to **{guild.name}** staff. {cfg.get('greeting', '')}"[:2000])
        await thread.send(text[:2000], allowed_mentions=discord.AllowedMentions.none())
        await message.add_reaction("✅")
    except discord.HTTPException as exc:
        log.warning("modmail relay failed for %s: %s", user.id, exc)


async def handle_thread_message(message: discord.Message) -> bool:
    """Staff wrote in a modmail thread → relay to the user. Returns True if it was a modmail thread."""
    if not isinstance(message.channel, discord.Thread) or message.author.bot or message.guild is None:
        return False
    if not (await features.get(message.guild.id)).modmail:
        return False  # cheap path for every other thread
    row = await db.a_modmail_by_thread(message.channel.id)
    if row is None:
        return False
    text = (message.content or "").strip()
    if text.startswith("//"):
        return True  # internal note
    guild = message.guild
    assert guild is not None
    if text.lower() == "!close":
        await _close(guild, message.channel, row, by=str(message.author))
        return True
    user = guild.get_member(int(row["user_id"]))
    if user is None:
        await message.channel.send("⚠️ that member is no longer in the server — can't deliver")
        return True
    files = "\n".join(a.url for a in message.attachments)
    try:
        await user.send(f"**{guild.name} staff:** {text}"[:1900] + (f"\n{files}" if files else ""))
        await message.add_reaction("📨")
    except discord.HTTPException:
        await message.channel.send("⚠️ couldn't DM them (their DMs are closed)")
    return True
