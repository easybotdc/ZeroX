"""Power tools: colour-role palettes, bulk channel renames, role stats, stats cards,
empty-category cleanup and moving a conversation between channels.

Every mutating tool here that touches many objects defaults to dry_run so the admin sees
the plan first, and paces Discord edits with soft_rate_pause.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

import discord

from zeroai.tools.common import result_json, soft_rate_pause
from zeroai.utils.resolve import resolve_channel

# Named palettes for create_color_roles (name -> hex)
_PALETTES: dict[str, list[tuple[str, int]]] = {
    "rainbow": [
        ("Red", 0xE74C3C), ("Orange", 0xE67E22), ("Yellow", 0xF1C40F), ("Green", 0x2ECC71),
        ("Teal", 0x1ABC9C), ("Blue", 0x3498DB), ("Purple", 0x9B59B6), ("Pink", 0xFF6FB5),
    ],
    "pastel": [
        ("Pastel Pink", 0xFFB3C6), ("Peach", 0xFFCBA4), ("Butter", 0xFFF1A8), ("Mint", 0xB5EAD7),
        ("Sky", 0xA0D8F1), ("Lavender", 0xC9B6F2), ("Lilac", 0xE0BBE4), ("Cream", 0xFDF6E3),
    ],
    "neon": [
        ("Neon Pink", 0xFF2BD6), ("Neon Red", 0xFF3131), ("Neon Orange", 0xFF8C00), ("Neon Yellow", 0xEAFF00),
        ("Neon Green", 0x39FF14), ("Neon Cyan", 0x00F0FF), ("Neon Blue", 0x1F51FF), ("Neon Purple", 0xBC13FE),
    ],
    "dark": [
        ("Crimson", 0x8B0000), ("Rust", 0xA0522D), ("Olive", 0x556B2F), ("Forest", 0x1E5631),
        ("Navy", 0x1B2A4A), ("Plum", 0x5B2A5E), ("Slate", 0x4A5568), ("Charcoal", 0x2D2D2D),
    ],
}


def _parse_hex(value: str) -> int | None:
    v = str(value or "").strip().lstrip("#")
    if re.fullmatch(r"[0-9a-fA-F]{6}", v):
        return int(v, 16)
    return None


async def create_color_roles(
    guild: discord.Guild,
    palette: str = "rainbow",
    colors: str | None = None,
    prefix: str = "",
    dry_run: bool = True,
    **_: Any,
) -> str:
    """Create cosmetic colour roles (no permissions) from a named palette or custom 'Name=#hex, …' list."""
    plan: list[tuple[str, int]] = []
    if colors:
        for part in re.split(r"[,\n;]+", colors):
            if "=" not in part:
                continue
            name, hx = part.split("=", 1)
            val = _parse_hex(hx)
            if name.strip() and val is not None:
                plan.append((name.strip()[:90], val))
    else:
        key = (palette or "rainbow").strip().lower()
        if key not in _PALETTES:
            return result_json(False, error=f"unknown palette {palette!r}; pick one of {', '.join(_PALETTES)} or pass colors")
        plan = list(_PALETTES[key])
    if not plan:
        return result_json(False, error="no colours given — use colors='Name=#hex, Name2=#hex'")
    plan = plan[:25]
    prefix = (prefix or "").strip()
    existing = {r.name.lower() for r in guild.roles}
    todo = [(f"{prefix} {n}".strip(), c) for n, c in plan]
    skip = [n for n, _ in todo if n.lower() in existing]
    todo = [(n, c) for n, c in todo if n.lower() not in existing]
    preview = [{"name": n, "color": f"#{c:06X}"} for n, c in todo]
    if dry_run:
        return result_json(True, action="create_color_roles", dry_run=True, would_create=preview, already_exist=skip)

    me = guild.me
    if me is None or not (me.guild_permissions.manage_roles or me.guild_permissions.administrator):
        return result_json(False, error="I need Manage Roles")
    made: list[str] = []
    for name, color in todo:
        await guild.create_role(
            name=name,
            colour=discord.Colour(color),
            permissions=discord.Permissions.none(),
            mentionable=False,
            reason="ZeroX colour roles",
        )
        made.append(name)
        await soft_rate_pause()
    return result_json(
        True,
        action="create_color_roles",
        created=made,
        already_exist=skip,
        note="Colour roles only show if they sit above members' other coloured roles. A role menu makes them self-serve.",
    )


async def bulk_rename_channels(
    guild: discord.Guild,
    find: str = "",
    replace: str = "",
    add_prefix: str = "",
    remove_prefix: str = "",
    category: str | None = None,
    dry_run: bool = True,
    **_: Any,
) -> str:
    """Find/replace text in channel names, or add/remove a prefix (e.g. an emoji), optionally in one category."""
    if not (find or add_prefix or remove_prefix):
        return result_json(False, error="give find (+replace), add_prefix or remove_prefix")
    channels: list[Any] = list(guild.channels)
    if category:
        cat = resolve_channel(guild, category)
        if not isinstance(cat, discord.CategoryChannel):
            return result_json(False, error=f"category {category!r} not found")
        channels = list(cat.channels)
    changes: list[tuple[Any, str]] = []
    for ch in channels:
        name = ch.name
        new = name
        if find:
            new = new.replace(find, replace or "")
        if remove_prefix and new.startswith(remove_prefix):
            new = new[len(remove_prefix):]
        if add_prefix and not new.startswith(add_prefix):
            new = add_prefix + new
        new = new.strip()[:100]
        if new and new != name:
            changes.append((ch, new))
    preview = [{"channel": c.name, "new_name": n} for c, n in changes[:60]]
    if dry_run or not changes:
        return result_json(True, action="bulk_rename_channels", dry_run=dry_run, count=len(changes), changes=preview)
    done, failed = 0, []
    for ch, new in changes[:60]:
        try:
            await ch.edit(name=new, reason="ZeroX bulk rename")
            done += 1
        except discord.HTTPException as exc:
            failed.append(f"{ch.name}: {exc}")
        await soft_rate_pause()
    return result_json(
        done > 0 or not failed,
        action="bulk_rename_channels",
        renamed=done,
        failed=failed[:10],
        not_done_over_limit=max(0, len(changes) - 60),
        note="Discord rate-limits renames (2 per channel per 10 min); retry failures later." if failed else None,
    )


async def role_stats(guild: discord.Guild, limit: int = 25, **_: Any) -> str:
    """Member counts per role (largest first), plus empty, bot-managed and admin roles."""
    roles = [r for r in guild.roles if not r.is_default()]
    rows = sorted(roles, key=lambda r: len(r.members), reverse=True)
    lim = max(1, min(int(limit or 25), 100))
    return result_json(
        True,
        action="role_stats",
        total_roles=len(roles),
        top=[{"role": r.name, "members": len(r.members), "color": f"#{r.colour.value:06X}"} for r in rows[:lim]],
        empty=[r.name for r in roles if not r.members and not r.managed][:40],
        managed=[r.name for r in roles if r.managed][:20],
        admin_roles=[r.name for r in roles if r.permissions.administrator],
        note=None if guild.chunked else "member list still loading — counts may be low",
    )


async def post_server_stats_card(
    guild: discord.Guild,
    current_channel: Any = None,
    channel: str | None = None,
    title: str = "",
    **_: Any,
) -> str:
    """Post a good-looking server stats embed (members, online-ish activity, channels, boosts, top roles)."""
    dest = resolve_channel(guild, channel, fallback=current_channel) if channel else current_channel
    if dest is None or not hasattr(dest, "send"):
        return result_json(False, error="no channel to post in")
    members = guild.member_count or len(guild.members)
    bots = sum(1 for m in guild.members if m.bot)
    week = datetime.now(timezone.utc) - timedelta(days=7)
    new_week = sum(1 for m in guild.members if m.joined_at and m.joined_at > week)
    top_roles = sorted(
        (r for r in guild.roles if not r.is_default() and not r.managed), key=lambda r: len(r.members), reverse=True
    )[:5]
    embed = discord.Embed(
        title=title or f"📊 {guild.name}",
        colour=discord.Colour(0x8A5CFF),
        timestamp=datetime.now(timezone.utc),
    )
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.add_field(name="👥 Members", value=f"**{members:,}**\n{members - bots:,} humans · {bots} bots", inline=True)
    embed.add_field(name="🆕 Joined this week", value=f"**{new_week:,}**", inline=True)
    embed.add_field(
        name="💎 Boosts", value=f"**{guild.premium_subscription_count or 0}** (level {guild.premium_tier})", inline=True
    )
    embed.add_field(
        name="💬 Channels",
        value=f"{len(guild.text_channels)} text · {len(guild.voice_channels)} voice · {len(guild.categories)} categories",
        inline=False,
    )
    if top_roles:
        embed.add_field(
            name="🏷️ Biggest roles",
            value="\n".join(f"{r.mention} — {len(r.members):,}" for r in top_roles),
            inline=False,
        )
    if guild.created_at:
        embed.set_footer(text=f"Server created {guild.created_at:%d %b %Y}")
    msg = await dest.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
    return result_json(True, action="post_server_stats_card", channel_id=str(dest.id), jump_url=msg.jump_url)


async def delete_empty_categories(guild: discord.Guild, dry_run: bool = True, **_: Any) -> str:
    """Delete categories that contain no channels."""
    empty = [c for c in guild.categories if not c.channels]
    if dry_run or not empty:
        return result_json(True, action="delete_empty_categories", dry_run=dry_run, empty=[c.name for c in empty])
    deleted = []
    for c in empty:
        await c.delete(reason="ZeroX: empty category cleanup")
        deleted.append(c.name)
        await soft_rate_pause()
    return result_json(True, action="delete_empty_categories", deleted=deleted)


async def move_messages(
    guild: discord.Guild,
    current_channel: Any = None,
    source_message: Any = None,
    destination: str = "",
    source: str | None = None,
    count: int = 10,
    delete_originals: bool = True,
    **_: Any,
) -> str:
    """Move the last N messages from one channel to another, keeping names and avatars (via a webhook)."""
    src = resolve_channel(guild, source, fallback=current_channel) if source else current_channel
    dest = resolve_channel(guild, destination)
    if not isinstance(src, (discord.TextChannel, discord.Thread)):
        return result_json(False, error="source must be a text channel or thread")
    if not isinstance(dest, discord.TextChannel):
        return result_json(False, error=f"destination {destination!r} must be a text channel")
    if src.id == dest.id:
        return result_json(False, error="source and destination are the same channel")
    n = max(1, min(int(count or 10), 50))
    skip_id = getattr(source_message, "id", None)
    # never move the admin's own "!ai move …" request
    history = [m async for m in src.history(limit=n + 1) if m.id != skip_id][:n]
    history.reverse()
    if not history:
        return result_json(False, error="nothing to move")

    hook = await dest.create_webhook(name="ZeroX mover", reason="ZeroX move_messages")
    moved = 0
    try:
        await dest.send(f"📦 Moved {len(history)} message(s) from {src.mention}", allowed_mentions=discord.AllowedMentions.none())
        for m in history:
            text = m.content or ""
            if m.attachments:
                text += ("\n" if text else "") + "\n".join(a.url for a in m.attachments)
            embeds = [e for e in m.embeds if e.type == "rich"][:10]
            if not text and not embeds:
                continue  # system messages (joins, pins) have nothing to move
            await hook.send(
                content=text[:2000] or None,
                embeds=embeds,
                username=(getattr(m.author, "display_name", None) or m.author.name)[:80],
                avatar_url=m.author.display_avatar.url,
                allowed_mentions=discord.AllowedMentions.none(),
                wait=True,
            )
            moved += 1
            await soft_rate_pause()
    finally:
        try:
            await hook.delete(reason="ZeroX move_messages done")
        except discord.HTTPException:
            pass

    removed = 0
    if delete_originals:
        cutoff = datetime.now(timezone.utc) - timedelta(days=13, hours=23)
        recent = [m for m in history if m.created_at > cutoff]
        old = [m for m in history if m.created_at <= cutoff]
        if len(recent) > 1:
            await src.delete_messages(recent)
            removed += len(recent)
        elif recent:
            await recent[0].delete()
            removed += 1
        for m in old:
            try:
                await m.delete()
                removed += 1
            except discord.HTTPException:
                pass
            await soft_rate_pause()
        await src.send(f"📦 Moved {moved} message(s) to {dest.mention}", allowed_mentions=discord.AllowedMentions.none())
    return result_json(True, action="move_messages", moved=moved, deleted_originals=removed, destination=dest.name)
