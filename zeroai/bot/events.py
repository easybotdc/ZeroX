"""Gateway event handlers that need no AI: joins/leaves, reaction roles, starboard, watchlist."""

from __future__ import annotations

import asyncio
import logging

import discord

from zeroai.bot import antiraid, features, server_logs
from zeroai.storage.db import db
from zeroai.tools.perms import bot_member, unsafe_auto_role
from zeroai.utils.text import emoji_equiv_keys, emoji_matches

log = logging.getLogger("zeroai.events")

# One starboard update per source message at a time (two quick stars used to double-post)
_star_locks: dict[int, asyncio.Lock] = {}


def _fmt_template(text: str, member: discord.Member, guild: discord.Guild) -> str:
    return (
        (text or "")
        .replace("{mention}", member.mention)
        .replace("{user}", getattr(member, "display_name", None) or member.name)
        .replace("{server}", guild.name)
        .replace("{count}", str(guild.member_count or ""))
    )[:2000]


async def modlog_send(guild: discord.Guild, text: str) -> None:
    raw = await db.a_get_setting(guild.id, "modlog_channel_id")
    if not raw or not str(raw).isdigit():
        return
    ch = guild.get_channel(int(raw))
    if ch is None or not hasattr(ch, "send"):
        return
    try:
        await ch.send(text[:2000], allowed_mentions=discord.AllowedMentions.none())  # type: ignore[union-attr]
    except discord.HTTPException:
        pass


async def _give_role(member: discord.Member, role_id: str | None, reason: str) -> None:
    if not role_id or not str(role_id).isdigit():
        return
    role = member.guild.get_role(int(role_id))
    me = bot_member(member.guild)
    # Runtime re-check: the role may have gained staff perms since it was configured
    if role is None or me is None or unsafe_auto_role(role) or role >= me.top_role:
        if role is not None:
            log.warning("skipping %s in guild %s: role is unsafe or above the bot", reason, member.guild.id)
        return
    try:
        await member.add_roles(role, reason=f"ZeroX {reason}")
    except discord.HTTPException:
        log.warning("%s failed in guild %s", reason, member.guild.id)


async def on_member_join(member: discord.Member) -> None:
    guild = member.guild
    await antiraid.on_member_join(member)
    await server_logs.member_join(member)
    try:
        from zeroai.tools.guild import invite_tracking

        await invite_tracking.on_member_join(member)
    except Exception:
        log.exception("invite tracking failed")
    if member.bot or guild.get_member(member.id) is None:
        return  # bots, or anti-raid already removed them

    await _give_role(member, await db.a_get_setting(guild.id, "autorole_id"), "autorole")
    verification = (await features.get(guild.id)).verification
    if verification.get("unverified_role_id"):
        await _give_role(member, verification["unverified_role_id"], "verification gate")

    # Welcome messages are NOT sent here: they're a non-AI feature that Bot Admins set up with
    # `!welcome` (main.py on_member_join). One sender only, so nobody gets welcomed twice.

    try:
        watched = await db.a_list_watch(guild.id)
        if any(int(w.get("member_id") or 0) == member.id for w in watched):
            await modlog_send(guild, f"👀 Watchlist: {member} ({member.id}) just joined.")
    except Exception:
        log.exception("watchlist join check failed")


async def on_member_remove(member: discord.Member) -> None:
    guild = member.guild
    await server_logs.member_remove(member)
    from zeroai.tools.guild import invite_tracking

    await invite_tracking.on_member_remove(member)
    ch_id = await db.a_get_setting(guild.id, "goodbye_channel_id")
    text = await db.a_get_setting(guild.id, "goodbye_text")
    if not ch_id or not str(ch_id).isdigit() or not text:
        return
    ch = guild.get_channel(int(ch_id))
    if ch is None or not hasattr(ch, "send"):
        return
    try:
        await ch.send(  # type: ignore[union-attr]
            _fmt_template(text, member, guild),
            allowed_mentions=discord.AllowedMentions(everyone=False, users=False, roles=False),
        )
    except discord.HTTPException:
        pass


async def on_raw_reaction_add(payload: discord.RawReactionActionEvent, bot: discord.Client) -> None:
    if payload.guild_id is None or payload.user_id == (bot.user.id if bot.user else 0):
        return
    guild = bot.get_guild(payload.guild_id)
    if guild is None:
        return
    member = payload.member or guild.get_member(payload.user_id)
    if member is None or member.bot:
        return

    rows = await db.a_get_reaction_roles_for_message(guild.id, payload.message_id)
    for row in rows:
        if not emoji_matches(str(row.get("emoji") or ""), payload.emoji):
            continue
        role = guild.get_role(int(row["role_id"]))
        me = bot_member(guild)
        if role is None or me is None or unsafe_auto_role(role) or role >= me.top_role:
            continue
        try:
            await member.add_roles(role, reason="ZeroX reaction role")
        except discord.HTTPException:
            pass

    await _maybe_starboard(guild, payload, bot)


async def on_raw_reaction_remove(payload: discord.RawReactionActionEvent, bot: discord.Client) -> None:
    if payload.guild_id is None or payload.user_id == (bot.user.id if bot.user else 0):
        return
    guild = bot.get_guild(payload.guild_id)
    if guild is None:
        return
    member = guild.get_member(payload.user_id)
    if member is None or member.bot:
        return
    rows = await db.a_get_reaction_roles_for_message(guild.id, payload.message_id)
    for row in rows:
        if not emoji_matches(str(row.get("emoji") or ""), payload.emoji):
            continue
        role = guild.get_role(int(row["role_id"]))
        me = bot_member(guild)
        if role is None or me is None or role >= me.top_role:
            continue
        try:
            await member.remove_roles(role, reason="ZeroX reaction role")
        except discord.HTTPException:
            pass

    await _maybe_starboard(guild, payload, bot)


async def _maybe_starboard(guild: discord.Guild, payload: discord.RawReactionActionEvent, bot: discord.Client) -> None:
    ch_raw = await db.a_get_setting(guild.id, "starboard_channel_id")
    if not ch_raw or not str(ch_raw).isdigit():
        return
    want = (await db.a_get_setting(guild.id, "starboard_emoji")) or "⭐"
    # Cheap check first: most reactions aren't the star emoji, so skip the API fetch for them
    if not emoji_matches(want, payload.emoji):
        return
    dest = guild.get_channel(int(ch_raw))
    if dest is None or not hasattr(dest, "send") or payload.channel_id == dest.id:
        return
    min_raw = await db.a_get_setting(guild.id, "starboard_min")
    try:
        need = max(1, min(int(min_raw or 3), 50))
    except (TypeError, ValueError):
        need = 3

    src = guild.get_channel(payload.channel_id) or guild.get_thread(payload.channel_id)
    if src is None or not hasattr(src, "fetch_message"):
        return
    try:
        msg = await src.fetch_message(payload.message_id)  # type: ignore[union-attr]
    except discord.HTTPException:
        return
    # Don't star posts from hidden/NSFW channels into a (possibly public) starboard
    if getattr(src, "nsfw", False) and not getattr(dest, "nsfw", False):
        return

    count = 0
    for reaction in msg.reactions:
        if emoji_matches(want, reaction.emoji) or emoji_equiv_keys(payload.emoji) & emoji_equiv_keys(reaction.emoji):
            count = reaction.count
            break

    if len(_star_locks) > 2000:
        _star_locks.clear()
    async with _star_locks.setdefault(msg.id, asyncio.Lock()):
        await _update_star_post(guild, dest, msg, payload, want, count, need)


async def _update_star_post(guild, dest, msg, payload, want, count, need) -> None:  # type: ignore[no-untyped-def]
    existing = await db.a_get_starboard_post(guild.id, msg.id)
    if count < need:
        if existing:
            try:
                posted = await dest.fetch_message(int(existing["starboard_message_id"]))  # type: ignore[union-attr]
                await posted.delete()
            except (discord.HTTPException, KeyError, TypeError, ValueError):
                pass
            await db.a_delete_starboard_post(guild.id, msg.id)
        return

    embed = discord.Embed(description=(msg.content or "")[:4000] or None, colour=0xF1C40F, timestamp=msg.created_at)
    embed.set_author(name=str(msg.author.display_name), icon_url=msg.author.display_avatar.url)
    image = next((a.url for a in msg.attachments if (a.content_type or "").startswith("image/")), None)
    if image:
        embed.set_image(url=image)
    embed.add_field(name="Source", value=f"[jump]({msg.jump_url}) in <#{payload.channel_id}>")
    header = f"{want} **{count}**"

    if existing:
        try:
            posted = await dest.fetch_message(int(existing["starboard_message_id"]))  # type: ignore[union-attr]
            await posted.edit(content=header, embed=embed)
            return
        except (discord.HTTPException, KeyError, TypeError, ValueError):
            pass
    try:
        sent = await dest.send(header, embed=embed, allowed_mentions=discord.AllowedMentions.none())  # type: ignore[union-attr]
        await db.a_upsert_starboard_post(guild.id, msg.id, sent.id, dest.id)
    except discord.HTTPException:
        pass
