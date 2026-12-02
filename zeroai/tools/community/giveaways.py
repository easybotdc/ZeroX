"""Reaction giveaways (🎉) — not Discord polls and not a background loop."""

from __future__ import annotations

import json
import logging
import random
import time
from typing import Any

import discord

from zeroai.storage.db import db
from zeroai.tools.common import result_json
from zeroai.tools.perms import bot_member, refuse
from zeroai.utils.resolve import parse_duration_seconds, resolve_channel

log = logging.getLogger("zeroai.giveaways")

_REACT = "🎉"
_MAX_DURATION = 14 * 86400
_MAX_WINNERS = 10
_MENTIONS = discord.AllowedMentions(everyone=False, users=True, roles=False)


def _messageable(ch: Any) -> discord.abc.Messageable | None:
    if isinstance(ch, (discord.TextChannel, discord.Thread, discord.VoiceChannel, discord.StageChannel)):
        return ch
    return None


def _as_int(raw: Any) -> int | None:
    if raw is None or raw == "":
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _winner_count(raw: Any) -> tuple[int | None, str | None]:
    if raw is None or raw == "":
        return 1, None
    n = _as_int(raw)
    if n is None:
        return None, "winners must be an integer"
    if n < 1 or n > _MAX_WINNERS:
        return None, f"winners must be 1–{_MAX_WINNERS}"
    return n, None


async def _collect_entrants(msg: discord.Message) -> list[Any]:
    seen: set[int] = set()
    out: list[Any] = []
    for reaction in msg.reactions:
        if str(reaction.emoji) != _REACT:
            continue
        try:
            async for user in reaction.users():
                if getattr(user, "bot", False) or user.id in seen:
                    continue
                seen.add(user.id)
                out.append(user)
        except discord.HTTPException:
            log.warning("failed listing 🎉 users on message %s", msg.id)
    return out


def _pick(entrants: list[Any], n: int) -> list[Any]:
    if not entrants:
        return []
    k = min(n, len(entrants))
    return random.sample(entrants, k)


def _winners_json(winners: list[Any]) -> str:
    payload = [{"id": str(u.id), "name": str(u)} for u in winners]
    return json.dumps(payload, ensure_ascii=False)


def _announce(prize: str, winners: list[Any], *, reroll: bool, host_id: int | None) -> str:
    verb = "Rerolled" if reroll else "Ended"
    if winners:
        mentions = ", ".join(u.mention for u in winners)
        body = f"{_REACT} {verb}: **{prize}** — winner(s): {mentions}"
    else:
        body = f"{_REACT} {verb}: **{prize}** — no valid entries (bots excluded)"
    if host_id:
        body += f"\nHost: <@{host_id}>"
    return body[:2000]


async def _fetch_giveaway_message(guild: discord.Guild, row: dict[str, Any]) -> discord.Message | None:
    cid = _as_int(row.get("channel_id"))
    mid = _as_int(row.get("message_id"))
    if cid is None or mid is None:
        return None
    ch = guild.get_channel(cid) or guild.get_thread(cid)
    if ch is None:
        try:
            ch = await guild.fetch_channel(cid)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            return None
    target = _messageable(ch)
    if target is None:
        return None
    try:
        return await target.fetch_message(mid)  # type: ignore[union-attr]
    except (discord.NotFound, discord.Forbidden, discord.HTTPException):
        return None


async def _draw_row(
    guild: discord.Guild,
    row: dict[str, Any],
    *,
    reroll: bool,
    actor_id: int | None,
) -> tuple[list[dict[str, str]], str | None]:
    """Pick 🎉 entrants, announce, mark ended. Returns (winners, error)."""
    gid = _as_int(row.get("id"))
    if gid is None:
        return [], "giveaway row is missing an id"
    prize = str(row.get("prize") or "prize")
    want = _as_int(row.get("winners")) or 1
    want = max(1, min(want, _MAX_WINNERS))
    host_id = _as_int(row.get("created_by")) or actor_id

    msg = await _fetch_giveaway_message(guild, row)
    if msg is None:
        if not reroll:
            await db.a_end_giveaway(guild.id, gid, _winners_json([]), require_open=True)
        return [], "giveaway message not found — marked ended"

    entrants = await _collect_entrants(msg)
    if reroll:
        # A reroll should pick someone new, not hand it back to the previous winner(s)
        try:
            previous = {str(w.get("id")) for w in json.loads(row.get("winners_json") or "[]")}
        except (TypeError, ValueError, AttributeError):
            previous = set()
        fresh = [u for u in entrants if str(u.id) not in previous]
        entrants = fresh or entrants
    winners = _pick(entrants, want)
    payload = _winners_json(winners)
    claimed = await db.a_end_giveaway(guild.id, gid, payload, require_open=not reroll)
    if not claimed and not reroll:
        return [], "giveaway already ended"

    ch = msg.channel
    if hasattr(ch, "send"):
        try:
            await ch.send(  # type: ignore[union-attr]
                _announce(prize, winners, reroll=reroll, host_id=host_id),
                allowed_mentions=_MENTIONS,
            )
        except discord.HTTPException:
            log.warning("failed to announce giveaway %s in guild %s", gid, guild.id)

    return [{"id": str(u.id), "name": str(u)} for u in winners], None


async def start_giveaway(
    guild: discord.Guild,
    prize: str | None = None,
    duration: str | int | None = None,
    winners: int | str | None = 1,
    channel: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    """Post a 🎉 reaction giveaway. Distinct from native Discord polls."""
    if requester is None:
        return refuse("internal: missing requester")
    title = (prize or "").strip()
    if not title:
        return refuse("prize is required")
    title = title[:500]

    seconds = parse_duration_seconds(duration)
    if seconds is None or seconds <= 0:
        return refuse("need duration like 10m, 2h, 1d, 1w")
    if seconds > _MAX_DURATION:
        return refuse("max giveaway duration is 14 days")

    n, nerr = _winner_count(winners)
    if nerr or n is None:
        return refuse(nerr or "invalid winners")

    ch = resolve_channel(guild, channel, fallback=current_channel)
    target = _messageable(ch)
    if target is None:
        return refuse("channel not found / not messageable")

    me = bot_member(guild)
    if me is None:
        return refuse("bot member not available")
    perms = ch.permissions_for(me)  # type: ignore[union-attr]
    if not (perms.send_messages or perms.administrator):
        return refuse("bot lacks Send Messages in that channel")
    if not (perms.add_reactions or perms.administrator):
        return refuse("bot lacks Add Reactions")

    due_at = time.time() + seconds
    body = (
        f"{_REACT} **GIVEAWAY:** {title}\n"
        f"React with {_REACT} to enter · {n} winner(s) · ends <t:{int(due_at)}:R>"
    )[:2000]
    try:
        msg = await target.send(  # type: ignore[union-attr]
            body,
            allowed_mentions=discord.AllowedMentions(everyone=False, users=False, roles=False),
        )
        await msg.add_reaction(_REACT)
    except discord.Forbidden:
        return refuse("bot forbidden from posting or reacting in that channel")
    except discord.HTTPException as exc:
        return refuse(f"discord error: {exc}")

    gid = await db.a_add_giveaway(
        guild_id=guild.id,
        channel_id=msg.channel.id,
        message_id=msg.id,
        prize=title,
        winners=n,
        due_at=due_at,
        created_by=requester.id,
        created_by_name=getattr(requester, "display_name", None) or requester.name,
        status="open",
    )
    return result_json(
        True,
        action="start_giveaway",
        giveaway_id=gid,
        prize=title,
        winners=n,
        due_in_seconds=seconds,
        message_id=str(msg.id),
        channel_id=str(msg.channel.id),
        jump_url=msg.jump_url,
    )


async def draw_giveaway(
    guild: discord.Guild,
    giveaway_id: int | str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    if requester is None:
        return refuse("internal: missing requester")
    gid = _as_int(giveaway_id)
    if gid is None:
        return refuse("giveaway_id is required")
    row = await db.a_get_giveaway(guild.id, gid)
    if row is None:
        return refuse(f"no giveaway #{gid}")
    status = str(row.get("status") or "").lower()
    if status and status not in {"open", ""}:
        return refuse(f"giveaway #{gid} is already {status} — use reroll_giveaway")

    winners, err = await _draw_row(guild, row, reroll=False, actor_id=requester.id)
    if err:
        return refuse(err)
    return result_json(
        True,
        action="draw_giveaway",
        giveaway_id=gid,
        prize=row.get("prize"),
        winners=winners,
    )


async def reroll_giveaway(
    guild: discord.Guild,
    giveaway_id: int | str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: discord.abc.GuildChannel | None = None,
    **_: Any,
) -> str:
    """Redraw winners from the same 🎉 reaction users, even after the giveaway ended."""
    if requester is None:
        return refuse("internal: missing requester")
    gid = _as_int(giveaway_id)
    if gid is None:
        return refuse("giveaway_id is required")
    row = await db.a_get_giveaway(guild.id, gid)
    if row is None:
        return refuse(f"no giveaway #{gid}")

    winners, err = await _draw_row(guild, row, reroll=True, actor_id=requester.id)
    if err:
        return refuse(err)
    return result_json(
        True,
        action="reroll_giveaway",
        giveaway_id=gid,
        prize=row.get("prize"),
        winners=winners,
    )


async def fire_due_giveaways(bot: discord.Client) -> int:
    """End due open giveaways. Parent owns any poll loop — nothing loops here."""
    rows = await db.a_due_giveaways(time.time())
    ended = 0
    for row in rows:
        gid = _as_int(row.get("id"))
        guild_id = _as_int(row.get("guild_id"))
        if gid is None or guild_id is None:
            continue
        guild = bot.get_guild(guild_id)
        if guild is None:
            continue
        actor_id = _as_int(row.get("created_by"))
        try:
            await _draw_row(guild, row, reroll=False, actor_id=actor_id)
            ended += 1
        except Exception:
            log.exception("failed drawing due giveaway %s in guild %s", gid, guild_id)
            try:
                await db.a_end_giveaway(guild.id, gid, _winners_json([]), require_open=True)
            except Exception:
                log.exception("failed marking giveaway %s ended", gid)
    return ended


async def list_giveaways(guild: discord.Guild, **_: Any) -> str:
    """Recent giveaways with status, prize, and winners."""
    rows = await db.a_list_giveaways(guild.id)
    out = []
    for r in rows:
        try:
            winners = [w.get("name") for w in json.loads(r.get("winners_json") or "[]")]
        except (TypeError, ValueError):
            winners = []
        out.append(
            {"id": r["id"], "prize": r["prize"], "status": r["status"], "ends": f"<t:{int(r['due_at'])}:R>", "winners": winners}
        )
    return result_json(True, action="list_giveaways", count=len(out), giveaways=out)
