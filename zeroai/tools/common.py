"""Permission name aliases and overwrite merge helpers."""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any, Iterable, Optional

import discord

from zeroai.core.config import OVERWRITE_RATE_DELAY

# Friendly aliases → discord.PermissionOverwrite / Permissions field names.
PERM_ALIASES: dict[str, str] = {
    "kick": "kick_members",
    "kick_members": "kick_members",
    "ban": "ban_members",
    "ban_members": "ban_members",
    "timeout": "moderate_members",
    "moderate": "moderate_members",
    "moderate_members": "moderate_members",
    "view_audit_log": "view_audit_log",
    "audit": "view_audit_log",
    "manage_nicknames": "manage_nicknames",
    "nicknames": "manage_nicknames",
    # view
    "view": "view_channel",
    "see": "view_channel",
    "read": "view_channel",
    "view_channel": "view_channel",
    "read_messages": "view_channel",
    # send / chat (text)
    "chat": "send_messages",
    "talk": "send_messages",
    "send": "send_messages",
    "message": "send_messages",
    "messages": "send_messages",
    "send_messages": "send_messages",
    "send_messages_in_threads": "send_messages_in_threads",
    "thread_send": "send_messages_in_threads",
    # attach
    "attach": "attach_files",
    "files": "attach_files",
    "uploads": "attach_files",
    "upload": "attach_files",
    "attach_files": "attach_files",
    # embeds / links
    "embed": "embed_links",
    "embeds": "embed_links",
    "links": "embed_links",
    "embed_links": "embed_links",
    # reactions
    "reactions": "add_reactions",
    "react": "add_reactions",
    "add_reactions": "add_reactions",
    # threads
    "threads": "create_public_threads",
    "create_threads": "create_public_threads",
    "public_threads": "create_public_threads",
    "create_public_threads": "create_public_threads",
    "private_threads": "create_private_threads",
    "create_private_threads": "create_private_threads",
    # other common
    "mention_everyone": "mention_everyone",
    "manage_messages": "manage_messages",
    "manage_channel": "manage_channels",
    "manage_channels": "manage_channels",
    "manage_permissions": "manage_permissions",
    "use_external_emojis": "use_external_emojis",
    "external_emojis": "use_external_emojis",
    "use_external_stickers": "use_external_stickers",
    "external_stickers": "use_external_stickers",
    "use_application_commands": "use_application_commands",
    "slash": "use_application_commands",
    "send_tts": "send_tts_messages",
    "tts": "send_tts_messages",
    "send_tts_messages": "send_tts_messages",
    "read_message_history": "read_message_history",
    "history": "read_message_history",
    "use_embedded_activities": "use_embedded_activities",
    "activities": "use_embedded_activities",
    # voice access for *members* (bot never joins VC itself)
    "connect": "connect",
    "join": "connect",
    "speak": "speak",
    "mic": "speak",
    "stream": "stream",
    "video": "stream",
    "use_voice_activation": "use_voice_activation",
    "vad": "use_voice_activation",
    "priority_speaker": "priority_speaker",
    "priority": "priority_speaker",
    "mute_members": "mute_members",
    "deafen_members": "deafen_members",
    "move_members": "move_members",
    "request_to_speak": "request_to_speak",
    "use_soundboard": "use_soundboard",
    "soundboard": "use_soundboard",
    "send_voice_messages": "send_voice_messages",
    "voice_messages": "send_voice_messages",
}

PERM_ALIASES.update(
    {
        "invite": "create_instant_invite",
        "invites": "create_instant_invite",
        "create_invite": "create_instant_invite",
        "manage_threads": "manage_threads",
        "manage_webhooks": "manage_webhooks",
        "webhooks": "manage_webhooks",
        "manage_roles": "manage_roles",
        "manage_events": "manage_events",
        "events": "manage_events",
        "polls": "send_polls",
        "send_polls": "send_polls",
        "external_sounds": "use_external_sounds",
        "pin": "pin_messages",
        "pins": "pin_messages",
    }
)

# Every flag a channel overwrite can carry (from the library, so new Discord perms just work)
_LIB_FLAGS: frozenset[str] = frozenset(getattr(discord.Permissions, "VALID_FLAGS", {}) or {})
# Aliases may only point at flags this py-cord build actually knows about
for _k, _v in list(PERM_ALIASES.items()):
    if _LIB_FLAGS and _v not in _LIB_FLAGS:
        PERM_ALIASES.pop(_k)
VALID_OVERWRITE_KEYS = frozenset(PERM_ALIASES.values()) | (_LIB_FLAGS - {"administrator"})


def is_voice_channel(channel: discord.abc.GuildChannel | discord.Thread | None) -> bool:
    """True for voice / stage channels."""
    if channel is None:
        return False
    voice_cls = getattr(discord, "VoiceChannel", None)
    stage_cls = getattr(discord, "StageChannel", None)
    types: tuple = tuple(t for t in (voice_cls, stage_cls) if t is not None)
    return bool(types) and isinstance(channel, types)


def lock_overwrite_bits(channel: discord.abc.GuildChannel | None) -> list[str]:
    """Permission bits to deny/reset when locking a channel."""
    if is_voice_channel(channel):
        return ["connect"]
    bits = ["send_messages", "create_public_threads", "create_private_threads"]
    forum_cls = getattr(discord, "ForumChannel", None)
    if forum_cls is not None and isinstance(channel, forum_cls):
        bits.append("send_messages_in_threads")
    return bits


def is_text_like(channel: discord.abc.GuildChannel | None) -> bool:
    """Text, news/announcement, forum, or thread-parent text surfaces."""
    if channel is None:
        return False
    return isinstance(
        channel,
        (
            discord.TextChannel,
            getattr(discord, "ForumChannel", type(None)),
        ),
    ) or type(channel).__name__ in {"TextChannel", "ForumChannel"}


def normalize_perm_name(name: str) -> Optional[str]:
    """Map a friendly or raw permission name to a Discord overwrite field."""
    if not name:
        return None
    key = str(name).strip().lower().replace(" ", "_").replace("-", "_")
    if key in PERM_ALIASES:
        return PERM_ALIASES[key]
    if key in VALID_OVERWRITE_KEYS:
        return key
    return None


def normalize_perm_list(names: Iterable[str] | str | None, default: str = "send_messages") -> list[str]:
    """Normalize one or many permission names; fall back to `default` if empty."""
    if names is None:
        return [default]
    if isinstance(names, str):
        parts = [p.strip() for p in names.replace(";", ",").split(",") if p.strip()]
        names = parts or [names]

    out: list[str] = []
    seen: set[str] = set()
    for n in names:
        canon = normalize_perm_name(n)
        if canon and canon not in seen:
            seen.add(canon)
            out.append(canon)
    return out or [default]


def overwrite_to_dict(ow: discord.PermissionOverwrite) -> dict[str, Any]:
    allow: list[str] = []
    deny: list[str] = []
    for perm, value in ow:
        if value is True:
            allow.append(perm)
        elif value is False:
            deny.append(perm)
    return {"allow": allow, "deny": deny}


def merge_overwrite(
    existing: discord.PermissionOverwrite | None,
    *,
    allow: Iterable[str] | None = None,
    deny: Iterable[str] | None = None,
    reset: Iterable[str] | None = None,
) -> discord.PermissionOverwrite:
    """Merge permission bit updates; does not wipe unrelated bits."""
    ow = discord.PermissionOverwrite()
    if existing is not None:
        for perm, value in existing:
            setattr(ow, perm, value)

    for name in allow or []:
        canon = normalize_perm_name(name)
        if not canon or not hasattr(ow, canon):
            continue
        setattr(ow, canon, True)

    for name in deny or []:
        canon = normalize_perm_name(name)
        if not canon or not hasattr(ow, canon):
            continue
        setattr(ow, canon, False)

    for name in reset or []:
        canon = normalize_perm_name(name)
        if not canon or not hasattr(ow, canon):
            continue
        setattr(ow, canon, None)

    return ow


def result_json(ok: bool, **payload: Any) -> str:
    data = {"ok": ok, **payload}
    try:
        return json.dumps(data, ensure_ascii=False, default=str, separators=(",", ":"))
    except (TypeError, ValueError):
        return json.dumps({"ok": ok, "error": "failed to encode result"}, ensure_ascii=False)


async def soft_rate_pause() -> None:
    await asyncio.sleep(OVERWRITE_RATE_DELAY)


# Strong refs so fire-and-forget tasks aren't garbage-collected mid-run
_BACKGROUND: set[asyncio.Task[Any]] = set()


def spawn_background(coro: Any, *, name: str) -> asyncio.Task[Any]:
    """Run a long job (bulk role edits, mass bans…) outside the tool timeout."""
    task = asyncio.create_task(coro, name=name)
    _BACKGROUND.add(task)
    task.add_done_callback(_BACKGROUND.discard)
    return task


async def bulk_member_job(
    members: list[Any],
    action: Any,
    *,
    label: str,
    report_to: Any = None,
    delay: float = 0.25,
) -> tuple[int, int]:
    """Apply `action(member)` to many members, pacing calls; post a summary when done."""
    done = failed = 0
    for m in members:
        try:
            await action(m)
            done += 1
        except Exception:
            failed += 1
        await asyncio.sleep(delay)
    if report_to is not None and hasattr(report_to, "send"):
        try:
            await report_to.send(
                f"✅ {label}: {done} done" + (f", {failed} failed" if failed else ""),
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except Exception:
            pass
    return done, failed


# Above this many members, bulk jobs run in the background and report back when done
BULK_INLINE_MAX = 40


async def gather_limited(coros: Iterable[Any], limit: int = 8) -> list[Any]:
    """Run coroutines concurrently (bounded). Exceptions are returned, not raised.

    Channel-overwrite edits are rate-limited per channel by Discord, so editing many
    different channels in parallel is several times faster than doing them one by one.
    """
    sem = asyncio.Semaphore(max(1, limit))

    async def _one(c: Any) -> Any:
        async with sem:
            return await c

    return list(await asyncio.gather(*(_one(c) for c in coros), return_exceptions=True))


def roles_below(guild: discord.Guild, pivot: discord.Role) -> list[discord.Role]:
    return [r for r in guild.roles if r < pivot]


def parse_bool(value: Any, default: bool | None = None) -> bool | None:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    s = str(value).strip().lower()
    if s in {"1", "true", "yes", "y", "on"}:
        return True
    if s in {"0", "false", "no", "n", "off"}:
        return False
    return default


def parse_color(value: Any) -> discord.Colour | None:
    if value is None or value == "":
        return None
    if isinstance(value, int):
        return discord.Colour(value & 0xFFFFFF)
    raw = str(value).strip().lstrip("#")
    try:
        return discord.Colour(int(raw, 16) & 0xFFFFFF)
    except ValueError:
        return None


def guild_is_community(guild: discord.Guild) -> bool:
    features = {str(f).upper() for f in (guild.features or [])}
    return "COMMUNITY" in features or "NEWS" in features


def resolve_category(
    guild: discord.Guild,
    category: str | None,
) -> tuple[discord.CategoryChannel | None, str | None]:
    """Return (category, error). error set if name given but not found."""
    if not category:
        return None, None
    from zeroai.utils.resolve import resolve_channel

    resolved = resolve_channel(guild, category)
    if isinstance(resolved, discord.CategoryChannel):
        return resolved, None
    needle = str(category).strip().lower().lstrip("#")
    for c in guild.categories:
        if c.name.lower() == needle or needle in c.name.lower():
            return c, None
    return None, f"category not found: {category}"


async def send_json_file(channel: Any, filename: str, data: Any, *, content: str = "") -> int | None:
    """Upload `data` as a .json attachment in `channel`. Returns the message id (or None).

    Big exports go to the admin as a file — piping them through the model would cost
    thousands of tokens and the model can't hand anyone a file anyway.
    """
    import io

    if channel is None or not hasattr(channel, "send"):
        return None
    raw = json.dumps(data, ensure_ascii=False, indent=2, default=str).encode("utf-8")
    try:
        msg = await channel.send(
            content or None,
            file=discord.File(io.BytesIO(raw), filename=filename),
            allowed_mentions=discord.AllowedMentions.none(),
        )
    except discord.HTTPException:
        return None
    return msg.id


# --- message references (id / jump link / "the message I replied to") ---

MSG_LINK_RE = re.compile(
    r"(?:https?://)?(?:(?:ptb|canary)\.)?discord(?:app)?\.com/channels/"
    r"(?P<guild>\d+)/(?P<channel>\d+)/(?P<message>\d+)",
    re.IGNORECASE,
)
SNOWFLAKE_RE = re.compile(r"^\d{15,22}$")


def parse_message_ref(raw: Any) -> tuple[int | None, int | None]:
    """Message id or jump link → (message_id, channel_id_from_link_or_None)."""
    if raw is None:
        return None, None
    text = str(raw).strip()
    if not text:
        return None, None
    link = MSG_LINK_RE.search(text)
    if link:
        return int(link.group("message")), int(link.group("channel"))
    if SNOWFLAKE_RE.fullmatch(text):
        return int(text), None
    return None, None


def messageable(ch: Any) -> Any:
    """The channel if it can hold messages (text, thread, voice/stage text chat), else None."""
    if isinstance(ch, (discord.TextChannel, discord.Thread, discord.VoiceChannel, discord.StageChannel)):
        return ch
    return None


async def fetch_target_message(
    guild: discord.Guild,
    *,
    message_id: Any,
    channel: str | None,
    current_channel: Any,
    source_message: discord.Message | None,
    use_replied_message: Any = None,
) -> tuple[discord.Message | None, str | None]:
    """Resolve a message by id, jump link, or the admin's reply. Returns (message, error_json)."""
    from zeroai.utils.resolve import resolve_channel

    if parse_bool(use_replied_message, False):
        if source_message is None or source_message.reference is None:
            return None, result_json(False, error="admin did not reply to a message")
        ref = source_message.reference
        resolved = getattr(ref, "resolved", None)
        if isinstance(resolved, discord.Message):
            return resolved, None
        if ref.message_id is None:
            return None, result_json(False, error="could not resolve replied message")
        ch_id = ref.channel_id or getattr(source_message.channel, "id", None)
        mid = int(ref.message_id)
    else:
        mid, ch_id = parse_message_ref(message_id)
        if mid is None:
            return None, result_json(False, error="need message_id, a message link, or use_replied_message=true")

    fallback = current_channel
    if ch_id is not None and channel is None:
        linked = guild.get_channel(ch_id) or guild.get_thread(ch_id)
        if linked is None:
            try:
                linked = await guild.fetch_channel(ch_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                linked = None
        # Links to other servers' channels are ignored (fetch_channel only sees this guild)
        if linked is not None and getattr(linked, "guild", None) is not None and linked.guild.id == guild.id:
            fallback = linked

    target = messageable(resolve_channel(guild, channel, fallback=fallback))
    if target is None:
        return None, result_json(False, error="channel not found / not messageable")
    try:
        msg = await target.fetch_message(mid)
    except discord.NotFound:
        return None, result_json(False, error="message not found")
    except discord.Forbidden:
        return None, result_json(False, error="bot forbidden from reading that message")
    except discord.HTTPException as exc:
        return None, result_json(False, error=f"discord error: {exc}")
    return msg, None
