"""Server event logging (configured with set_log_channel). Pure event handlers — no AI."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

import discord

from zeroai.bot import features

log = logging.getLogger("zeroai.server_logs")

_RED, _ORANGE, _GREEN, _BLUE, _GREY = 0xE74C3C, 0xE67E22, 0x2ECC71, 0x3498DB, 0x95A5A6


async def _target(guild: discord.Guild | None, event: str, channel_id: int | None = None) -> Any:
    if guild is None:
        return None
    cfg = (await features.get(guild.id)).log_config
    if not cfg or event not in (cfg.get("events") or []):
        return None
    if channel_id is not None and str(channel_id) in (cfg.get("ignore") or []):
        return None
    cid = str(cfg.get("channel_id") or "")
    if channel_id is not None and cid == str(channel_id):
        return None  # never log activity in the log channel itself
    ch = guild.get_channel(int(cid)) if cid.isdigit() else None
    return ch if ch is not None and hasattr(ch, "send") else None


async def _send(ch: Any, embed: discord.Embed) -> None:
    embed.timestamp = datetime.now(timezone.utc)
    try:
        await ch.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException as exc:
        log.debug("log send failed: %s", exc)


def _who(user: Any) -> str:
    return f"{getattr(user, 'mention', '')} `{user}` ({getattr(user, 'id', '?')})"


def _clip(text: str | None, n: int = 1000) -> str:
    text = (text or "").strip()
    return (text[: n - 1] + "…") if len(text) > n else (text or "*(no text)*")


# --- messages ---


async def message_delete(bot: discord.Client, payload: discord.RawMessageDeleteEvent) -> None:
    guild = bot.get_guild(payload.guild_id) if payload.guild_id else None
    ch = await _target(guild, "message_delete", payload.channel_id)
    if ch is None:
        return
    msg = payload.cached_message
    if msg is not None and (msg.author.bot or msg.webhook_id):
        return
    embed = discord.Embed(title="🗑️ Message deleted", colour=_RED)
    embed.add_field(name="Channel", value=f"<#{payload.channel_id}>")
    if msg is not None:
        embed.add_field(name="Author", value=_who(msg.author), inline=False)
        embed.add_field(name="Content", value=_clip(msg.content), inline=False)
        if msg.attachments:
            embed.add_field(name="Attachments", value="\n".join(a.filename for a in msg.attachments)[:1000], inline=False)
    else:
        embed.description = f"Message `{payload.message_id}` (not cached — content unknown)"
    await _send(ch, embed)


async def bulk_message_delete(bot: discord.Client, payload: discord.RawBulkMessageDeleteEvent) -> None:
    guild = bot.get_guild(payload.guild_id) if payload.guild_id else None
    ch = await _target(guild, "message_delete", payload.channel_id)
    if ch is None:
        return
    embed = discord.Embed(
        title="🧹 Bulk delete",
        description=f"{len(payload.message_ids)} messages removed in <#{payload.channel_id}>",
        colour=_RED,
    )
    await _send(ch, embed)


async def message_edit(bot: discord.Client, payload: discord.RawMessageUpdateEvent) -> None:
    guild = bot.get_guild(payload.guild_id) if payload.guild_id else None
    ch = await _target(guild, "message_edit", payload.channel_id)
    if ch is None:
        return
    before = payload.cached_message
    data = payload.data or {}
    after_text = data.get("content")
    author = (data.get("author") or {})
    if after_text is None or author.get("bot"):
        return  # embed-only update (link preview), or a bot
    if before is not None and before.content == after_text:
        return
    embed = discord.Embed(title="✏️ Message edited", colour=_ORANGE)
    embed.add_field(name="Channel", value=f"<#{payload.channel_id}>")
    embed.add_field(name="Author", value=f"<@{author.get('id')}> ({author.get('id')})", inline=False)
    embed.add_field(name="Before", value=_clip(before.content if before else "(not cached)"), inline=False)
    embed.add_field(name="After", value=_clip(after_text), inline=False)
    jump = f"https://discord.com/channels/{payload.guild_id}/{payload.channel_id}/{payload.message_id}"
    embed.add_field(name="Jump", value=f"[message]({jump})")
    await _send(ch, embed)


# --- members ---


async def member_join(member: discord.Member) -> None:
    ch = await _target(member.guild, "member_join")
    if ch is None:
        return
    age = datetime.now(timezone.utc) - member.created_at
    embed = discord.Embed(title="📥 Member joined", description=_who(member), colour=_GREEN)
    embed.add_field(name="Account age", value=f"{age.days}d" + (" ⚠️ new account" if age.days < 7 else ""))
    embed.add_field(name="Members", value=str(member.guild.member_count))
    embed.set_thumbnail(url=member.display_avatar.url)
    await _send(ch, embed)


async def member_remove(member: discord.Member) -> None:
    ch = await _target(member.guild, "member_leave")
    if ch is None:
        return
    roles = ", ".join(r.name for r in member.roles if not r.is_default())[:1000] or "none"
    embed = discord.Embed(title="📤 Member left", description=_who(member), colour=_GREY)
    embed.add_field(name="Roles", value=roles, inline=False)
    await _send(ch, embed)


async def member_ban(guild: discord.Guild, user: discord.User | discord.Member) -> None:
    ch = await _target(guild, "member_ban")
    if ch is not None:
        await _send(ch, discord.Embed(title="🔨 Banned", description=_who(user), colour=_RED))


async def member_unban(guild: discord.Guild, user: discord.User) -> None:
    ch = await _target(guild, "member_ban")
    if ch is not None:
        await _send(ch, discord.Embed(title="🕊️ Unbanned", description=_who(user), colour=_GREEN))


async def member_update(before: discord.Member, after: discord.Member) -> None:
    if before.roles != after.roles:
        ch = await _target(after.guild, "member_roles")
        if ch is not None:
            added = [r.mention for r in after.roles if r not in before.roles]
            removed = [r.mention for r in before.roles if r not in after.roles]
            embed = discord.Embed(title="🎭 Roles changed", description=_who(after), colour=_BLUE)
            if added:
                embed.add_field(name="Added", value=" ".join(added)[:1000])
            if removed:
                embed.add_field(name="Removed", value=" ".join(removed)[:1000])
            await _send(ch, embed)
    if before.nick != after.nick:
        ch = await _target(after.guild, "nickname")
        if ch is not None:
            embed = discord.Embed(title="🏷️ Nickname changed", description=_who(after), colour=_BLUE)
            embed.add_field(name="Before", value=before.nick or "*(none)*")
            embed.add_field(name="After", value=after.nick or "*(none)*")
            await _send(ch, embed)


# --- structure ---


async def channel_change(kind: str, channel: discord.abc.GuildChannel, before: Any = None) -> None:
    ch = await _target(channel.guild, "channel", channel.id)
    if ch is None:
        return
    if kind == "update":
        if before is None or before.name == channel.name:
            return
        embed = discord.Embed(title="📝 Channel renamed", description=f"#{before.name} → {channel.mention}", colour=_BLUE)
    else:
        title = "➕ Channel created" if kind == "create" else "➖ Channel deleted"
        embed = discord.Embed(title=title, description=f"#{channel.name} ({type(channel).__name__})", colour=_GREEN if kind == "create" else _RED)
    await _send(ch, embed)


async def role_change(kind: str, role: discord.Role, before: discord.Role | None = None) -> None:
    ch = await _target(role.guild, "role")
    if ch is None:
        return
    if kind == "update":
        if before is None:
            return
        changes = []
        if before.name != role.name:
            changes.append(f"name: {before.name} → {role.name}")
        if before.permissions != role.permissions:
            gained = [p for p, v in role.permissions if v and not getattr(before.permissions, p)]
            lost = [p for p, v in before.permissions if v and not getattr(role.permissions, p)]
            if gained:
                changes.append("+ " + ", ".join(gained))
            if lost:
                changes.append("− " + ", ".join(lost))
        if not changes:
            return
        embed = discord.Embed(title="🛠️ Role edited", description=f"{role.mention}\n" + "\n".join(changes)[:3500], colour=_BLUE)
    else:
        title = "➕ Role created" if kind == "create" else "➖ Role deleted"
        embed = discord.Embed(title=title, description=f"@{role.name}", colour=_GREEN if kind == "create" else _RED)
    await _send(ch, embed)


async def voice_state(member: discord.Member, before: discord.VoiceState, after: discord.VoiceState) -> None:
    if before.channel == after.channel:
        return
    ch = await _target(member.guild, "voice")
    if ch is None:
        return
    if before.channel is None:
        text = f"joined {after.channel.mention}"  # type: ignore[union-attr]
    elif after.channel is None:
        text = f"left {before.channel.mention}"
    else:
        text = f"moved {before.channel.mention} → {after.channel.mention}"
    await _send(ch, discord.Embed(title="🔊 Voice", description=f"{_who(member)} {text}", colour=_GREY))
