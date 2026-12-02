"""Channel permission and management tools (text, voice, forum, announcements).

ZeroX can create and manage voice channels, but never joins / speaks / streams in VC.
"""

from __future__ import annotations

import json
from typing import Any, cast

import discord

from zeroai.tools.common import (
    guild_is_community,
    is_voice_channel,
    lock_overwrite_bits,
    merge_overwrite,
    normalize_perm_list,
    overwrite_to_dict,
    parse_bool,
    resolve_category,
    result_json,
    roles_below,
)
from zeroai.tools.perms import bot_member, can_manage_channel, can_manage_role, refuse
from zeroai.utils.resolve import parse_duration_seconds, resolve_channel, resolve_role


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [p.strip() for p in value.replace(";", ",").split(",") if p.strip()]
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value]
    return [str(value)]


def _resolve_managed_channel(
    guild: discord.Guild,
    channel: str | None,
    current_channel: discord.abc.GuildChannel | discord.Thread | None,
) -> tuple[discord.abc.GuildChannel | discord.Thread | None, str | None]:
    ch = resolve_channel(guild, channel, fallback=current_channel)
    if ch is None:
        return None, refuse("channel not found")
    return ch, None


def _resolve_overwrite_channel(
    guild: discord.Guild,
    channel: str | None,
    current_channel: discord.abc.GuildChannel | discord.Thread | None,
) -> tuple[discord.abc.GuildChannel | None, str | None]:
    """Resolve a channel for permission overwrites. Threads → parent (threads have no overwrites)."""
    ch, err = _resolve_managed_channel(guild, channel, current_channel)
    if err:
        return None, err
    if isinstance(ch, discord.Thread):
        parent = ch.parent
        if not isinstance(parent, discord.abc.GuildChannel):
            return None, refuse("thread has no parent channel for permission overwrites")
        return parent, None
    if isinstance(ch, discord.abc.GuildChannel):
        return ch, None
    return None, refuse("channel not found")


def _slug(name: str) -> str:
    return str(name).strip().replace(" ", "-")[:100]


def _channel_payload(ch: discord.abc.GuildChannel | discord.Thread) -> dict[str, Any]:
    cat = getattr(ch, "category", None)
    return {
        "id": str(ch.id),
        "name": ch.name,
        "type": type(ch).__name__,
        "mention": getattr(ch, "mention", f"#{ch.name}"),
        "category": cat.name if cat else None,
    }


# --- permissions ---


async def restrict_perms_below_role(
    guild: discord.Guild,
    role: str | None = None,
    channel: str | None = None,
    permissions: str | list[str] | None = None,
    *,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    pivot = resolve_role(guild, role)
    if pivot is None:
        return refuse("role not found — pass a role name, mention, or id")

    ch, err = _resolve_overwrite_channel(guild, channel, current_channel)
    if err or ch is None:
        return err or refuse("channel not found")

    ok, reason = can_manage_channel(guild, ch)
    if not ok:
        return refuse(reason)

    default = "connect" if is_voice_channel(ch) else "send_messages"
    perms = normalize_perm_list(permissions, default=default)
    targets = roles_below(guild, pivot)
    if guild.default_role not in targets and guild.default_role < pivot:
        targets.append(guild.default_role)

    updated: list[dict[str, Any]] = []
    errors: list[str] = []

    # One channel edit with the full overwrite map instead of one API call per role
    overwrites = dict(ch.overwrites)
    for r in targets:
        rok, rreason = can_manage_role(guild, r)
        if not rok and not r.is_default():
            errors.append(f"@{r.name}: {rreason}")
            continue
        overwrites[r] = merge_overwrite(ch.overwrites_for(r), deny=perms)
        updated.append({"role": r.name, "id": str(r.id)})

    if updated:
        try:
            await ch.edit(overwrites=overwrites, reason="ZeroX restrict_perms_below_role")  # type: ignore[call-arg]
        except discord.Forbidden:
            return refuse("bot forbidden from editing overwrites on that channel")
        except discord.HTTPException as exc:
            return refuse(f"discord error: {exc}")

    if not updated:
        return refuse(
            "updated nothing — "
            + ("; ".join(errors[:5]) if errors else "no roles below that pivot / bot can't manage them")
        )

    return result_json(
        True,
        action="restrict_perms_below_role",
        channel=ch.name,
        below_role=pivot.name,
        permissions=perms,
        updated_count=len(updated),
        updated=updated[:40],
        errors=errors[:20] or None,
    )


async def set_channel_permissions(
    guild: discord.Guild,
    target: str | None = None,
    channel: str | None = None,
    allow: str | list[str] | None = None,
    deny: str | list[str] | None = None,
    reset: str | list[str] | None = None,
    *,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    from zeroai.utils.resolve import resolve_member

    role = resolve_role(guild, target)
    member = None if role is not None else await resolve_member(guild, target)
    subject = role or member
    if subject is None:
        return refuse("target not found (use a role, @everyone, or a member mention/name/id)")

    ch, err = _resolve_overwrite_channel(guild, channel, current_channel)
    if err or ch is None:
        return err or refuse("channel not found")

    ok, reason = can_manage_channel(guild, ch)
    if not ok:
        return refuse(reason)

    def _perms_or_empty(value: Any) -> list[str]:
        raw = _as_list(value)
        if not raw:
            return []
        return [p for p in normalize_perm_list(raw, default="__none__") if p != "__none__"]

    allow_list = _perms_or_empty(allow)
    deny_list = _perms_or_empty(deny)
    reset_list = _perms_or_empty(reset)

    if not allow_list and not deny_list and not reset_list:
        return refuse("provide at least one of allow, deny, or reset permission names")

    try:
        existing = ch.overwrites_for(cast(Any, subject))
        new_ow = merge_overwrite(existing, allow=allow_list, deny=deny_list, reset=reset_list)
        await ch.set_permissions(cast(Any, subject), overwrite=new_ow, reason="ZeroX set_channel_permissions")
    except discord.Forbidden:
        return refuse("bot forbidden from editing that overwrite")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    target_name = role.name if role is not None else str(member)
    return result_json(
        True,
        action="set_channel_permissions",
        channel=ch.name,
        target=target_name,
        target_type="role" if role is not None else "member",
        allow=allow_list,
        deny=deny_list,
        reset=reset_list,
        overwrite=overwrite_to_dict(new_ow),
    )


async def clear_channel_permission_overwrites(
    guild: discord.Guild,
    channel: str | None = None,
    target: str | None = None,
    *,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    ch, err = _resolve_overwrite_channel(guild, channel, current_channel)
    if err or ch is None:
        return err or refuse("channel not found")

    ok, reason = can_manage_channel(guild, ch)
    if not ok:
        return refuse(reason)

    try:
        if target:
            from zeroai.utils.resolve import resolve_member

            role = resolve_role(guild, target)
            member = None if role is not None else await resolve_member(guild, target)
            subject = role or member
            if subject is None:
                return refuse("target not found (role or member)")
            await ch.set_permissions(subject, overwrite=None, reason="ZeroX clear overwrite")
            name = role.name if role is not None else str(member)
            return result_json(True, action="clear_overwrite", channel=ch.name, target=name)

        cleared = len(ch.overwrites)
        # Keep the bot's own member overwrite so it can't lock itself out
        me = bot_member(guild)
        keep = {t: ow for t, ow in ch.overwrites.items() if me is not None and getattr(t, "id", None) == me.id}
        await ch.edit(overwrites=keep, reason="ZeroX clear all overwrites")  # type: ignore[call-arg]
        return result_json(True, action="clear_all_overwrites", channel=ch.name, cleared=cleared - len(keep))
    except discord.Forbidden:
        return refuse("bot forbidden from clearing overwrites")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")


async def sync_channel_permissions(
    guild: discord.Guild,
    channel: str | None = None,
    *,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    ch, err = _resolve_overwrite_channel(guild, channel, current_channel)
    if err or ch is None:
        return err or refuse("channel not found")

    cat = getattr(ch, "category", None)
    if cat is None:
        return refuse("channel has no category to sync with")

    ok, reason = can_manage_channel(guild, ch)
    if not ok:
        return refuse(reason)

    try:
        if hasattr(ch, "edit"):
            await ch.edit(sync_permissions=True, reason="ZeroX sync_channel_permissions")  # type: ignore[union-attr]
        else:
            return refuse("channel does not support syncing permissions")
    except discord.Forbidden:
        return refuse("bot forbidden from syncing permissions")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    return result_json(True, action="sync_channel_permissions", channel=ch.name, category=cat.name)


async def lock_channel(
    guild: discord.Guild,
    channel: str | None = None,
    *,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    """Deny @everyone send (text) or connect (voice)."""
    ch, err = _resolve_overwrite_channel(guild, channel, current_channel)
    if err or ch is None:
        return err or refuse("channel not found")
    ok, reason = can_manage_channel(guild, ch)
    if not ok:
        return refuse(reason)

    deny = lock_overwrite_bits(ch)
    try:
        existing = ch.overwrites_for(guild.default_role)
        prev = {b: getattr(existing, b, None) for b in deny}
        new_ow = merge_overwrite(existing, deny=deny)
        await ch.set_permissions(guild.default_role, overwrite=new_ow, reason="ZeroX lock_channel")
    except discord.Forbidden:
        return refuse("bot forbidden from locking channel")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    return result_json(True, action="lock_channel", channel=ch.name, channel_id=str(ch.id), denied=deny, prev=prev)


async def unlock_channel(
    guild: discord.Guild,
    channel: str | None = None,
    *,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    """Reset @everyone send/connect overwrite bits to inherit."""
    ch, err = _resolve_overwrite_channel(guild, channel, current_channel)
    if err or ch is None:
        return err or refuse("channel not found")
    ok, reason = can_manage_channel(guild, ch)
    if not ok:
        return refuse(reason)

    reset = lock_overwrite_bits(ch)
    try:
        existing = ch.overwrites_for(guild.default_role)
        prev = {b: getattr(existing, b, None) for b in reset}
        new_ow = merge_overwrite(existing, reset=reset)
        await ch.set_permissions(guild.default_role, overwrite=new_ow, reason="ZeroX unlock_channel")
    except discord.Forbidden:
        return refuse("bot forbidden from unlocking channel")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    return result_json(True, action="unlock_channel", channel=ch.name, channel_id=str(ch.id), reset=reset, prev=prev)


# --- channel settings ---


async def set_slowmode(
    guild: discord.Guild,
    seconds: int | str | None = None,
    channel: str | None = None,
    *,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    ch, err = _resolve_managed_channel(guild, channel, current_channel)
    if err:
        return err
    if not isinstance(ch, (discord.TextChannel, discord.Thread)):
        return refuse("slowmode only works on text channels or threads")

    ok, reason = can_manage_channel(guild, ch)
    if not ok:
        return refuse(reason)

    delay = parse_duration_seconds(seconds) if seconds not in (None, "") else 0
    if delay is None:
        return refuse("seconds must be a number or duration like 30s / 5m (max 6h)")
    delay = max(0, min(delay, 21600))
    previous = int(getattr(ch, "slowmode_delay", 0) or 0)
    try:
        await ch.edit(slowmode_delay=delay, reason="ZeroX set_slowmode")
    except discord.Forbidden:
        return refuse("bot forbidden from editing slowmode")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    return result_json(
        True, action="set_slowmode", channel=ch.name, channel_id=str(ch.id), slowmode_delay=delay, previous=previous
    )


async def edit_channel(
    guild: discord.Guild,
    channel: str | None = None,
    name: str | None = None,
    topic: str | None = None,
    nsfw: bool | str | None = None,
    category: str | None = None,
    position: int | str | None = None,
    user_limit: int | str | None = None,
    bitrate: int | str | None = None,
    *,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    ch, err = _resolve_managed_channel(guild, channel, current_channel)
    if err or ch is None:
        return err or refuse("channel not found")
    ok, reason = can_manage_channel(guild, ch)
    if not ok:
        return refuse(reason)

    options: dict[str, Any] = {}
    if name is not None and str(name).strip():
        options["name"] = (
            _slug(str(name))
            if isinstance(ch, (discord.TextChannel, discord.ForumChannel))
            else str(name).strip()[:100]
        )
    if topic is not None and hasattr(ch, "topic"):
        options["topic"] = str(topic)[:1024]
    nsfw_val = parse_bool(nsfw)
    if nsfw_val is not None and hasattr(ch, "nsfw"):
        options["nsfw"] = nsfw_val
    # Thread.edit() has no category/position — only real guild channels can move
    is_thread = isinstance(ch, discord.Thread)
    if category is not None:
        if is_thread:
            return refuse("threads can't be moved to a category — edit the parent channel instead")
        if str(category).strip().lower() in {"none", "null", "clear", ""}:
            options["category"] = None
        else:
            cat, cerr = resolve_category(guild, category)
            if cerr:
                return refuse(cerr)
            options["category"] = cat
    if position is not None:
        if is_thread:
            return refuse("threads don't have a position — edit the parent channel instead")
        try:
            options["position"] = int(position)
        except (TypeError, ValueError):
            return refuse("position must be an integer")
    if user_limit is not None and isinstance(ch, discord.VoiceChannel):
        try:
            options["user_limit"] = max(0, min(int(user_limit), 99))
        except (TypeError, ValueError):
            return refuse("user_limit must be an integer")
    if bitrate is not None and isinstance(ch, (discord.VoiceChannel, discord.StageChannel)):
        try:
            options["bitrate"] = max(8000, min(int(bitrate), guild.bitrate_limit))
        except (TypeError, ValueError):
            return refuse("bitrate must be an integer")

    if not options:
        return refuse("nothing to edit — pass name, topic, nsfw, category, position, etc.")

    # Old values of exactly the fields we change, so undo_last_action can restore them
    previous: dict[str, Any] = {}
    for key in options:
        if key == "category":
            cat_now = getattr(ch, "category", None)
            previous["category"] = cat_now.id if cat_now else None
        elif hasattr(ch, key):
            previous[key] = getattr(ch, key)

    try:
        edited = await getattr(ch, "edit")(**options, reason="ZeroX edit_channel")
        target = edited or ch
    except discord.Forbidden:
        return refuse("bot forbidden from editing that channel")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    return result_json(
        True,
        action="edit_channel",
        **_channel_payload(target),
        channel_id=str(target.id),
        updated=list(options.keys()),
        previous=previous,
    )


async def delete_channel(
    guild: discord.Guild,
    channel: str | None = None,
    reason: str | None = None,
    *,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    if not channel or not str(channel).strip():
        # Never silently fall back to "the channel we're talking in" for a delete
        return refuse("name the channel to delete explicitly (mention, name, or id)")
    ch, err = _resolve_managed_channel(guild, channel, None)
    if err or ch is None:
        return err or refuse("channel not found")
    ok, reason_perm = can_manage_channel(guild, ch)
    if not ok:
        return refuse(reason_perm)

    payload = _channel_payload(ch)
    try:
        # py-cord: Thread.delete() takes no reason (GuildChannel.delete does)
        if isinstance(ch, discord.Thread):
            await ch.delete()
        else:
            await ch.delete(reason=reason or "ZeroX delete_channel")
    except discord.Forbidden:
        return refuse("bot forbidden from deleting that channel")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    return result_json(True, action="delete_channel", **payload)


async def clone_channel(
    guild: discord.Guild,
    channel: str | None = None,
    name: str | None = None,
    *,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    ch, err = _resolve_managed_channel(guild, channel, current_channel)
    if err or ch is None:
        return err or refuse("channel not found")
    if isinstance(ch, discord.Thread):
        return refuse("can't clone a thread — clone the parent channel instead")
    ok, reason = can_manage_channel(guild, ch)
    if not ok:
        return refuse(reason)

    try:
        if not hasattr(ch, "clone"):
            return refuse("this channel type cannot be cloned")
        cloned = await getattr(ch, "clone")(name=_slug(name) if name else None, reason="ZeroX clone_channel")
    except discord.Forbidden:
        return refuse("bot forbidden from cloning that channel")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")
    except AttributeError:
        return refuse("this channel type cannot be cloned")

    return result_json(True, action="clone_channel", source=ch.name, **_channel_payload(cloned))


# --- create channels ---


async def create_channel(
    guild: discord.Guild,
    name: str | None = None,
    type: str | None = "text",
    category: str | None = None,
    topic: str | None = None,
    nsfw: bool | str | None = None,
    user_limit: int | str | None = None,
    bitrate: int | str | None = None,
    **_: Any,
) -> str:
    """
    Create a channel of any supported type:
    text | voice | announcement/news | forum | category | stage
    Announcement/news requires Community (NEWS feature).
    Bot never joins voice — creating VC is fine.
    """
    if not name or not str(name).strip():
        return refuse("channel name is required")

    me = guild.me
    if me is None or not (me.guild_permissions.manage_channels or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Channels")

    kind = (type or "text").strip().lower()
    aliases = {
        "text": "text",
        "chat": "text",
        "voice": "voice",
        "vc": "voice",
        "announcement": "announcement",
        "announcements": "announcement",
        "news": "announcement",
        "forum": "forum",
        "category": "category",
        "cat": "category",
        "stage": "stage",
    }
    kind = aliases.get(kind, kind)
    if kind not in {"text", "voice", "announcement", "forum", "category", "stage"}:
        return refuse("type must be text, voice, announcement, forum, category, or stage")

    cat, cerr = resolve_category(guild, category)
    if cerr:
        return refuse(cerr)

    nsfw_val = parse_bool(nsfw, default=False) or False
    topic_val = (str(topic)[:1024] if topic else None)
    clean_name = _slug(str(name)) if kind in {"text", "announcement", "forum"} else str(name).strip()[:100]

    try:
        if kind == "category":
            ch = await guild.create_category(name=clean_name[:100], reason="ZeroX create_channel")
        elif kind == "text":
            ch = await guild.create_text_channel(
                name=clean_name,
                category=cat,
                topic=str(topic_val or ""),
                nsfw=nsfw_val,
                reason="ZeroX create_channel",
            )
        elif kind == "announcement":
            if not guild_is_community(guild):
                return refuse(
                    "announcement/news channels require Community enabled "
                    "(Server Settings → Enable Community). Guild needs NEWS feature."
                )
            ch = await guild.create_text_channel(
                name=clean_name,
                category=cat,
                topic=str(topic_val or ""),
                nsfw=nsfw_val,
                reason="ZeroX create_channel",
            )
            try:
                if isinstance(ch, discord.TextChannel):
                    ch = await ch.edit(type=discord.ChannelType.news, reason="ZeroX convert to announcement")
            except discord.HTTPException as exc:
                return refuse(f"created text channel but failed to convert to announcement: {exc}")
        elif kind == "voice":
            kwargs: dict[str, Any] = {
                "name": clean_name,
                "category": cat,
                "reason": "ZeroX create_channel",
            }
            if user_limit is not None:
                kwargs["user_limit"] = max(0, min(int(user_limit), 99))
            if bitrate is not None:
                kwargs["bitrate"] = max(8000, min(int(bitrate), guild.bitrate_limit))
            ch = await guild.create_voice_channel(**kwargs)
        elif kind == "forum":
            ch = await guild.create_forum_channel(
                name=clean_name,
                category=cat,
                topic=topic_val or "",
                nsfw=nsfw_val,
                reason="ZeroX create_channel",
            )
        elif kind == "stage":
            ch = await guild.create_stage_channel(
                name=clean_name,
                topic=topic_val or clean_name,
                category=cat,
                reason="ZeroX create_channel",
            )
        else:
            return refuse("unsupported channel type")
    except (TypeError, ValueError) as exc:
        return refuse(f"bad arguments: {exc}")
    except discord.Forbidden:
        return refuse("bot forbidden from creating that channel type")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    if ch is None:
        return refuse("channel creation failed")

    return result_json(True, action="create_channel", requested_type=kind, **_channel_payload(ch))


# Back-compat aliases the model may still call
async def create_text_channel(
    guild: discord.Guild,
    name: str | None = None,
    category: str | None = None,
    topic: str | None = None,
    **kwargs: Any,
) -> str:
    return await create_channel(guild, name=name, type="text", category=category, topic=topic, **kwargs)


async def create_voice_channel(
    guild: discord.Guild,
    name: str | None = None,
    category: str | None = None,
    user_limit: int | str | None = None,
    bitrate: int | str | None = None,
    **kwargs: Any,
) -> str:
    return await create_channel(
        guild,
        name=name,
        type="voice",
        category=category,
        user_limit=user_limit,
        bitrate=bitrate,
        **kwargs,
    )


async def create_announcement_channel(
    guild: discord.Guild,
    name: str | None = None,
    category: str | None = None,
    topic: str | None = None,
    **kwargs: Any,
) -> str:
    return await create_channel(
        guild, name=name, type="announcement", category=category, topic=topic, **kwargs
    )


async def create_forum_channel(
    guild: discord.Guild,
    name: str | None = None,
    category: str | None = None,
    topic: str | None = None,
    **kwargs: Any,
) -> str:
    return await create_channel(guild, name=name, type="forum", category=category, topic=topic, **kwargs)


async def create_category(
    guild: discord.Guild,
    name: str | None = None,
    **kwargs: Any,
) -> str:
    return await create_channel(guild, name=name, type="category", **kwargs)


async def bulk_create_channels(
    guild: discord.Guild,
    names: str | list[str] | None = None,
    type: str | None = "text",
    category: str | None = None,
    **kwargs: Any,
) -> str:
    """Create multiple channels in one call (comma-separated names or list)."""
    if isinstance(names, str):
        raw_list = [p.strip() for p in names.replace(";", ",").split(",") if p.strip()]
    elif isinstance(names, list):
        raw_list = [str(p).strip() for p in names if str(p).strip()]
    else:
        raw_list = []

    if not raw_list:
        return refuse("names required (comma-separated channel names, e.g. 'rules, announcements, chat')")
    raw_list = list(dict.fromkeys(raw_list))
    if len(raw_list) > 15:
        return refuse("maximum 15 channels can be created per bulk call")

    created = []
    errors = []
    for ch_name in raw_list:
        res = await create_channel(guild, name=ch_name, type=type, category=category, **kwargs)
        try:
            parsed = json.loads(res)
            if parsed.get("ok"):
                created.append(parsed.get("name", ch_name))
            else:
                errors.append(f"{ch_name}: {parsed.get('error')}")
        except Exception:
            errors.append(f"{ch_name}: error")

    return result_json(
        True,
        action="bulk_create_channels",
        created_count=len(created),
        created=created,
        errors=errors or None,
    )


async def set_category_slowmode(
    guild: discord.Guild,
    category: str | None = None,
    seconds: int | str | None = 0,
    **_: Any,
) -> str:
    """Set slowmode for all text channels in a category."""
    if not category:
        return refuse("category is required")

    from zeroai.tools.common import resolve_category
    cat, err = resolve_category(guild, category)
    if err or not cat:
        return refuse(err or "category not found")

    sec = parse_duration_seconds(seconds) if seconds not in (None, "") else 0
    if sec is None:
        return refuse("seconds must be a number or duration like 30s / 5m (max 6h)")
    sec = max(0, min(sec, 21600))

    me = bot_member(guild)
    updated = []
    errors = []
    for ch in cat.text_channels:
        perms = ch.permissions_for(me) if me else None
        if not perms or not (perms.manage_channels or perms.administrator):
            errors.append(f"#{ch.name}: lacks permission")
            continue
        try:
            await ch.edit(slowmode_delay=sec, reason=f"ZeroX set_category_slowmode for {cat.name}")
            updated.append(ch.name)
        except discord.HTTPException as exc:
            errors.append(f"#{ch.name}: {exc}")

    return result_json(
        True,
        action="set_category_slowmode",
        category=cat.name,
        slowmode_seconds=sec,
        updated_channels=updated,
        count=len(updated),
        errors=errors or None,
    )


async def clone_channel_permissions(
    guild: discord.Guild,
    source_channel: str | None = None,
    target_channel: str | None = None,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Copy all role and member permission overwrites from a source channel to a target channel."""
    if requester is None:
        return refuse("internal: missing requester")

    src = resolve_channel(guild, source_channel)
    dst = resolve_channel(guild, target_channel)
    if src is None:
        return refuse("source_channel not found")
    if dst is None:
        return refuse("target_channel not found")
    if src.id == dst.id:
        return refuse("source and target channels cannot be the same")

    me = bot_member(guild)
    if me is None or not (me.guild_permissions.manage_channels or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Channels")

    if isinstance(src, discord.Thread) or isinstance(dst, discord.Thread):
        return refuse("threads do not have permission overwrites")

    try:
        # Copy overwrites
        new_overwrites: dict[Any, discord.PermissionOverwrite] = dict(src.overwrites)
        if hasattr(dst, "edit"):
            await getattr(dst, "edit")(overwrites=new_overwrites, reason=f"Cloned permissions from #{src.name} by {requester}")
        else:
            return refuse("target channel does not support editing overwrites")
    except discord.Forbidden:
        return refuse("bot forbidden from updating target channel permissions")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    return result_json(
        True,
        action="clone_channel_permissions",
        source=src.name,
        target=dst.name,
        overwrites_copied=len(new_overwrites),
    )


async def archive_channel(
    guild: discord.Guild,
    channel: str | None = None,
    category_name: str | None = "Archived",
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Move a channel into an Archived category and set @everyone Send Messages to False."""
    if requester is None:
        return refuse("internal: missing requester")

    target = resolve_channel(guild, channel)
    if target is None:
        return refuse("channel not found")

    me = bot_member(guild)
    if me is None or not (me.guild_permissions.manage_channels or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Channels")

    cat_name = (category_name or "Archived").strip()
    archive_cat = discord.utils.get(guild.categories, name=cat_name)
    if archive_cat is None:
        try:
            archive_cat = await guild.create_category(
                name=cat_name,
                reason="ZeroX archive category creation",
            )
        except (discord.Forbidden, discord.HTTPException) as exc:
            return refuse(f"failed to create archive category: {exc}")

    if isinstance(target, (discord.Thread, discord.CategoryChannel)):
        return refuse("only regular channels can be archived (not threads or categories)")

    everyone = guild.default_role
    try:
        await getattr(target, "edit")(category=archive_cat, reason=f"Archived by {requester}")
        # Merge so existing bits (e.g. a hidden channel's view deny) survive the archive
        new_ow = merge_overwrite(target.overwrites_for(everyone), deny=lock_overwrite_bits(target))
        await target.set_permissions(everyone, overwrite=new_ow, reason=f"Channel archived by {requester}")
    except discord.Forbidden:
        return refuse("forbidden: could not move or lock archived channel")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    return result_json(
        True,
        action="archive_channel",
        channel=target.name,
        category=archive_cat.name,
        locked_for_everyone=True,
    )


async def set_channel_topic(
    guild: discord.Guild,
    channel: str | None = None,
    topic: str | None = None,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Update or clear the topic of a text channel or forum."""
    if requester is None:
        return refuse("internal: missing requester")

    target = resolve_channel(guild, channel)
    if target is None:
        return refuse("channel not found")
    if not isinstance(target, discord.TextChannel) and not getattr(target, "type", None) == discord.ChannelType.forum:
        return refuse("channel does not support topics")

    me = bot_member(guild)
    if me is None or not (me.guild_permissions.manage_channels or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Channels")

    new_topic = (topic or "").strip()[:1024]
    try:
        await getattr(target, "edit")(topic=new_topic or None, reason=f"Topic updated by {requester}")
    except discord.Forbidden:
        return refuse("bot lacks permission to edit this channel")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    return result_json(
        True,
        action="set_channel_topic",
        channel=target.name,
        topic=new_topic or None,
    )


async def sync_all_channels_in_category(
    guild: discord.Guild,
    category: str | None = None,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Sync permissions of every channel in a category with the category's permissions."""
    if requester is None:
        return refuse("internal: missing requester")

    from zeroai.tools.common import resolve_category
    cat, err = resolve_category(guild, category)
    if err or not cat:
        return refuse(err or "category not found")

    me = bot_member(guild)
    if me is None or not (me.guild_permissions.manage_channels or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Channels")

    synced = []
    failed = []
    for ch in cat.channels:
        try:
            if hasattr(ch, "edit"):
                await getattr(ch, "edit")(sync_permissions=True, reason=f"Synced category permissions by {requester}")
                synced.append(ch.name)
            else:
                failed.append(ch.name)
        except Exception:
            failed.append(ch.name)

    return result_json(
        True,
        action="sync_all_channels_in_category",
        category=cat.name,
        synced_count=len(synced),
        synced=synced,
        failed=failed or None,
    )


async def slowmode_raid_mode(
    guild: discord.Guild,
    seconds: int | str = 15,
    include_categories: list[str] | str | None = None,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Set slowmode across all public text channels in one command to stop spam raids."""
    if requester is None:
        return refuse("internal: missing requester")
    me = bot_member(guild)
    if me is None or not (me.guild_permissions.manage_channels or me.guild_permissions.administrator):
        return refuse("bot lacks Manage Channels")

    parsed = parse_duration_seconds(seconds)
    sec = min(max(0, parsed if parsed is not None else 15), 21600)

    allowed_cats = None
    if include_categories:
        if isinstance(include_categories, str):
            allowed_cats = {c.strip().lower() for c in include_categories.split(",") if c.strip()}
        elif isinstance(include_categories, list):
            allowed_cats = {str(c).strip().lower() for c in include_categories if str(c).strip()}

    updated = []
    failed = 0
    for ch in guild.text_channels:
        if allowed_cats:
            cat_name = ch.category.name.lower() if ch.category else ""
            if cat_name not in allowed_cats:
                continue
        try:
            if ch.slowmode_delay != sec:
                await ch.edit(slowmode_delay=sec, reason=f"Slowmode raid mode ({sec}s) by {requester}")
                updated.append(ch.name)
        except Exception:
            failed += 1

    return result_json(
        True,
        action="slowmode_raid_mode",
        slowmode_seconds=sec,
        channels_updated=len(updated),
        failed_count=failed,
        channels=updated[:20],
    )





async def nuke_channel(
    guild: discord.Guild,
    channel: str | None = None,
    confirm: bool | str | None = False,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Wipe a channel completely: clone it (same perms/settings/position) and delete the original."""
    if not parse_bool(confirm, False):
        return refuse("nuke_channel needs confirm=true — every message in that channel is deleted for good")
    if not channel or not str(channel).strip():
        return refuse("name the channel to nuke explicitly")
    ch = resolve_channel(guild, channel)
    if not isinstance(ch, (discord.TextChannel, discord.VoiceChannel, discord.ForumChannel)):
        return refuse("can only nuke a text, voice, or forum channel")
    ok, why = can_manage_channel(guild, ch)
    if not ok:
        return refuse(why)
    try:
        clone = await ch.clone(reason=f"ZeroX nuke_channel by {requester}")
        await clone.edit(position=ch.position, reason="ZeroX nuke_channel")
        await ch.delete(reason=f"ZeroX nuke_channel by {requester}")
    except discord.Forbidden:
        return refuse("bot forbidden from cloning/deleting that channel")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")
    return result_json(True, action="nuke_channel", channel=clone.name, channel_id=str(clone.id), old_channel_id=str(ch.id))


async def sort_channels(
    guild: discord.Guild,
    category: str | None = None,
    reverse: bool | str | None = False,
    **_: Any,
) -> str:
    """Sort the channels inside a category alphabetically (text channels first, then voice)."""
    cat, cerr = resolve_category(guild, category)
    if cerr or cat is None:
        return refuse(cerr or "category is required")
    ok, why = can_manage_channel(guild, cat)
    if not ok:
        return refuse(why)
    kids = list(cat.channels)
    if len(kids) < 2:
        return refuse("nothing to sort")
    flip = bool(parse_bool(reverse, False))
    texts = sorted((c for c in kids if not is_voice_channel(c)), key=lambda c: c.name.lower(), reverse=flip)
    voices = sorted((c for c in kids if is_voice_channel(c)), key=lambda c: c.name.lower(), reverse=flip)
    ordered = texts + voices
    base = min(c.position for c in kids)
    payload = [{"id": c.id, "position": base + i} for i, c in enumerate(ordered)]
    try:
        await guild._state.http.bulk_channel_update(guild.id, payload, reason="ZeroX sort_channels")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")
    return result_json(True, action="sort_channels", category=cat.name, order=[c.name for c in ordered])
