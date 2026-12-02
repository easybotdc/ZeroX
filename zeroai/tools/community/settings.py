"""Community / safety surfaces that are not lock_channel, create_invite, or edit_server."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

import discord

log = logging.getLogger("zeroai.tools.community.settings")

from zeroai.tools.common import (
    gather_limited,
    merge_overwrite,
    parse_bool,
    resolve_category,
    result_json,
)
from zeroai.tools.perms import (
    bot_member,
    can_manage_channel,
    can_manage_role,
    refuse,
    unsafe_auto_role,
)
from zeroai.utils.resolve import parse_duration_seconds, resolve_channel

_MAX_CATEGORY_CHILDREN = 30
_INCIDENT_MAX = 24 * 3600
_OFF = frozenset({"off", "none", "false", "0", "disable", "disabled", "clear"})
_CHILD_DENY = ("send_messages", "connect", "create_public_threads", "create_private_threads", "send_messages_in_threads")


def _manage_guild(guild: discord.Guild) -> str | None:
    me = bot_member(guild)
    if me is None:
        return refuse("bot member not available")
    if not (me.guild_permissions.manage_guild or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Server")
    return None


def _parse_incident_until(duration: Any) -> tuple[datetime | None, str | None]:
    """Return (until, error). until is None when turning the restriction off."""
    if duration is None or str(duration).strip() == "":
        return None, "need duration like 2h or 'off'"
    raw = str(duration).strip().lower()
    if raw in _OFF or parse_bool(duration, None) is False:
        return None, None
    seconds = parse_duration_seconds(duration)
    if seconds is None or seconds <= 0:
        return None, "need duration like 2h, 30m, or 'off'"
    if seconds > _INCIDENT_MAX:
        return None, "Discord caps invite/DM pause at 24 hours"
    return datetime.now(timezone.utc) + timedelta(seconds=seconds), None


async def _set_incident(
    guild: discord.Guild,
    *,
    action: str,
    field: str,
    duration: Any,
) -> str:
    err = _manage_guild(guild)
    if err:
        return err
    mod = getattr(guild, "modify_incident_actions", None)
    if mod is None:
        return refuse("this py-cord build can't modify incident actions")
    until, parse_err = _parse_incident_until(duration)
    if parse_err:
        return refuse(parse_err)
    try:
        data = await mod(**{field: until, "reason": f"ZeroX {action}"})
    except discord.Forbidden:
        return refuse("bot forbidden from changing incident actions")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")
    stamp = getattr(data, field, until) if data is not None else until
    if isinstance(stamp, datetime):
        stamp = stamp.isoformat()
    return result_json(True, action=action, **{field: stamp}, paused=until is not None)


async def pause_invites(
    guild: discord.Guild,
    duration: str | int | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **_: Any,
) -> str:
    """Pause new invites via incident actions (does not create or delete invite links)."""
    return await _set_incident(
        guild, action="pause_invites", field="invites_disabled_until", duration=duration
    )


async def freeze_dms(
    guild: discord.Guild,
    duration: str | int | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **_: Any,
) -> str:
    """Pause DMs from unused-server members via incident actions."""
    return await _set_incident(
        guild, action="freeze_dms", field="dms_disabled_until", duration=duration
    )


async def get_server_widget(
    guild: discord.Guild,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **_: Any,
) -> str:
    fetch = getattr(guild, "widget", None)
    if fetch is None:
        return refuse("this py-cord build has no server widget")
    try:
        widget = await fetch()
    except discord.Forbidden:
        return result_json(True, action="get_server_widget", enabled=False)
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    channels = []
    for c in list(getattr(widget, "channels", None) or [])[:20]:
        channels.append({"id": str(getattr(c, "id", "")), "name": getattr(c, "name", "")})
    invite = (
        getattr(widget, "invite_url", None)
        or getattr(widget, "invite", None)
        or getattr(widget, "instant_invite", None)
    )
    return result_json(
        True,
        action="get_server_widget",
        enabled=True,
        id=str(getattr(widget, "id", guild.id)),
        name=getattr(widget, "name", guild.name),
        invite=str(invite) if invite else None,
        online=len(list(getattr(widget, "members", None) or [])),
        channels=channels,
    )


async def set_server_widget(
    guild: discord.Guild,
    enabled: bool | str | None = None,
    channel: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **_: Any,
) -> str:
    """edit_widget only — edit_server does not touch the public widget."""
    err = _manage_guild(guild)
    if err:
        return err
    edit = getattr(guild, "edit_widget", None)
    if edit is None:
        return refuse("this py-cord build can't edit the server widget")

    flag = parse_bool(enabled, None)
    options: dict[str, Any] = {}
    if flag is not None:
        options["enabled"] = flag
    if channel is not None and str(channel).strip():
        raw = str(channel).strip().lower()
        if raw in {"none", "null", "clear", "0", "off"}:
            options["channel"] = None
        else:
            ch = resolve_channel(guild, channel, fallback=current_channel)
            if ch is None:
                return refuse("widget channel not found")
            options["channel"] = ch
    if not options:
        return refuse("need enabled and/or channel")

    try:
        await edit(**options)
    except discord.Forbidden:
        return refuse("bot forbidden from editing the server widget")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    ch_out = options.get("channel")
    return result_json(
        True,
        action="set_server_widget",
        enabled=options.get("enabled"),
        channel=getattr(ch_out, "name", None) if ch_out is not None else (None if "channel" in options else None),
        cleared_channel="channel" in options and ch_out is None,
    )


def _sound_row(s: Any) -> dict[str, Any]:
    emoji = getattr(s, "emoji", None)
    return {
        "id": str(getattr(s, "id", "")),
        "name": getattr(s, "name", ""),
        "volume": getattr(s, "volume", None),
        "emoji": str(emoji) if emoji else None,
        "default": bool(getattr(s, "is_default_sound", False)),
    }


async def _guild_sounds(guild: discord.Guild) -> list[Any]:
    fetch = getattr(guild, "fetch_sounds", None)
    if fetch is not None:
        try:
            return list(await fetch())
        except (discord.Forbidden, discord.HTTPException):
            pass
    return list(getattr(guild, "sounds", None) or [])


async def list_soundboard_sounds(
    guild: discord.Guild,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **_: Any,
) -> str:
    """Names/ids only — never creates or downloads sound audio."""
    try:
        sounds = await _guild_sounds(guild)
    except discord.Forbidden:
        return refuse("bot forbidden from listing soundboard sounds")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")
    rows = [_sound_row(s) for s in sounds[:50]]
    return result_json(True, action="list_soundboard_sounds", count=len(rows), sounds=rows)


def _resolve_sound(sounds: list[Any], query: str | None) -> Any | None:
    if not query or not str(query).strip():
        return None
    raw = str(query).strip()
    if raw.isdigit():
        sid = int(raw)
        match = next((s for s in sounds if int(getattr(s, "id", 0)) == sid), None)
        if match is not None:
            return match
    needle = raw.lower()
    exact = [s for s in sounds if str(getattr(s, "name", "")).lower() == needle]
    if len(exact) == 1:
        return exact[0]
    partial = [s for s in sounds if needle in str(getattr(s, "name", "")).lower()]
    if len(partial) == 1:
        return partial[0]
    return exact[0] if exact else None


async def delete_soundboard_sound(
    guild: discord.Guild,
    sound: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **_: Any,
) -> str:
    """Delete an existing guild sound. Never create or download sounds."""
    if not sound or not str(sound).strip():
        return refuse("sound name or id required")
    me = bot_member(guild)
    if me is None or not (
        getattr(me.guild_permissions, "manage_expressions", False)
        or getattr(me.guild_permissions, "manage_emojis_and_stickers", False)
        or me.guild_permissions.administrator
    ):
        return refuse("bot lacks Manage Expressions")
    try:
        sounds = await _guild_sounds(guild)
    except discord.Forbidden:
        return refuse("bot forbidden from listing soundboard sounds")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")
    target = _resolve_sound(sounds, sound)
    if target is None:
        return refuse("soundboard sound not found")
    if getattr(target, "is_default_sound", False):
        return refuse("cannot delete Discord default sounds")
    payload = _sound_row(target)
    try:
        await target.delete(reason="ZeroX delete_soundboard_sound")
    except ValueError:
        return refuse("cannot delete Discord default sounds")
    except discord.Forbidden:
        return refuse("bot forbidden from deleting that sound")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")
    return result_json(True, action="delete_soundboard_sound", **payload)


def _category_children(cat: discord.CategoryChannel) -> list[discord.abc.GuildChannel]:
    kids = [c for c in (getattr(cat, "channels", None) or []) if isinstance(c, discord.abc.GuildChannel)]
    kids.sort(key=lambda c: (getattr(c, "position", 0), c.id))
    return kids


async def _apply_category_overwrites(
    guild: discord.Guild,
    category: str | None,
    *,
    deny: bool,
    action: str,
) -> str:
    cat, cerr = resolve_category(guild, category)
    if cerr:
        return refuse(cerr)
    if cat is None:
        return refuse("category is required")
    ok, why = can_manage_channel(guild, cat)
    if not ok:
        return refuse(why)

    children = _category_children(cat)
    if not children:
        return refuse("category has no children")
    truncated = len(children) > _MAX_CATEGORY_CHILDREN
    children = children[:_MAX_CATEGORY_CHILDREN]

    updated: list[str] = []
    errors: list[str] = []
    jobs = []
    targets = []
    for ch in children:
        ok_ch, why_ch = can_manage_channel(guild, ch)
        if not ok_ch:
            errors.append(f"#{getattr(ch, 'name', ch.id)}: {why_ch}")
            continue
        existing = ch.overwrites_for(guild.default_role)
        if deny:
            new_ow = merge_overwrite(existing, deny=list(_CHILD_DENY))
        else:
            new_ow = merge_overwrite(existing, reset=list(_CHILD_DENY))
        jobs.append(
            ch.set_permissions(
                guild.default_role, overwrite=None if new_ow.is_empty() else new_ow, reason=f"ZeroX {action}"
            )
        )
        targets.append(ch)
    for ch, res in zip(targets, await gather_limited(jobs)):
        if isinstance(res, Exception):
            errors.append(f"#{ch.name}: {res}")
        else:
            updated.append(ch.name)

    if not updated:
        return refuse("could not update any children: " + "; ".join(errors[:5]))
    return result_json(
        True,
        action=action,
        category=cat.name,
        updated=updated,
        denied=list(_CHILD_DENY) if deny else None,
        reset=list(_CHILD_DENY) if not deny else None,
        truncated=truncated,
        errors=errors[:8] or None,
    )


async def lock_category(
    guild: discord.Guild,
    category: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **_: Any,
) -> str:
    """Deny @everyone send+connect on every child (cap 30). Not lock_channel."""
    return await _apply_category_overwrites(guild, category, deny=True, action="lock_category")


async def unlock_category(
    guild: discord.Guild,
    category: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **_: Any,
) -> str:
    """Reset @everyone send+connect on every child (cap 30). Not unlock_channel."""
    return await _apply_category_overwrites(guild, category, deny=False, action="unlock_category")


def _none_channel(raw: str | None) -> bool:
    return bool(raw) and str(raw).strip().lower() in {"none", "null", "clear", "0", "off"}


async def _set_community_channel(
    guild: discord.Guild,
    channel: str | None,
    *,
    field: str,
    action: str,
    current_channel: discord.abc.GuildChannel | discord.Thread | None,
) -> str:
    err = _manage_guild(guild)
    if err:
        return err
    if "COMMUNITY" not in {str(f).upper() for f in guild.features}:
        return refuse(f"{action} is only for Community servers")
    if channel is None or not str(channel).strip():
        return refuse("channel is required (or 'none')")

    target: discord.TextChannel | None
    if _none_channel(channel):
        target = None
    else:
        ch = resolve_channel(guild, channel, fallback=current_channel)
        if ch is None or not isinstance(ch, discord.TextChannel):
            return refuse("need a text channel or 'none'")
        target = ch

    edit_kwargs: dict[str, Any] = {field: target, "reason": f"ZeroX {action}"}
    try:
        await guild.edit(**edit_kwargs)
    except discord.Forbidden:
        return refuse("bot forbidden from editing that community channel")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")
    return result_json(
        True,
        action=action,
        channel=target.name if target is not None else None,
        cleared=target is None,
    )


async def set_rules_channel(
    guild: discord.Guild,
    channel: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **_: Any,
) -> str:
    """Community rules_channel — not covered by edit_server."""
    return await _set_community_channel(
        guild, channel, field="rules_channel", action="set_rules_channel", current_channel=current_channel
    )


async def set_updates_channel(
    guild: discord.Guild,
    channel: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **_: Any,
) -> str:
    """Community public_updates_channel — not covered by edit_server."""
    return await _set_community_channel(
        guild,
        channel,
        field="public_updates_channel",
        action="set_updates_channel",
        current_channel=current_channel,
    )


async def list_integrations(
    guild: discord.Guild,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **_: Any,
) -> str:
    """name / type / id only — no tokens, secrets, or webhook URLs."""
    err = _manage_guild(guild)
    if err:
        return err
    try:
        items = await guild.integrations()
    except discord.Forbidden:
        return refuse("bot forbidden from listing integrations")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")
    rows = [
        {
            "name": getattr(it, "name", ""),
            "type": str(getattr(it, "type", "")),
            "id": str(getattr(it, "id", "")),
        }
        for it in items
    ]
    return result_json(True, action="list_integrations", count=len(rows), integrations=rows[:50])


_DEFAULT_NUMBER_EMOJIS = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]


async def create_role_menu(
    guild: discord.Guild,
    roles: str | list[str] | None = None,
    title: str | None = "Role Menu",
    description: str | None = None,
    channel: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | discord.Thread | None = None,
    **_: Any,
) -> str:
    """Create an interactive reaction role menu for self-assignable roles."""
    if requester is None:
        return refuse("internal: missing requester")

    if isinstance(roles, str):
        role_names = [p.strip() for p in roles.replace(";", ",").split(",") if p.strip()]
    elif isinstance(roles, list):
        role_names = [str(p).strip() for p in roles if str(p).strip()]
    else:
        role_names = []

    if not role_names:
        return refuse("roles required (comma-separated role names, e.g. 'Gamer, Artist, Musician')")
    if len(role_names) > 10:
        return refuse("maximum 10 roles per role menu")

    ch = resolve_channel(guild, channel, fallback=current_channel)
    if not isinstance(ch, (discord.TextChannel, discord.Thread)):
        return refuse("target channel must be a text channel or thread")

    from zeroai.utils.resolve import resolve_role
    resolved_pairs: list[tuple[str, discord.Role]] = []
    for i, rname in enumerate(role_names):
        r = resolve_role(guild, rname)
        if r is None:
            return refuse(f"role not found: {rname}")
        unsafe = unsafe_auto_role(r)
        if unsafe:
            return refuse(unsafe)
        rok, rwhy = can_manage_role(guild, r, requester)
        if not rok:
            return refuse(rwhy)
        emoji = _DEFAULT_NUMBER_EMOJIS[i]
        resolved_pairs.append((emoji, r))

    lines = [f"{emoji} — **{r.name}**" for emoji, r in resolved_pairs]
    embed = discord.Embed(
        title=f"📋 {title or 'Role Selection'}",
        description=(description or "React below to pick up or remove your roles:\n\n") + "\n".join(lines),
        color=discord.Colour.blurple(),
    )
    embed.set_footer(text="Click a reaction to toggle the role!")

    try:
        msg = await ch.send(embed=embed)
    except discord.HTTPException as exc:
        return refuse(f"could not send role menu message: {exc}")

    from zeroai.storage.db import db
    for emoji, r in resolved_pairs:
        try:
            await msg.add_reaction(emoji)
            await db.a_add_reaction_role(
                guild_id=guild.id,
                channel_id=ch.id,
                message_id=msg.id,
                emoji=emoji,
                role_id=r.id,
                created_by=requester.id,
            )
        except Exception as exc:
            log.warning("failed adding reaction %s: %s", emoji, exc)

    return result_json(
        True,
        action="create_role_menu",
        channel=ch.name,
        message_id=str(msg.id),
        roles_count=len(resolved_pairs),
        roles=[r.name for _, r in resolved_pairs],
    )

