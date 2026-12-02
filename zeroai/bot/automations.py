"""Per-message automations that run WITHOUT the AI: auto-responses, channel rules, stickies.

Called for every guild message from a human. Each guild's config is cached
(zeroai.bot.features), so the common case — nothing configured — is a dict lookup.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time

import discord

from zeroai.bot import features
from zeroai.storage.db import db

log = logging.getLogger("zeroai.automations")

_LINK_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_cooldowns: dict[tuple[int, int], float] = {}  # (response_id, channel_id) -> last fire
_sticky_tasks: dict[int, asyncio.Task[None]] = {}
_bg: set[asyncio.Task[None]] = set()
_STICKY_DELAY = 4.0  # wait for the chat to settle before re-posting


def _is_staff(member: discord.Member, channel: discord.abc.GuildChannel | discord.Thread) -> bool:
    perms = channel.permissions_for(member)
    return bool(perms.administrator or perms.manage_messages)


def _matches(rule: features.AutoResponse, text: str) -> bool:
    if rule.match_type in {"regex", "word"}:
        return bool(rule.pattern and rule.pattern.search(text))
    lowered, trig = text.lower(), rule.trigger.lower()
    if rule.match_type == "exact":
        return lowered.strip() == trig
    if rule.match_type == "starts":
        return lowered.startswith(trig)
    return trig in lowered


def _fill(template: str, message: discord.Message) -> str:
    guild = message.guild
    return (
        template.replace("{user}", getattr(message.author, "display_name", message.author.name))
        .replace("{mention}", message.author.mention)
        .replace("{server}", guild.name if guild else "")
        .replace("{channel}", getattr(message.channel, "mention", ""))
    )[:2000]


async def handle_message(bot: discord.Client, message: discord.Message) -> None:
    """Entry point from ZeroX.on_message for non-bot guild messages."""
    if message.guild is None or not isinstance(message.author, discord.Member):
        return
    feats = await features.get(message.guild.id)
    if not (feats.auto_responses or feats.channel_automation or feats.sticky_channels or feats.leveling.get("enabled")):
        return
    try:
        deleted = await _channel_rules(message, feats)
        if deleted:
            return
        await _auto_respond(bot, message, feats)
        if feats.leveling.get("enabled"):
            from zeroai.tools.community.leveling import on_message_xp

            await on_message_xp(message, feats.leveling)
    except discord.HTTPException as exc:
        log.debug("automation skipped in %s: %s", message.guild.id, exc)
    if message.channel.id in feats.sticky_channels:
        _schedule_sticky(bot, message.guild.id, message.channel.id)


async def _channel_rules(message: discord.Message, feats: features.GuildFeatures) -> bool:
    cfg = feats.channel_automation.get(message.channel.id)
    if not cfg:
        return False
    channel = message.channel
    staff = _is_staff(message.author, channel)  # type: ignore[arg-type]
    has_link = bool(_LINK_RE.search(message.content or ""))

    if not staff and cfg.get("media_only") and not message.attachments and not has_link:
        await message.delete(reason="ZeroX: media-only channel")
        await _notice(channel, f"{message.author.mention} this channel is for images/links only")
        return True
    if not staff and cfg.get("links_blocked") and has_link:
        await message.delete(reason="ZeroX: links blocked in this channel")
        await _notice(channel, f"{message.author.mention} links aren't allowed here")
        return True
    if cfg.get("counting"):
        return await _counting(message, cfg, feats)
    for emoji in cfg.get("auto_react") or []:
        try:
            await message.add_reaction(emoji)
        except discord.HTTPException:
            break

    if cfg.get("auto_publish") and isinstance(channel, discord.TextChannel) and channel.is_news():
        try:
            await message.publish()
        except discord.HTTPException:
            pass
    if cfg.get("auto_thread") and isinstance(channel, discord.TextChannel):
        first_line = (message.content or "").strip().split("\n", 1)[0][:60] or "discussion"
        template = str(cfg.get("thread_name") or "{title}")
        name = (
            template.replace("{title}", first_line).replace("{author}", message.author.display_name)
        )[:100] or "discussion"
        try:
            await message.create_thread(name=name, auto_archive_duration=1440)
        except discord.HTTPException:
            pass
    return False


_count_locks: dict[int, asyncio.Lock] = {}


async def _counting(message: discord.Message, cfg: dict, feats: features.GuildFeatures) -> bool:
    """Counting channel: each message must be the next number, and nobody counts twice in a row."""
    lock = _count_locks.setdefault(message.channel.id, asyncio.Lock())
    async with lock:
        expected = int(cfg.get("count") or 0) + 1
        text = (message.content or "").strip().split()[0] if (message.content or "").strip() else ""
        ok = text.isdigit() and int(text) == expected and int(cfg.get("last_counter") or 0) != message.author.id
        if not ok:
            try:
                await message.delete(reason="ZeroX counting channel")
            except discord.HTTPException:
                pass
            hint = "you can't count twice in a row" if text.isdigit() and int(text) == expected else f"next number is **{expected}**"
            await _notice(message.channel, f"{message.author.mention} {hint}")
            return True
        cfg["count"] = expected
        cfg["last_counter"] = message.author.id
        try:
            await message.add_reaction("✅")
        except discord.HTTPException:
            pass
        assert message.guild is not None
        stored = {str(k): v for k, v in feats.channel_automation.items()}
        await db.a_set_json_setting(message.guild.id, features.CHANNEL_AUTO_KEY, stored)
    return False


async def _auto_respond(bot: discord.Client, message: discord.Message, feats: features.GuildFeatures) -> None:
    text = (message.content or "")[:2000]
    if not text or not feats.auto_responses:
        return
    # @mentions of the bot are for the AI, not keyword replies
    if bot.user is not None and bot.user in message.mentions:
        return
    now = time.monotonic()
    for rule in feats.auto_responses:
        if rule.channel_id and rule.channel_id != message.channel.id:
            continue
        if not _matches(rule, text):
            continue
        key = (rule.id, message.channel.id)
        if now - _cooldowns.get(key, 0.0) < rule.cooldown:
            return
        _cooldowns[key] = now
        body = _fill(rule.response, message)
        mentions = discord.AllowedMentions(everyone=False, roles=False, users=True, replied_user=True)
        if rule.reply and not rule.delete_trigger:
            await message.reply(body, mention_author=False, allowed_mentions=mentions)
        else:
            await message.channel.send(body, allowed_mentions=mentions)
        if rule.delete_trigger:
            try:
                await message.delete(reason="ZeroX auto-response")
            except discord.HTTPException:
                pass
        task = asyncio.create_task(db.a_bump_auto_response(rule.id))
        _bg.add(task)
        task.add_done_callback(_bg.discard)
        return  # first matching rule wins


async def _notice(channel: discord.abc.Messageable, text: str) -> None:
    try:
        await channel.send(text, delete_after=6, allowed_mentions=discord.AllowedMentions(users=True))
    except discord.HTTPException:
        pass


def _schedule_sticky(bot: discord.Client, guild_id: int, channel_id: int) -> None:
    """Debounced: re-post the sticky a few seconds after the last message in the channel."""
    pending = _sticky_tasks.get(channel_id)
    if pending is not None and not pending.done():
        pending.cancel()
    _sticky_tasks[channel_id] = asyncio.create_task(_repost_sticky(bot, guild_id, channel_id))


async def _repost_sticky(bot: discord.Client, guild_id: int, channel_id: int) -> None:
    try:
        await asyncio.sleep(_STICKY_DELAY)
    except asyncio.CancelledError:
        return
    guild = bot.get_guild(guild_id)
    channel = guild.get_channel(channel_id) if guild else None
    row = await db.a_get_sticky(guild_id, channel_id)
    if channel is None or row is None or not row.get("repost") or not hasattr(channel, "send"):
        return
    last_id = getattr(channel, "last_message_id", None)
    old_id = int(row.get("message_id") or 0)
    if last_id and old_id and int(last_id) == old_id:
        return  # sticky is already the newest message
    try:
        new = await channel.send(str(row["content"])[:2000], allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException:
        return
    await db.a_update_sticky_message(guild_id, channel_id, new.id)
    if old_id:
        try:
            await channel.get_partial_message(old_id).delete()
        except discord.HTTPException:
            pass
