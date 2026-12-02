"""Guild extras that edit_server / create_invite / list_bans do not cover.

Vanity, progress bar, default notifications, locale, bulk invites, single ban
lookup, scheduled-event edit + interested users. No MFA (owner-only). No widget
(that lives in community.py).
"""

from __future__ import annotations

import inspect
from datetime import datetime, timedelta, timezone
from typing import Any, cast

import discord

from zeroai.tools.common import parse_bool, result_json, soft_rate_pause
from zeroai.tools.perms import bot_member, refuse
from zeroai.utils.resolve import parse_duration_seconds

_NONE = frozenset({"none", "null", "clear", "0", "off"})

_NOTIFY = {
    "all": "all_messages",
    "all_messages": "all_messages",
    "everything": "all_messages",
    "mentions": "only_mentions",
    "only_mentions": "only_mentions",
    "mentions_only": "only_mentions",
}

_LOCALE_ALIASES = {
    "en": "en-US",
    "en-us": "en-US",
    "english": "en-US",
    "american": "en-US",
    "en-gb": "en-GB",
    "british": "en-GB",
    "de": "de",
    "german": "de",
    "fr": "fr",
    "french": "fr",
    "es": "es-ES",
    "es-es": "es-ES",
    "spanish": "es-ES",
    "pt": "pt-BR",
    "pt-br": "pt-BR",
    "portuguese": "pt-BR",
    "ja": "ja",
    "japanese": "ja",
    "ko": "ko",
    "korean": "ko",
    "zh": "zh-CN",
    "zh-cn": "zh-CN",
    "chinese": "zh-CN",
    "zh-tw": "zh-TW",
    "ru": "ru",
    "russian": "ru",
    "it": "it",
    "italian": "it",
    "nl": "nl",
    "dutch": "nl",
    "pl": "pl",
    "polish": "pl",
    "tr": "tr",
    "turkish": "tr",
    "sv": "sv-SE",
    "sv-se": "sv-SE",
    "swedish": "sv-SE",
    "uk": "uk",
    "ukrainian": "uk",
    "vi": "vi",
    "vietnamese": "vi",
    "th": "th",
    "thai": "th",
    "hi": "hi",
    "hindi": "hi",
    "id": "id",
    "indonesian": "id",
    "cs": "cs",
    "da": "da",
    "fi": "fi",
    "el": "el",
    "hu": "hu",
    "ro": "ro",
    "bg": "bg",
    "hr": "hr",
    "lt": "lt",
    "no": "no",
}


def _need_manage_guild(guild: discord.Guild) -> str | None:
    me = bot_member(guild)
    if me is None or not (me.guild_permissions.manage_guild or me.guild_permissions.administrator):
        return "bot lacks Manage Server"
    return None


def _parse_event_time(raw: Any) -> datetime | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, datetime):
        return raw if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
    if isinstance(raw, (int, float)):
        n = float(raw)
        if n > 1_000_000_000:
            return datetime.fromtimestamp(n, tz=timezone.utc)
        secs = parse_duration_seconds(int(n))
        if secs is None:
            return None
        return datetime.now(timezone.utc) + timedelta(seconds=secs)

    text = str(raw).strip()
    if not text:
        return None
    iso = text.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(iso)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        pass
    secs = parse_duration_seconds(text)
    if secs is None:
        return None
    return datetime.now(timezone.utc) + timedelta(seconds=secs)


def _resolve_locale(raw: str) -> str | None:
    key = raw.strip()
    if not key:
        return None
    alias = _LOCALE_ALIASES.get(key.lower().replace("_", "-")) or _LOCALE_ALIASES.get(key.lower())
    if alias:
        return alias

    Locale = getattr(discord, "Locale", None)
    if Locale is not None:
        needle = key.lower().replace("-", "_")
        for loc in Locale:
            val = str(getattr(loc, "value", loc))
            name = str(getattr(loc, "name", ""))
            if val.lower() == key.lower() or name.lower() == needle or name.lower() == key.lower():
                return val
    if len(key) >= 2 and len(key) <= 12:
        return key.replace("_", "-")
    return None


async def _resolve_event(guild: discord.Guild, event: str | None) -> discord.ScheduledEvent | None:
    if not event or not str(event).strip():
        return None
    raw = str(event).strip()
    target: Any = None
    if raw.isdigit():
        getter = getattr(guild, "get_scheduled_event", None)
        if callable(getter):
            target = getter(int(raw))
        if target is None:
            fetch = getattr(guild, "fetch_scheduled_event", None)
            if callable(fetch):
                try:
                    res = fetch(int(raw))
                    target = await res if inspect.isawaitable(res) else res
                except (discord.NotFound, discord.HTTPException):
                    target = None
    if target is None:
        needle = raw.lower()
        events = list(getattr(guild, "scheduled_events", []) or [])
        matches = [e for e in events if (e.name or "").lower() == needle]
        target = matches[0] if matches else None
        if target is None:
            partial = [e for e in events if needle in (e.name or "").lower()]
            target = partial[0] if len(partial) == 1 else None
    return cast(discord.ScheduledEvent | None, target)


def _event_row(ev: discord.ScheduledEvent) -> dict[str, Any]:
    return {
        "id": str(ev.id),
        "name": ev.name,
        "description": (ev.description or "")[:160],
        "status": str(ev.status),
        "start_time": ev.start_time.isoformat() if ev.start_time else None,
        "end_time": ev.end_time.isoformat() if ev.end_time else None,
    }


async def get_vanity_url(
    guild: discord.Guild,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    code = getattr(guild, "vanity_url_code", None)
    url = getattr(guild, "vanity_url", None)
    if url is None and code:
        url = f"https://discord.gg/{code}"

    uses = None
    fetch = getattr(guild, "vanity_invite", None)
    if callable(fetch) and code:
        try:
            res = fetch()
            inv = await res if inspect.isawaitable(res) else res
            uses = getattr(inv, "uses", None) if inv is not None else None
        except (discord.Forbidden, discord.HTTPException):
            pass

    return result_json(
        True,
        action="get_vanity_url",
        code=code,
        url=url,
        uses=uses,
        has_vanity=bool(code),
    )


async def set_vanity_url(
    guild: discord.Guild,
    code: str | None = None,
    reason: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    err = _need_manage_guild(guild)
    if err:
        return refuse(err)
    if code is None or not str(code).strip():
        return refuse("vanity code is required (or 'none' to clear if the API allows it)")

    raw = str(code).strip().rstrip("/").split("/")[-1]
    clearing = raw.lower() in _NONE
    vanity = "" if clearing else raw[:32]
    why = reason or "ZeroX set_vanity_url"

    http = getattr(getattr(guild, "_state", None), "http", None)
    change = getattr(http, "change_vanity_code", None)
    if not callable(change):
        return refuse("this py-cord build cannot edit vanity URL")
    try:
        res = change(guild.id, vanity, reason=why)
        if inspect.isawaitable(res):
            await res
    except discord.Forbidden:
        return refuse("bot forbidden from editing vanity URL (needs Level 3 boosts / vanity feature)")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    new_code = getattr(guild, "vanity_url_code", vanity or None)
    return result_json(
        True,
        action="set_vanity_url",
        code=new_code or (None if clearing else vanity),
        cleared=clearing,
    )


async def set_premium_progress_bar(
    guild: discord.Guild,
    enabled: bool | str | None = None,
    reason: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    err = _need_manage_guild(guild)
    if err:
        return refuse(err)
    flag = parse_bool(enabled)
    if flag is None:
        return refuse("enabled must be true or false")
    try:
        await guild.edit(premium_progress_bar_enabled=flag, reason=reason or "ZeroX set_premium_progress_bar")
    except TypeError:
        return refuse("this py-cord build cannot set the premium progress bar")
    except discord.Forbidden:
        return refuse("bot forbidden from editing the premium progress bar")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")
    return result_json(True, action="set_premium_progress_bar", enabled=flag)


async def set_default_notifications(
    guild: discord.Guild,
    level: str | None = None,
    notifications: str | None = None,
    reason: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    err = _need_manage_guild(guild)
    if err:
        return refuse(err)
    raw = (level if level is not None else notifications) or ""
    key = str(raw).strip().lower().replace(" ", "_")
    mapped = _NOTIFY.get(key)
    Notify = getattr(discord, "NotificationLevel", None)
    value = getattr(Notify, mapped, None) if Notify is not None and mapped else None
    if value is None:
        return refuse("level: all | mentions")
    try:
        await guild.edit(default_notifications=value, reason=reason or "ZeroX set_default_notifications")
    except TypeError:
        return refuse("this py-cord build cannot set default notifications")
    except discord.Forbidden:
        return refuse("bot forbidden from editing default notifications")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")
    return result_json(True, action="set_default_notifications", level=mapped)


async def set_preferred_locale(
    guild: discord.Guild,
    locale: str | None = None,
    reason: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    err = _need_manage_guild(guild)
    if err:
        return refuse(err)
    if not locale or not str(locale).strip():
        return refuse("locale is required (e.g. en-US, de, ja)")
    resolved = _resolve_locale(str(locale))
    if resolved is None:
        return refuse("unknown locale — try en-US, en-GB, de, fr, es-ES, ja, ko, …")
    try:
        await guild.edit(preferred_locale=resolved, reason=reason or "ZeroX set_preferred_locale")
    except TypeError:
        return refuse("this py-cord build cannot set preferred_locale")
    except discord.Forbidden:
        return refuse("bot forbidden from editing preferred locale")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")
    return result_json(True, action="set_preferred_locale", locale=resolved)


async def bulk_delete_invites(
    guild: discord.Guild,
    confirm: bool | str | None = False,
    reason: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    """Delete every guild invite. Unique vs delete_invite (one code)."""
    if not parse_bool(confirm, False):
        return refuse("bulk_delete_invites needs confirm=true — this deletes ALL server invites")
    err = _need_manage_guild(guild)
    if err:
        return refuse(err)

    try:
        invites = await guild.invites()
    except discord.Forbidden:
        return refuse("bot forbidden from listing invites")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    deleted: list[str] = []
    errors: list[str] = []
    why = reason or "ZeroX bulk_delete_invites"
    for i, inv in enumerate(invites):
        try:
            await inv.delete(reason=why)
            deleted.append(inv.code)
        except (discord.Forbidden, discord.HTTPException) as exc:
            errors.append(f"{inv.code}: {exc}")
        if i and i % 8 == 0:
            await soft_rate_pause()

    if not deleted and invites:
        return refuse("deleted no invites: " + "; ".join(errors[:5]))
    return result_json(
        True,
        action="bulk_delete_invites",
        deleted=deleted,
        deleted_count=len(deleted),
        errors=errors or None,
    )


async def get_ban(
    guild: discord.Guild,
    user: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    """Single ban lookup by user id or name — not a list_bans dump."""
    if not user or not str(user).strip():
        return refuse("user id or name is required")
    me = bot_member(guild)
    if me is None or not (me.guild_permissions.ban_members or me.guild_permissions.administrator):
        return refuse("bot lacks Ban Members")

    raw = str(user).strip()
    uid: int | None = None
    if raw.startswith("<@") and raw.endswith(">"):
        inner = raw[2:-1].lstrip("!")
        if inner.isdigit():
            uid = int(inner)
    elif raw.isdigit():
        uid = int(raw)

    if uid is not None:
        try:
            entry = await guild.fetch_ban(discord.Object(id=uid))
        except discord.NotFound:
            return refuse("that user is not banned")
        except discord.Forbidden:
            return refuse("bot forbidden from fetching bans")
        except discord.HTTPException as exc:
            return refuse(f"discord error: {exc}")
        return result_json(
            True,
            action="get_ban",
            user=str(entry.user),
            user_id=str(entry.user.id),
            reason=entry.reason,
        )

    needle = raw.lower().lstrip("@")
    exact: list[Any] = []
    partial: list[Any] = []
    try:
        async for entry in guild.bans(limit=1000):
            names = {
                (entry.user.name or "").lower(),
                (getattr(entry.user, "display_name", None) or "").lower(),
                (getattr(entry.user, "global_name", None) or "").lower(),
            }
            names.discard("")
            if needle in names:
                exact.append(entry)
            elif any(needle in n for n in names):
                partial.append(entry)
    except discord.Forbidden:
        return refuse("bot forbidden from listing bans")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    hits = exact or partial
    if len(hits) > 1:
        return refuse(
            "multiple banned users matched — use an id: "
            + ", ".join(f"{e.user} ({e.user.id})" for e in hits[:5])
        )
    if not hits:
        return refuse("no banned user matched that name")
    entry = hits[0]
    return result_json(
        True,
        action="get_ban",
        user=str(entry.user),
        user_id=str(entry.user.id),
        reason=entry.reason,
    )


async def edit_scheduled_event(
    guild: discord.Guild,
    event: str | None = None,
    name: str | None = None,
    description: str | None = None,
    start: str | int | None = None,
    end: str | int | None = None,
    start_time: str | int | None = None,
    end_time: str | int | None = None,
    reason: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    """Edit an existing scheduled event. Unique vs create/delete."""
    me = bot_member(guild)
    if me is None or not (
        getattr(me.guild_permissions, "manage_events", False) or me.guild_permissions.administrator
    ):
        return refuse("bot lacks Manage Events")

    target = await _resolve_event(guild, event)
    if target is None:
        return refuse("event not found")

    options: dict[str, Any] = {}
    if name is not None and str(name).strip():
        options["name"] = str(name).strip()[:100]
    if description is not None:
        options["description"] = str(description).strip()[:1000]
    start_raw = start if start is not None else start_time
    end_raw = end if end is not None else end_time
    if start_raw is not None:
        dt = _parse_event_time(start_raw)
        if dt is None:
            return refuse("start must be ISO time or a relative duration like 2h")
        options["start_time"] = dt
    if end_raw is not None:
        dt = _parse_event_time(end_raw)
        if dt is None:
            return refuse("end must be ISO time or a relative duration like 3h")
        options["end_time"] = dt
    if not options:
        return refuse("nothing to edit — pass name, description, start, and/or end")

    try:
        updated = await target.edit(**options, reason=reason or "ZeroX edit_scheduled_event")
    except TypeError:
        # older py-cord: ScheduledEvent.edit may reject reason
        try:
            updated = await target.edit(**options)
        except discord.Forbidden:
            return refuse("bot forbidden from editing that event")
        except discord.HTTPException as exc:
            return refuse(f"discord error: {exc}")
    except discord.Forbidden:
        return refuse("bot forbidden from editing that event")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    final = updated or target
    return result_json(
        True,
        action="edit_scheduled_event",
        **_event_row(final),
        updated=list(options.keys()),
    )


async def list_event_users(
    guild: discord.Guild,
    event: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    target = await _resolve_event(guild, event)
    if target is None:
        return refuse("event not found")
    users_fn = getattr(target, "users", None)
    if not callable(users_fn):
        return refuse("this py-cord build cannot list event users")

    rows: list[dict[str, Any]] = []
    try:
        stream: Any = users_fn(limit=80)
        if hasattr(stream, "__aiter__"):
            async for entry in stream:
                user = getattr(entry, "user", entry)
                member = getattr(entry, "member", None)
                rows.append(
                    {
                        "user": str(user) if user is not None else None,
                        "user_id": str(getattr(user, "id", "")) or None,
                        "member": str(member) if member is not None else None,
                    }
                )
                if len(rows) >= 80:
                    break
        else:
            for entry in await stream:  # type: ignore[misc]
                user = getattr(entry, "user", entry)
                rows.append({"user": str(user), "user_id": str(getattr(user, "id", ""))})
                if len(rows) >= 80:
                    break
    except discord.Forbidden:
        return refuse("bot forbidden from listing event users")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    return result_json(
        True,
        action="list_event_users",
        event=target.name,
        event_id=str(target.id),
        count=len(rows),
        users=rows,
    )


__all__ = [
    "get_vanity_url",
    "set_vanity_url",
    "set_premium_progress_bar",
    "set_default_notifications",
    "set_preferred_locale",
    "bulk_delete_invites",
    "get_ban",
    "edit_scheduled_event",
    "list_event_users",
]
