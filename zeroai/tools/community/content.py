"""Community engagement, FAQ management, and advanced embeds."""

from __future__ import annotations

import json
import logging
import time
from typing import Any

import discord

from zeroai.storage.db import db
from zeroai.tools.common import parse_color, result_json
from zeroai.tools.perms import bot_member, refuse
from zeroai.utils.resolve import parse_duration_seconds, resolve_channel

log = logging.getLogger("zeroai.tools.community.content")


async def create_suggestion(
    guild: discord.Guild,
    channel: str | None = None,
    suggestion: str | None = None,
    title: str | None = "Server Suggestion",
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **_: Any,
) -> str:
    """Post an interactive suggestion with vote reactions (👍/👎/🤷) and an auto-created discussion thread."""
    if requester is None:
        return refuse("internal: missing requester")

    text = (suggestion or "").strip()
    if not text:
        return refuse("suggestion text is required")

    ch = resolve_channel(guild, channel, fallback=current_channel)
    if not isinstance(ch, (discord.TextChannel, discord.Thread)):
        return refuse("channel not found or not a text channel")

    me = bot_member(guild)
    if me is None or not ch.permissions_for(me).send_messages:
        return refuse("bot lacks Send Messages in that channel")

    embed = discord.Embed(
        title=f"💡 {(title or 'Server Suggestion').strip()[:200]}",
        description=text[:4000],
        color=discord.Color.gold(),
        timestamp=discord.utils.utcnow(),
    )
    embed.set_author(
        name=getattr(requester, "display_name", None) or requester.name,
        icon_url=requester.display_avatar.url if requester.display_avatar else None,
    )
    embed.set_footer(text="Vote with reactions below · Thread created for discussion")

    try:
        msg = await ch.send(embed=embed)
        # Add reactions
        for emoji in ("👍", "👎", "🤷"):
            try:
                await msg.add_reaction(emoji)
            except Exception:
                pass

        # Try creating discussion thread if in TextChannel
        thread_name = None
        if isinstance(ch, discord.TextChannel) and ch.permissions_for(me).create_public_threads:
            try:
                thread = await msg.create_thread(
                    name=f"Discussion: {(title or text)[:40]}",
                    auto_archive_duration=1440,
                )
                thread_name = thread.name
            except Exception:
                pass
    except (discord.Forbidden, discord.HTTPException) as exc:
        return refuse(f"failed to post suggestion: {exc}")

    return result_json(
        True,
        action="create_suggestion",
        channel=ch.name,
        message_id=str(msg.id),
        thread_created=thread_name,
    )


async def create_faq(
    guild: discord.Guild,
    topic: str | None = None,
    question: str | None = None,
    answer: str | None = None,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Save an official server FAQ entry with a unique topic keyword."""
    if requester is None:
        return refuse("internal: missing requester")

    if not topic or not str(topic).strip():
        return refuse("topic keyword is required (e.g. 'rules', 'apply', 'ranks')")
    if not question or not str(question).strip():
        return refuse("question text is required")
    if not answer or not str(answer).strip():
        return refuse("answer text is required")

    clean_topic = str(topic).strip().lower()[:64]
    fid = await db.a_create_faq(
        guild_id=guild.id,
        topic=clean_topic,
        question=str(question).strip()[:200],
        answer=str(answer).strip()[:2000],
        created_by=requester.id,
    )

    return result_json(
        True,
        action="create_faq",
        id=fid,
        topic=clean_topic,
        question=str(question).strip()[:200],
    )


async def get_faq(
    guild: discord.Guild,
    topic: str | None = None,
    **_: Any,
) -> str:
    """Retrieve a server FAQ entry by its topic keyword."""
    if not topic or not str(topic).strip():
        return refuse("topic keyword is required")

    clean_topic = str(topic).strip().lower()[:64]
    faq = await db.a_get_faq(guild.id, clean_topic)
    if not faq:
        return refuse(f"FAQ topic '{clean_topic}' not found")

    return result_json(
        True,
        action="get_faq",
        topic=faq["topic"],
        question=faq["question"],
        answer=faq["answer"],
    )


async def list_faqs(guild: discord.Guild, **_: Any) -> str:
    """List all official server FAQ topics."""
    faqs = await db.a_list_faqs(guild.id)
    out = [{"topic": f["topic"], "question": f["question"]} for f in faqs]
    return result_json(True, action="list_faqs", count=len(out), faqs=out)


async def delete_faq(
    guild: discord.Guild,
    topic: str | None = None,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Delete a server FAQ entry."""
    if requester is None:
        return refuse("internal: missing requester")

    if not topic or not str(topic).strip():
        return refuse("topic keyword is required")

    clean_topic = str(topic).strip().lower()[:64]
    ok = await db.a_delete_faq(guild.id, clean_topic)
    if not ok:
        return refuse(f"FAQ topic '{clean_topic}' not found")

    return result_json(True, action="delete_faq", topic=clean_topic)


async def send_advanced_embed(
    guild: discord.Guild,
    channel: str | None = None,
    title: str | None = None,
    description: str | None = None,
    color: str | int | None = None,
    fields: list[dict[str, Any]] | str | None = None,
    footer: str | None = None,
    thumbnail: str | None = None,
    image: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **_: Any,
) -> str:
    """Send a fully customized rich embed with title, fields, footer, thumbnail, and color."""
    if requester is None:
        return refuse("internal: missing requester")

    ch = resolve_channel(guild, channel, fallback=current_channel)
    if not isinstance(ch, (discord.TextChannel, discord.Thread, discord.VoiceChannel)):
        return refuse("channel not found or not messageable")

    me = bot_member(guild)
    if me is None or not ch.permissions_for(me).send_messages:
        return refuse("bot lacks Send Messages in that channel")

    c = parse_color(color) if color else discord.Color.blurple()
    embed = discord.Embed(
        title=(title or "")[:256] or None,
        description=(description or "")[:4000] or None,
        color=c,
    )

    if thumbnail and str(thumbnail).startswith("https://"):
        embed.set_thumbnail(url=str(thumbnail))
    if image and str(image).startswith("https://"):
        embed.set_image(url=str(image))
    if footer:
        embed.set_footer(text=str(footer)[:2048])

    # Parse and add fields
    field_list: list[dict[str, Any]] = []
    if isinstance(fields, str):
        try:
            parsed = json.loads(fields)
            if isinstance(parsed, list):
                field_list = parsed
        except Exception:
            pass
    elif isinstance(fields, list):
        field_list = fields

    for f in field_list[:25]:
        if isinstance(f, dict) and "name" in f and "value" in f:
            embed.add_field(
                name=str(f["name"])[:256],
                value=str(f["value"])[:1024],
                inline=bool(f.get("inline", False)),
            )

    try:
        msg = await ch.send(embed=embed)
    except discord.HTTPException as exc:
        return refuse(f"failed to send embed: {exc}")

    return result_json(
        True,
        action="send_advanced_embed",
        channel=ch.name,
        message_id=str(msg.id),
        fields_count=len(embed.fields),
    )


async def create_countdown(
    guild: discord.Guild,
    channel: str | None = None,
    duration: str | int | None = None,
    title: str | None = "Countdown",
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **_: Any,
) -> str:
    """Post an auto-updating Discord countdown timestamp tag (<t:timestamp:R>)."""
    if requester is None:
        return refuse("internal: missing requester")

    secs = parse_duration_seconds(duration)
    if secs is None or secs <= 0:
        return refuse("duration required (e.g. '10m', '2h', '1d')")

    ch = resolve_channel(guild, channel, fallback=current_channel)
    if not isinstance(ch, (discord.TextChannel, discord.Thread)):
        return refuse("channel not found or not a text channel")

    target_ts = int(time.time() + secs)
    # Discord timestamp tag :R renders as e.g. "in 2 hours", updating live on client!
    tag = f"<t:{target_ts}:R>"
    abs_tag = f"<t:{target_ts}:F>"

    embed = discord.Embed(
        title=f"⏳ {(title or 'Countdown').strip()[:200]}",
        description=f"Ends: **{tag}**\nExact Time: {abs_tag}",
        color=discord.Color.teal(),
    )

    try:
        msg = await ch.send(embed=embed)
    except discord.HTTPException as exc:
        return refuse(f"failed to send countdown: {exc}")

    return result_json(
        True,
        action="create_countdown",
        channel=ch.name,
        target_timestamp=target_ts,
        relative_tag=tag,
        message_id=str(msg.id),
    )


_POLL_EMOJIS = ("🇦", "🇧", "🇨", "🇩", "🇪", "🇫", "🇬", "🇭", "🇮", "🇯")


async def create_announcement_draft(
    guild: discord.Guild,
    title: str | None = None,
    message: str | None = None,
    channel: str | None = None,
    ping_role: str | None = None,
    color: str | int | None = None,
    *,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Draft and post an announcement embed with optional role ping."""
    if requester is None:
        return refuse("internal: missing requester")
    if not message:
        return refuse("message body is required")

    ch = resolve_channel(guild, channel, fallback=current_channel)
    if not isinstance(ch, (discord.TextChannel, discord.Thread)):
        return refuse("channel not found or not a text channel")

    me = bot_member(guild)
    if me is None or not ch.permissions_for(me).send_messages:
        return refuse("bot lacks Send Messages in that channel")

    from zeroai.utils.resolve import resolve_role

    role_obj = resolve_role(guild, ping_role) if ping_role else None
    role_mention = role_obj.mention if role_obj else ""

    parsed_color = parse_color(color) or discord.Color.blurple()

    embed = discord.Embed(
        title=f"📢 {(title or 'Server Announcement').strip()[:256]}",
        description=message[:4000],
        color=parsed_color,
        timestamp=discord.utils.utcnow(),
    )
    embed.set_author(
        name=getattr(requester, "display_name", None) or requester.name,
        icon_url=requester.display_avatar.url if requester.display_avatar else None,
    )
    embed.set_footer(text=guild.name, icon_url=guild.icon.url if guild.icon else None)

    try:
        sent_msg = await ch.send(
            content=role_mention or None,
            embed=embed,
            # Ping exactly the requested role (or @everyone if that was explicitly asked)
            allowed_mentions=discord.AllowedMentions(
                everyone=bool(role_obj and role_obj.is_default()),
                roles=[role_obj] if role_obj and not role_obj.is_default() else False,
                users=False,
            ),
        )
    except (discord.Forbidden, discord.HTTPException) as exc:
        return refuse(f"failed to post announcement: {exc}")

    return result_json(
        True,
        action="create_announcement_draft",
        channel=ch.name,
        message_id=str(sent_msg.id),
        pinged_role=role_obj.name if role_obj else None,
        jump_url=sent_msg.jump_url,
    )


async def quick_poll(
    guild: discord.Guild,
    question: str | None = None,
    options: list[str] | str | None = None,
    channel: str | None = None,
    *,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Create an instant reaction poll with voting letter emojis (🇦, 🇧, 🇨...)."""
    if requester is None:
        return refuse("internal: missing requester")
    if not question:
        return refuse("poll question is required")

    opts: list[str] = []
    if isinstance(options, list):
        opts = [str(o).strip() for o in options if str(o).strip()]
    elif isinstance(options, str):
        for part in options.split(","):
            part = part.strip()
            if part:
                opts.append(part)

    if len(opts) < 2:
        return refuse("at least 2 options required for a poll")
    if len(opts) > len(_POLL_EMOJIS):
        return refuse(f"maximum {len(_POLL_EMOJIS)} options allowed")

    ch = resolve_channel(guild, channel, fallback=current_channel)
    if not isinstance(ch, (discord.TextChannel, discord.Thread)):
        return refuse("channel not found or not a text channel")

    me = bot_member(guild)
    if me is None or not ch.permissions_for(me).send_messages:
        return refuse("bot lacks Send Messages in that channel")

    lines = [f"{_POLL_EMOJIS[i]} **{opt}**" for i, opt in enumerate(opts)]
    desc = f"{question.strip()}\n\n" + "\n".join(lines)

    embed = discord.Embed(
        title="📊 Community Poll",
        description=desc[:4000],
        color=discord.Color.blue(),
        timestamp=discord.utils.utcnow(),
    )
    embed.set_footer(text=f"Poll by {getattr(requester, 'display_name', requester.name)} · React below to vote")

    try:
        msg = await ch.send(embed=embed)
        for i in range(len(opts)):
            try:
                await msg.add_reaction(_POLL_EMOJIS[i])
            except Exception:
                pass
    except (discord.Forbidden, discord.HTTPException) as exc:
        return refuse(f"failed to create quick poll: {exc}")

    return result_json(
        True,
        action="quick_poll",
        channel=ch.name,
        message_id=str(msg.id),
        question=question,
        options_count=len(opts),
        jump_url=msg.jump_url,
    )

