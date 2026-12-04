"""XP & levels (no AI): members earn XP for chatting, level up, and unlock role rewards.

Uses the familiar MEE6-style curve: going from level n to n+1 costs 5n² + 50n + 100 XP.
Runtime lives in zeroai.bot.automations (every member message).
"""

from __future__ import annotations

from typing import Any

import discord

from zeroai.bot import features
from zeroai.storage.db import db
from zeroai.tools.common import parse_bool, result_json
from zeroai.tools.perms import can_manage_role, refuse, unsafe_auto_role
from zeroai.utils.resolve import resolve_channel, resolve_member, resolve_role

DEFAULT_MESSAGE = "🎉 {mention} reached **level {level}**!"


def xp_for_next(level: int) -> int:
    return 5 * level * level + 50 * level + 100


def total_xp_for(level: int) -> int:
    return sum(xp_for_next(n) for n in range(max(0, level)))


def level_from_xp(xp: int) -> int:
    level = 0
    while xp >= xp_for_next(level):
        xp -= xp_for_next(level)
        level += 1
        if level > 1000:
            break
    return level


async def _config(guild_id: int) -> dict[str, Any]:
    return await db.a_get_json_setting(guild_id, features.LEVELING_KEY, {}) or {}


async def _save(guild_id: int, cfg: dict[str, Any], by: int) -> None:
    await db.a_set_json_setting(guild_id, features.LEVELING_KEY, cfg or None, updated_by=by)
    features.invalidate(guild_id)


async def setup_leveling(
    guild: discord.Guild,
    enabled: bool | str | None = True,
    announce_channel: str | None = None,
    message: str | None = None,
    xp_per_message: int | str | None = None,
    cooldown_seconds: int | str | None = None,
    ignore_channels: str | None = None,
    stack_roles: bool | str | None = None,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Turn XP/levels on or off and tune them. announce_channel: a channel, 'same' (where they chatted), or 'off'."""
    if requester is None:
        return refuse("internal: missing requester")
    cfg = await _config(guild.id)
    on = parse_bool(enabled, True)
    cfg["enabled"] = bool(on)
    if announce_channel is not None:
        raw = str(announce_channel).strip().lower()
        if raw in {"off", "none", "disable"}:
            cfg["announce"] = "off"
        elif raw in {"dm", "dms", "direct"}:
            cfg["announce"] = "dm"
        elif raw in {"same", "here", "current"}:
            cfg["announce"] = "same"
        else:
            ch = resolve_channel(guild, announce_channel)
            if ch is None or not hasattr(ch, "send"):
                return refuse("announce_channel not found")
            cfg["announce"] = str(ch.id)
    cfg.setdefault("announce", "same")
    if message is not None:
        cfg["message"] = str(message).strip()[:500] or DEFAULT_MESSAGE
    if xp_per_message is not None:
        try:
            cfg["xp"] = max(1, min(int(xp_per_message), 200))
        except (TypeError, ValueError):
            return refuse("xp_per_message must be a number")
    if cooldown_seconds is not None:
        try:
            cfg["cooldown"] = max(0, min(int(cooldown_seconds), 3600))
        except (TypeError, ValueError):
            return refuse("cooldown_seconds must be a number")
    if ignore_channels is not None:
        ids = []
        for part in str(ignore_channels).split(","):
            if part.strip() and part.strip().lower() not in {"none", "clear"}:
                ch = resolve_channel(guild, part.strip())
                if ch is None:
                    return refuse(f"channel not found: {part.strip()}")
                ids.append(str(ch.id))
        cfg["ignore"] = ids
    if stack_roles is not None:
        cfg["stack_roles"] = bool(parse_bool(stack_roles, True))
    await _save(guild.id, cfg, requester.id)
    return result_json(
        True,
        action="setup_leveling",
        enabled=cfg["enabled"],
        announce=cfg.get("announce"),
        xp_per_message=f"~{cfg.get('xp', 20)} (random 75-125%)",
        cooldown_seconds=cfg.get("cooldown", 60),
        level_roles=len(cfg.get("roles") or {}),
    )


async def get_leveling_config(guild: discord.Guild, **_: Any) -> str:
    cfg = await _config(guild.id)
    roles = {lvl: getattr(guild.get_role(int(rid)), "name", rid) for lvl, rid in (cfg.get("roles") or {}).items()}
    return result_json(
        True,
        action="get_leveling_config",
        enabled=bool(cfg.get("enabled")),
        announce=cfg.get("announce", "same"),
        message=cfg.get("message", DEFAULT_MESSAGE),
        xp_per_message=cfg.get("xp", 20),
        cooldown_seconds=cfg.get("cooldown", 60),
        stack_roles=cfg.get("stack_roles", True),
        level_roles=roles,
        ignored_channels=len(cfg.get("ignore") or []),
    )


async def set_level_role(
    guild: discord.Guild,
    level: int | str | None = None,
    role: str | None = None,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Give `role` automatically when members reach `level`."""
    if requester is None:
        return refuse("internal: missing requester")
    try:
        lvl = max(1, min(int(level), 500))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return refuse("level must be a number")
    r = resolve_role(guild, role)
    if r is None:
        return refuse("role not found")
    unsafe = unsafe_auto_role(r)
    if unsafe:
        return refuse(unsafe)
    ok, why = can_manage_role(guild, r, requester)
    if not ok:
        return refuse(why)
    cfg = await _config(guild.id)
    cfg.setdefault("roles", {})[str(lvl)] = str(r.id)
    cfg.setdefault("enabled", True)
    await _save(guild.id, cfg, requester.id)
    return result_json(True, action="set_level_role", level=lvl, role=r.name)


async def remove_level_role(guild: discord.Guild, level: int | str | None = None, *, requester: discord.Member | None = None, **_: Any) -> str:
    cfg = await _config(guild.id)
    if (cfg.get("roles") or {}).pop(str(level).strip(), None) is None:
        return refuse("no role reward at that level")
    await _save(guild.id, cfg, getattr(requester, "id", 0))
    return result_json(True, action="remove_level_role", level=str(level))


async def get_rank(guild: discord.Guild, member: str | None = None, **_: Any) -> str:
    target = await resolve_member(guild, member)
    if target is None:
        return refuse("member not found")
    row = await db.a_get_xp(guild.id, target.id)
    if row is None:
        return result_json(True, action="get_rank", member=str(target), xp=0, level=0, note="no XP yet")
    lvl = level_from_xp(int(row["xp"]))
    into = int(row["xp"]) - total_xp_for(lvl)
    return result_json(
        True,
        action="get_rank",
        member=str(target),
        level=lvl,
        xp=int(row["xp"]),
        progress=f"{into}/{xp_for_next(lvl)} to level {lvl + 1}",
        rank=row["rank"],
        messages=row["messages"],
    )


async def xp_leaderboard(
    guild: discord.Guild,
    limit: int | str | None = 10,
    post: bool | str | None = False,
    *,
    current_channel: Any = None,
    **_: Any,
) -> str:
    """Top members by XP. post=true also posts a leaderboard embed in this channel."""
    try:
        cap = max(1, min(int(limit or 10), 25))
    except (TypeError, ValueError):
        cap = 10
    rows = await db.a_xp_leaderboard(guild.id, limit=cap)
    out = []
    for i, r in enumerate(rows, 1):
        m = guild.get_member(int(r["user_id"]))
        out.append({"rank": i, "member": str(m) if m else str(r["user_id"]), "level": level_from_xp(int(r["xp"])), "xp": r["xp"]})
    if parse_bool(post, False) and out and hasattr(current_channel, "send"):
        medals = {1: "🥇", 2: "🥈", 3: "🥉"}
        lines = []
        for o in out:
            badge = medals.get(o["rank"]) or f"**{o['rank']}.**"
            lines.append(f"{badge} {o['member']} — level {o['level']} ({o['xp']:,} XP)")
        embed = discord.Embed(title=f"🏆 {guild.name} leaderboard", description="\n".join(lines)[:4000], colour=0xF1C40F)
        try:
            await current_channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            pass
    return result_json(True, action="xp_leaderboard", count=len(out), leaderboard=out)


async def set_member_xp(
    guild: discord.Guild,
    member: str | None = None,
    xp: int | str | None = None,
    level: int | str | None = None,
    add: int | str | None = None,
    **_: Any,
) -> str:
    """Set a member's XP or level directly, or add/remove XP (add=-50)."""
    target = await resolve_member(guild, member)
    if target is None:
        return refuse("member not found")
    current = await db.a_get_xp(guild.id, target.id)
    cur_xp = int(current["xp"]) if current else 0
    try:
        if level not in (None, ""):
            new_xp = total_xp_for(max(0, min(int(level), 500)))
        elif xp not in (None, ""):
            new_xp = max(0, int(xp))
        elif add not in (None, ""):
            new_xp = max(0, cur_xp + int(add))
        else:
            return refuse("pass xp, level, or add")
    except (TypeError, ValueError):
        return refuse("xp / level / add must be numbers")
    await db.a_set_xp(guild.id, target.id, new_xp, level_from_xp(new_xp))
    return result_json(True, action="set_member_xp", member=str(target), xp=new_xp, level=level_from_xp(new_xp))


async def reset_xp(
    guild: discord.Guild,
    member: str | None = None,
    confirm: bool | str | None = False,
    **_: Any,
) -> str:
    """Reset one member's XP, or everyone's (member='all' + confirm=true)."""
    if str(member or "").strip().lower() in {"all", "everyone", "server"}:
        if not parse_bool(confirm, False):
            return refuse("resetting everyone's XP needs confirm=true")
        n = await db.a_reset_xp(guild.id)
        return result_json(True, action="reset_xp", members_reset=n)
    target = await resolve_member(guild, member)
    if target is None:
        return refuse("member not found (or member='all' with confirm=true)")
    n = await db.a_reset_xp(guild.id, target.id)
    return result_json(True, action="reset_xp", member=str(target), reset=bool(n))


async def on_message_xp(message: discord.Message, cfg: dict[str, Any]) -> None:
    """Runtime: award XP for one message, handle level-ups and role rewards."""
    import random

    guild = message.guild
    member = message.author
    if guild is None or not isinstance(member, discord.Member):
        return
    if str(message.channel.id) in (cfg.get("ignore") or []):
        return
    no_xp_roles = set(cfg.get("ignore_roles") or [])
    if no_xp_roles and any(str(r.id) in no_xp_roles for r in member.roles):
        return
    # XP boosters (Arcane-style): best role multiplier × channel multiplier
    boosts = cfg.get("boosts") or {}
    mult = 1.0
    role_mults = [float(boosts[str(r.id)]) for r in member.roles if str(r.id) in boosts]
    if role_mults:
        mult *= max(role_mults)
    if str(message.channel.id) in boosts:
        mult *= float(boosts[str(message.channel.id)])
    base = int(cfg.get("xp") or 20)
    gain = int(random.randint(int(base * 0.75), int(base * 1.25)) * mult)
    if gain <= 0:
        return
    row = await db.a_add_xp(guild.id, member.id, gain, min_interval=float(cfg.get("cooldown", 60)))
    if row is None:
        return
    await apply_level_up(guild, member, row, cfg, message.channel)


async def apply_level_up(guild: discord.Guild, member: discord.Member, row: dict[str, Any], cfg: dict[str, Any], channel: Any) -> None:
    """After an XP gain (chat or voice): store a new level, hand out role rewards and announce it."""
    new_level = level_from_xp(int(row["xp"]))
    if new_level <= int(row["level"]):
        return
    await db.a_set_level(guild.id, member.id, new_level)

    rewards = {int(k): int(v) for k, v in (cfg.get("roles") or {}).items() if str(k).isdigit() and str(v).isdigit()}
    earned = [guild.get_role(rid) for lvl, rid in rewards.items() if lvl <= new_level]
    earned = [r for r in earned if r is not None and unsafe_auto_role(r) is None and guild.me and r < guild.me.top_role]
    try:
        if earned:
            if cfg.get("stack_roles", True):
                missing = [r for r in earned if r not in member.roles]
                if missing:
                    await member.add_roles(*missing, reason=f"ZeroX level {new_level}")
            else:
                top_level = max(lvl for lvl, rid in rewards.items() if lvl <= new_level)
                keep = guild.get_role(rewards[top_level])
                drop = [guild.get_role(rid) for rid in rewards.values()]
                drop = [r for r in drop if r and r != keep and r in member.roles and r < guild.me.top_role]
                if keep and keep not in member.roles and keep in earned:
                    await member.add_roles(keep, reason=f"ZeroX level {new_level}")
                if drop:
                    await member.remove_roles(*drop, reason="ZeroX level role swap")
    except discord.HTTPException:
        pass

    where = cfg.get("announce", "same")
    if where == "off":
        return
    text = (cfg.get("message") or DEFAULT_MESSAGE).replace("{mention}", member.mention).replace(
        "{user}", member.display_name
    ).replace("{level}", str(new_level)).replace("{server}", guild.name)
    if where == "dm":
        try:
            await member.send(text[:2000])
        except discord.HTTPException:
            pass
        return
    ch = channel if where == "same" else guild.get_channel(int(where)) if str(where).isdigit() else None
    if ch is None or not hasattr(ch, "send"):
        return
    try:
        await ch.send(text[:2000], allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False))
    except discord.HTTPException:
        pass
