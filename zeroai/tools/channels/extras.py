"""Extra ops: hide/unhide, NSFW, embeds, voice extras, emoji rename, webhook edit, stage, follow."""

from __future__ import annotations

from typing import Any

import discord

from zeroai.tools.common import (
    is_voice_channel,
    merge_overwrite,
    parse_bool,
    result_json,
)
from zeroai.tools.perms import (
    bot_member,
    can_manage_channel,
    can_manage_member,
    can_moderate,
    refuse,
)
from zeroai.utils.embeds import make_embed
from zeroai.utils.resolve import resolve_channel


async def hide_channel(
    guild: discord.Guild,
    channel: str | None = None,
    *,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    """Deny @everyone View Channel."""
    ch = resolve_channel(guild, channel, fallback=current_channel)
    if ch is None:
        return refuse("channel not found")
    if isinstance(ch, discord.Thread):
        parent = ch.parent
        if not isinstance(parent, discord.abc.GuildChannel):
            return refuse("thread has no parent to hide")
        ch = parent
    ok, why = can_manage_channel(guild, ch)
    if not ok:
        return refuse(why)
    try:
        existing = ch.overwrites_for(guild.default_role)
        prev = {"view_channel": existing.view_channel}
        new_ow = merge_overwrite(existing, deny=["view_channel"])
        await ch.set_permissions(guild.default_role, overwrite=new_ow, reason="ZeroX hide_channel")
    except discord.Forbidden:
        return refuse("bot forbidden from hiding that channel")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")
    return result_json(
        True, action="hide_channel", channel=ch.name, channel_id=str(ch.id), denied=["view_channel"], prev=prev
    )


async def unhide_channel(
    guild: discord.Guild,
    channel: str | None = None,
    *,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    ch = resolve_channel(guild, channel, fallback=current_channel)
    if ch is None:
        return refuse("channel not found")
    if isinstance(ch, discord.Thread):
        parent = ch.parent
        if not isinstance(parent, discord.abc.GuildChannel):
            return refuse("thread has no parent")
        ch = parent
    ok, why = can_manage_channel(guild, ch)
    if not ok:
        return refuse(why)
    try:
        existing = ch.overwrites_for(guild.default_role)
        prev = {"view_channel": existing.view_channel}
        new_ow = merge_overwrite(existing, reset=["view_channel"])
        await ch.set_permissions(guild.default_role, overwrite=new_ow, reason="ZeroX unhide_channel")
    except discord.Forbidden:
        return refuse("bot forbidden from unhiding that channel")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")
    return result_json(
        True, action="unhide_channel", channel=ch.name, channel_id=str(ch.id), reset=["view_channel"], prev=prev
    )


async def set_nsfw(
    guild: discord.Guild,
    nsfw: bool | str | None = None,
    channel: str | None = None,
    *,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    flag = parse_bool(nsfw, None)
    if flag is None:
        return refuse("nsfw must be true or false")
    ch = resolve_channel(guild, channel, fallback=current_channel)
    if ch is None:
        return refuse("channel not found")
    if not hasattr(ch, "nsfw"):
        return refuse("that channel type has no NSFW flag")
    ok, why = can_manage_channel(guild, ch)
    if not ok:
        return refuse(why)
    try:
        await ch.edit(nsfw=bool(flag), reason="ZeroX set_nsfw")  # type: ignore[union-attr]
    except discord.Forbidden:
        return refuse("bot forbidden from editing NSFW")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")
    return result_json(True, action="set_nsfw", channel=getattr(ch, "name", str(ch.id)), nsfw=bool(flag))


async def send_embed(
    guild: discord.Guild,
    title: str | None = None,
    description: str | None = None,
    color: str | int | None = None,
    channel: str | None = None,
    footer: str | None = None,
    image: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    if requester is None:
        return refuse("internal: missing requester")
    if not (title or description):
        return refuse("need a title and/or description")
    ch = resolve_channel(guild, channel, fallback=current_channel)
    if ch is None:
        return refuse("channel not found")
    target = ch if isinstance(ch, (discord.TextChannel, discord.Thread, discord.VoiceChannel, discord.StageChannel)) else None
    if target is None:
        return refuse("can only send embeds to text-like channels")
    me = bot_member(guild)
    if me is None:
        return refuse("bot member not available")
    perms = ch.permissions_for(me)  # type: ignore[union-attr]
    if not (perms.send_messages or perms.administrator):
        return refuse("bot lacks Send Messages")
    if not (perms.embed_links or perms.administrator):
        return refuse("bot lacks Embed Links")
    try:
        emb = make_embed(title=title, description=description, color=color, footer=footer, image=image)
        sent = await target.send(  # type: ignore[union-attr]
            embed=emb,
            allowed_mentions=discord.AllowedMentions(everyone=False, users=True, roles=True),
        )
    except discord.Forbidden:
        return refuse("bot forbidden from sending there")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")
    return result_json(
        True,
        action="send_embed",
        channel=getattr(ch, "name", str(ch.id)),
        message_id=str(sent.id),
        title=(title or "")[:80] or None,
    )


async def set_voice_status(
    guild: discord.Guild,
    status: str | None = None,
    channel: str | None = None,
    *,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    ch = resolve_channel(guild, channel, fallback=current_channel)
    if not isinstance(ch, discord.VoiceChannel):
        return refuse("voice channel required")
    ok, why = can_manage_channel(guild, ch)
    if not ok:
        return refuse(why)
    text = (status or "").strip()[:500] or None
    if not hasattr(ch, "set_status"):
        return refuse("this py-cord build can't set voice status")
    try:
        await ch.set_status(text, reason="ZeroX set_voice_status")
    except discord.Forbidden:
        return refuse("bot lacks Set Voice Channel Status")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")
    return result_json(True, action="set_voice_status", channel=ch.name, status=text)


async def move_all_voice(
    guild: discord.Guild,
    from_channel: str | None = None,
    to_channel: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **kwargs: Any,
) -> str:
    if requester is None:
        return refuse("internal: missing requester")
    src_q = from_channel or kwargs.get("source") or kwargs.get("from")
    dest_q = to_channel or kwargs.get("destination") or kwargs.get("to")
    src = resolve_channel(guild, src_q, fallback=current_channel)
    dest = resolve_channel(guild, dest_q)
    if src is None or not is_voice_channel(src):
        return refuse("from_channel must be a voice/stage channel")
    if dest is None or not is_voice_channel(dest):
        return refuse("to_channel must be a voice/stage channel")
    me = bot_member(guild)
    if me is None or not (me.guild_permissions.move_members or me.guild_permissions.administrator):
        return refuse("bot lacks Move Members")
    moved: list[str] = []
    skipped: list[str] = []
    for m in list(getattr(src, "members", []) or []):
        ok, why = can_manage_member(guild, requester, m, action="move")
        if not ok:
            skipped.append(f"{m}: {why}")
            continue
        try:
            await m.move_to(dest, reason=f"ZeroX move_all_voice by {requester}")
            moved.append(str(m))
        except (discord.Forbidden, discord.HTTPException) as exc:
            skipped.append(f"{m}: {exc}")
    if not moved:
        return refuse("moved nobody: " + "; ".join(skipped[:5]) if skipped else "source VC is empty")
    return result_json(
        True,
        action="move_all_voice",
        from_channel=src.name,
        to_channel=dest.name,
        moved=moved,
        count=len(moved),
        skipped=skipped or None,
    )


async def disconnect_all_voice(
    guild: discord.Guild,
    channel: str | None = None,
    confirm: bool | str | None = False,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    if requester is None:
        return refuse("internal: missing requester")
    if not parse_bool(confirm, False):
        return refuse("disconnect_all_voice needs confirm=true — this DCs everyone in that VC")
    ch = resolve_channel(guild, channel, fallback=current_channel)
    if ch is None or not is_voice_channel(ch):
        return refuse("voice/stage channel required")
    me = bot_member(guild)
    if me is None or not (me.guild_permissions.move_members or me.guild_permissions.administrator):
        return refuse("bot lacks Move Members")
    done: list[str] = []
    skipped: list[str] = []
    for m in list(getattr(ch, "members", []) or []):
        ok, why = can_moderate(guild, requester, m)
        if not ok:
            skipped.append(f"{m}: {why}")
            continue
        try:
            await m.move_to(None, reason=f"ZeroX disconnect_all_voice by {requester}")
            done.append(str(m))
        except (discord.Forbidden, discord.HTTPException) as exc:
            skipped.append(f"{m}: {exc}")
    if not done:
        return refuse("disconnected nobody: " + "; ".join(skipped[:5]) if skipped else "channel empty")
    return result_json(
        True,
        action="disconnect_all_voice",
        channel=ch.name,
        disconnected=done,
        count=len(done),
        skipped=skipped or None,
    )


async def start_stage(
    guild: discord.Guild,
    topic: str | None = None,
    channel: str | None = None,
    *,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    ch = resolve_channel(guild, channel, fallback=current_channel)
    if not isinstance(ch, discord.StageChannel):
        return refuse("need a stage channel")
    text = (topic or "").strip()[:120]
    if not text:
        return refuse("topic is required")
    ok, why = can_manage_channel(guild, ch)
    if not ok:
        return refuse(why)
    try:
        inst = await ch.create_instance(topic=text, reason="ZeroX start_stage")
    except discord.Forbidden:
        return refuse("bot forbidden from starting a stage")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")
    return result_json(True, action="start_stage", channel=ch.name, topic=inst.topic, id=str(inst.id))


async def end_stage(
    guild: discord.Guild,
    channel: str | None = None,
    *,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    ch = resolve_channel(guild, channel, fallback=current_channel)
    if not isinstance(ch, discord.StageChannel):
        return refuse("need a stage channel")
    inst = getattr(ch, "instance", None)
    if inst is None:
        return refuse("no live stage instance on that channel")
    try:
        await inst.delete()
    except discord.Forbidden:
        return refuse("bot forbidden from ending that stage")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")
    return result_json(True, action="end_stage", channel=ch.name)


async def follow_announcement(
    guild: discord.Guild,
    source: str | None = None,
    destination: str | None = None,
    *,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    src = resolve_channel(guild, source)
    dest = resolve_channel(guild, destination, fallback=current_channel)
    if src is None or dest is None:
        return refuse("need source (announcement) and destination (text) channels")
    if not isinstance(src, discord.TextChannel) or not src.is_news():
        return refuse("source must be an announcement/news channel")
    if not isinstance(dest, discord.TextChannel):
        return refuse("destination must be a text channel")
    me = bot_member(guild)
    if me is None:
        return refuse("bot member not available")
    if not (dest.permissions_for(me).manage_webhooks or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Webhooks in the destination")
    try:
        wh = await src.follow(destination=dest, reason="ZeroX follow_announcement")
    except discord.Forbidden:
        return refuse("bot forbidden from following that channel")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")
    return result_json(
        True,
        action="follow_announcement",
        source=src.name,
        destination=dest.name,
        webhook_id=str(wh.id) if wh else None,
    )


async def rename_emoji(
    guild: discord.Guild,
    emoji: str | None = None,
    name: str | None = None,
    **_: Any,
) -> str:
    from zeroai.tools.guild.expressions import _resolve_emoji

    e = _resolve_emoji(guild, emoji)
    if e is None:
        return refuse("emoji not found")
    new = (name or "").strip().replace(" ", "_")[:32]
    if not new:
        return refuse("new name is required")
    me = bot_member(guild)
    if me is None or not (
        getattr(me.guild_permissions, "manage_emojis_and_stickers", False)
        or getattr(me.guild_permissions, "manage_expressions", False)
        or me.guild_permissions.administrator
    ):
        return refuse("bot lacks Manage Expressions")
    old = e.name
    try:
        await e.edit(name=new, reason="ZeroX rename_emoji")
    except discord.Forbidden:
        return refuse("bot forbidden from renaming that emoji")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")
    return result_json(True, action="rename_emoji", id=str(e.id), old=old, name=new)


async def rename_sticker(
    guild: discord.Guild,
    sticker: str | None = None,
    name: str | None = None,
    **_: Any,
) -> str:
    if not sticker or not str(sticker).strip():
        return refuse("sticker name or id required")
    new = (name or "").strip()[:30]
    if not new:
        return refuse("new name is required")
    raw = str(sticker).strip()
    stickers = list(getattr(guild, "stickers", []) or [])
    target = discord.utils.get(stickers, id=int(raw)) if raw.isdigit() else None
    if target is None:
        needle = raw.lower()
        matches = [s for s in stickers if (s.name or "").lower() == needle]
        target = matches[0] if matches else None
    if target is None:
        return refuse("sticker not found")
    me = bot_member(guild)
    if me is None or not (
        getattr(me.guild_permissions, "manage_emojis_and_stickers", False)
        or getattr(me.guild_permissions, "manage_expressions", False)
        or me.guild_permissions.administrator
    ):
        return refuse("bot lacks Manage Expressions")
    old = target.name
    try:
        await target.edit(name=new, reason="ZeroX rename_sticker")
    except discord.Forbidden:
        return refuse("bot forbidden from renaming that sticker")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")
    return result_json(True, action="rename_sticker", id=str(target.id), old=old, name=new)


async def edit_webhook(
    guild: discord.Guild,
    webhook: str | None = None,
    name: str | None = None,
    **_: Any,
) -> str:
    if not webhook or not str(webhook).strip():
        return refuse("webhook id or name required")
    new = (name or "").strip()[:80]
    if not new:
        return refuse("new name is required")
    me = bot_member(guild)
    if me is None or not (me.guild_permissions.manage_webhooks or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Webhooks")
    try:
        hooks = await guild.webhooks()
    except discord.Forbidden:
        return refuse("bot forbidden from listing webhooks")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")
    raw = str(webhook).strip()
    target = discord.utils.get(hooks, id=int(raw)) if raw.isdigit() else None
    if target is None:
        needle = raw.lower()
        matches = [w for w in hooks if (w.name or "").lower() == needle]
        target = matches[0] if len(matches) == 1 else None
    if target is None:
        return refuse("webhook not found")
    try:
        await target.edit(name=new, reason="ZeroX edit_webhook")
    except discord.Forbidden:
        return refuse("bot forbidden from editing that webhook")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")
    return result_json(True, action="edit_webhook", id=str(target.id), name=new)
