"""Engagement: rank & welcome image cards, voice XP, weekly/monthly leaderboards, profiles & rep,
timezones, events with RSVP buttons and reminders, and button giveaways with requirements. No AI involved."""

from __future__ import annotations

import asyncio
import json
import logging
import random
import re
import time
from collections import Counter
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import discord
from discord.ext import commands, tasks

from utils import economy_db as eco
from utils import feature_db as fdb
from utils.converters import FriendlyMember, FriendlyRole
from utils.helpers import parse_duration, truncate
from utils.permissions import TIER_ADMIN, TIER_MEMBER, get_user_tier, has_tier

log = logging.getLogger("zerox.engagement")
RSVP = {"go": ("✅", "Going"), "maybe": ("🤔", "Maybe"), "no": ("❌", "Can't go")}


def _run(fn, *a, **k):
    return asyncio.to_thread(fn, *a, **k)


def parse_tz(text: str) -> ZoneInfo | None:
    t = text.strip()
    m = re.fullmatch(r"(?:utc|gmt)\s*([+-])\s*(\d{1,2})", t, re.I)
    if m:  # Etc/GMT signs are inverted on purpose (POSIX)
        n = int(m.group(2))
        t = "UTC" if n == 0 else f"Etc/GMT{'-' if m.group(1) == '+' else '+'}{n}"
    if t.lower() in {"utc", "gmt"}:
        t = "UTC"
    try:
        return ZoneInfo(t)
    except (ZoneInfoNotFoundError, ValueError):
        hits = [z for z in _zones() if z.lower().endswith("/" + t.lower().replace(" ", "_"))]
        return ZoneInfo(hits[0]) if hits else None


def _zones() -> set[str]:
    from zoneinfo import available_timezones

    return available_timezones()


def parse_when(text: str, tz: ZoneInfo) -> float | None:
    """'in 2h', '2026-12-10 18:00', '10/12 18:00', 'tomorrow 18:00', '18:00' → unix time."""
    t = text.strip().lower()
    if t.startswith("in "):
        try:
            return time.time() + parse_duration(t[3:]).total_seconds()
        except ValueError:
            return None
    now = datetime.now(tz)
    m = re.fullmatch(r"(?:(today|tomorrow)|(\d{4})-(\d{1,2})-(\d{1,2})|(\d{1,2})[/.](\d{1,2})(?:[/.](\d{4}))?)?\s*(?:at\s*)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", t)
    if not m:
        return None
    word, y, mo, d, d2, mo2, y2, hh, mm, ampm = m.groups()
    hour, minute = int(hh), int(mm or 0)
    if ampm:
        hour = hour % 12 + (12 if ampm == "pm" else 0)
    try:
        if y:
            dt = datetime(int(y), int(mo), int(d), hour, minute, tzinfo=tz)
        elif d2:
            dt = datetime(int(y2 or now.year), int(mo2), int(d2), hour, minute, tzinfo=tz)
        else:
            dt = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if word == "tomorrow" or (not word and dt.timestamp() < time.time()):
                dt = datetime.fromtimestamp(dt.timestamp() + 86400, tz)
    except ValueError:
        return None
    return dt.timestamp()


class Engagement(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._act: Counter = Counter()
        self._act_voice: Counter = Counter()
        self.ticker.start()

    def cog_unload(self) -> None:
        self.ticker.cancel()

    async def _avatar(self, user: discord.abc.User) -> bytes | None:
        try:
            return await user.display_avatar.replace(size=256, format="png").read()
        except (discord.HTTPException, ValueError):
            return None

    # ---------- cards ----------

    @commands.command(name="rankcard", aliases=["rc", "levelcard"], description="Your level as an image card.")
    @has_tier(TIER_MEMBER)
    async def rankcard(self, ctx: commands.Context, member: FriendlyMember = None) -> None:
        from zeroai.storage.db import db as aidb
        from zeroai.tools.community.leveling import level_from_xp, total_xp_for, xp_for_next

        target = member or ctx.author
        ai = self.bot.get_cog("AI")
        if ai is not None:
            ai._ensure_db()
        row = await aidb.a_get_xp(ctx.guild.id, target.id)
        if not row:
            await ctx.send(f"{target.display_name} has no XP yet. (Is the level system on? `{ctx.clean_prefix}levelsystem`)")
            return
        xp = int(row["xp"])
        lvl = level_from_xp(xp)
        color = target.colour.to_rgb() if target.colour.value else (88, 101, 242)
        from utils.cards import rank_card

        img = await _run(rank_card, target.display_name, await self._avatar(target), lvl, xp - total_xp_for(lvl), xp_for_next(lvl),
                         int(row["rank"]), xp, color)
        await ctx.send(file=discord.File(img, "rank.png"))

    @commands.command(name="welcomecard", description="Adds an image card to the welcome message.",
                      extras={"usage": "welcomecard on|off", "example": "welcomecard on"})
    @has_tier(TIER_ADMIN)
    async def welcomecard(self, ctx: commands.Context, state: str) -> None:
        on = state.lower() in {"on", "yes", "enable", "true"}
        await _run(fdb.kv_set, ctx.guild.id, "welcomecard", True if on else None)
        await ctx.send(f"✅ Welcome cards are **{'on' if on else 'off'}**." + (
            f" They're added to the welcome message (set it with `{ctx.clean_prefix}welcome #channel`)." if on else ""))

    async def welcome_file(self, member: discord.Member) -> discord.File | None:
        """Called by main.on_member_join: the card to attach, or None."""
        if not await _run(fdb.kv_get, member.guild.id, "welcomecard", None):
            return None
        try:
            from utils.cards import welcome_card

            img = await _run(welcome_card, member.display_name, await self._avatar(member), member.guild.name,
                             member.guild.member_count or 0)
            return discord.File(img, "welcome.png")
        except Exception:  # noqa: BLE001 - a card problem must never block the welcome
            log.exception("welcome card failed")
            return None

    # ---------- voice XP & activity ----------

    @commands.command(name="voicexp", description="XP for time spent talking in voice (not alone, not deafened).",
                      extras={"usage": "voicexp on|off [xp per minute]", "example": "voicexp on 8"})
    @has_tier(TIER_ADMIN)
    async def voicexp(self, ctx: commands.Context, state: str, xp: int = 5) -> None:
        on = state.lower() in {"on", "yes", "enable", "true"}
        await _run(fdb.kv_set, ctx.guild.id, "voicexp", {"xp": max(1, min(xp, 50))} if on else None)
        await ctx.send(f"✅ Voice XP is **{'on' if on else 'off'}**" + (f" ({max(1, min(xp, 50))} XP per minute)." if on else ".") +
                       ("" if not on else "\nℹ️ It needs the level system on too."))

    @commands.Cog.listener("on_message")
    async def _track(self, message: discord.Message) -> None:
        if message.guild and not message.author.bot:
            self._act[(message.guild.id, message.author.id)] += 1

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        await _run(fdb.bump_guild, member.guild.id, joins=1)

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member) -> None:
        await _run(fdb.bump_guild, member.guild.id, leaves=1)

    async def _voice_tick(self) -> None:
        from zeroai.storage.db import db as aidb
        from zeroai.tools.community.leveling import _config, apply_level_up

        vx = dict(await _run(fdb.kv_guilds, "voicexp"))
        for guild in self.bot.guilds:
            talkers = []
            for vc in guild.voice_channels + list(guild.stage_channels):
                humans = [m for m in vc.members if not m.bot]
                if len(humans) < 2 or vc == guild.afk_channel:
                    continue
                talkers += [(m, vc) for m in humans if m.voice and not (m.voice.self_deaf or m.voice.deaf)]
            if not talkers:
                continue
            for m, _ in talkers:
                self._act_voice[(guild.id, m.id)] += 1
            cfg = vx.get(guild.id)
            lvl_cfg = await _config(guild.id) if cfg else {}
            if not cfg or not lvl_cfg.get("enabled"):
                continue
            no_xp = set(lvl_cfg.get("ignore_roles") or [])
            for m, vc in talkers:
                if any(str(r.id) in no_xp for r in m.roles):
                    continue
                row = await aidb.a_get_xp(guild.id, m.id)
                xp, level = (int(row["xp"]), int(row["level"])) if row else (0, 0)
                await aidb.a_set_xp(guild.id, m.id, xp + int(cfg["xp"]), level)
                await apply_level_up(guild, m, {"xp": xp + int(cfg["xp"]), "level": level}, lvl_cfg, vc)

    def _flush(self, msgs: Counter, voice: Counter) -> None:
        day = fdb.today()
        with fdb.tx() as conn:
            for (g, u) in set(msgs) | set(voice):
                conn.execute("INSERT INTO zx_activity (guild_id, user_id, day, messages, voice_min) VALUES (?, ?, ?, ?, ?) "
                             "ON CONFLICT(guild_id, user_id, day) DO UPDATE SET messages = messages + excluded.messages, "
                             "voice_min = voice_min + excluded.voice_min", (g, u, day, msgs[(g, u)], voice[(g, u)]))
            per_guild = Counter()
            for (g, _), n in msgs.items():
                per_guild[g] += n
            for g, n in per_guild.items():
                conn.execute("INSERT INTO zx_guild_daily (guild_id, day, messages) VALUES (?, ?, ?) ON CONFLICT(guild_id, day) "
                             "DO UPDATE SET messages = messages + excluded.messages", (g, day, n))

    @commands.command(name="top", aliases=["topweek", "activity"], description="Most active members this week, month or all time.",
                      extras={"usage": "top [week|month|all] [messages|voice]", "example": "top month voice"})
    @has_tier(TIER_MEMBER)
    async def top(self, ctx: commands.Context, period: str = "week", kind: str = "messages") -> None:
        days = {"day": 1, "today": 1, "week": 7, "weekly": 7, "month": 30, "monthly": 30, "all": None, "alltime": None}
        if period.lower() in {"messages", "voice"}:
            period, kind = "week", period
        if period.lower() not in days:
            await ctx.send("❌ Use `week`, `month` or `all`.")
            return
        col = "voice_min" if kind.lower().startswith("voice") else "messages"
        rows = await _run(fdb.top_activity, ctx.guild.id, days[period.lower()], col)
        unit = "min in voice" if col == "voice_min" else "messages"
        medals = ["🥇", "🥈", "🥉"]
        lines = [f"{medals[i] if i < 3 else f'`{i + 1}.`'} <@{r['user_id']}> — **{int(r['total']):,}** {unit}" for i, r in enumerate(rows)]
        await ctx.send(embed=discord.Embed(title=f"🏆 Top members — {period.lower()}", colour=discord.Colour.gold(),
                                           description="\n".join(lines) or "No activity recorded yet (tracking started when this feature was added)."))

    @commands.command(name="serverstats", aliases=["growth", "stats7"], description="Joins, leaves and messages over the last 7 days.")
    @has_tier(TIER_MEMBER)
    async def serverstats(self, ctx: commands.Context) -> None:
        rows = await _run(fdb.q, "SELECT day, joins, leaves, messages FROM zx_guild_daily WHERE guild_id = ? AND day > ? ORDER BY day",
                          (ctx.guild.id, fdb.since_day(7)))
        g = ctx.guild
        humans = sum(1 for m in g.members if not m.bot) if g.members else None
        e = discord.Embed(title=f"📈 {g.name} — last 7 days", colour=discord.Colour.blurple())
        e.add_field(name="Members", value=f"{g.member_count:,}" + (f" ({humans:,} humans)" if humans is not None else ""))
        e.add_field(name="Joins / leaves", value=f"+{sum(r['joins'] for r in rows)} / −{sum(r['leaves'] for r in rows)}")
        e.add_field(name="Messages", value=f"{sum(r['messages'] for r in rows):,}")
        e.add_field(name="Channels", value=f"{len(g.text_channels)} text · {len(g.voice_channels)} voice")
        e.add_field(name="Roles", value=str(len(g.roles) - 1))
        e.add_field(name="Boosts", value=f"{g.premium_subscription_count} (level {g.premium_tier})")
        if rows:
            peak = max(rows, key=lambda r: r["messages"])
            chart = "\n".join(f"`{r['day'][5:]}` {'█' * max(1, int(12 * r['messages'] / max(1, peak['messages'])))} {r['messages']}" for r in rows)
            e.add_field(name="Messages per day", value=chart[:1024], inline=False)
        await ctx.send(embed=e)

    # ---------- profiles ----------

    @commands.command(name="profile", aliases=["card", "me"], description="A member's profile: bio, rep, level, coins, pet.")
    @has_tier(TIER_MEMBER)
    async def profile(self, ctx: commands.Context, member: FriendlyMember = None) -> None:
        from zeroai.storage.db import db as aidb
        from zeroai.tools.community.leveling import level_from_xp

        t = member or ctx.author
        g = ctx.guild.id
        prof = await _run(fdb.one, "SELECT bio, rep FROM zx_profiles WHERE guild_id = ? AND user_id = ?", (g, t.id)) or {"bio": None, "rep": 0}
        acc = await _run(eco.account, g, t.id)
        ai = self.bot.get_cog("AI")
        if ai is not None:
            ai._ensure_db()
        xp = await aidb.a_get_xp(g, t.id)
        pet = await _run(fdb.one, "SELECT kind, name, level FROM zx_pets WHERE guild_id = ? AND user_id = ?", (g, t.id))
        tz = await _run(fdb.one, "SELECT tz FROM zx_user_tz WHERE user_id = ?", (t.id,))
        e = discord.Embed(title=t.display_name, description=truncate(prof["bio"] or f"_No bio yet. `{ctx.clean_prefix}bio text`_", 400),
                          colour=t.colour if t.colour.value else discord.Colour.blurple())
        e.set_thumbnail(url=t.display_avatar.url)
        e.add_field(name="⭐ Rep", value=str(prof["rep"]))
        e.add_field(name="📈 Level", value=f"{level_from_xp(int(xp['xp']))} (#{xp['rank']})" if xp else "—")
        e.add_field(name="🪙 Coins", value=f"{acc['wallet'] + acc['bank']:,}")
        if pet:
            from cogs.economy_plus import PETS

            e.add_field(name="🐾 Pet", value=f"{PETS[pet['kind']][0]} {pet['name']} (lvl {pet['level']})")
        if tz:
            e.add_field(name="🕒 Local time", value=datetime.now(ZoneInfo(tz["tz"])).strftime("%H:%M") + f" ({tz['tz']})")
        if t.joined_at:
            e.add_field(name="📅 Joined", value=f"<t:{int(t.joined_at.timestamp())}:D>")
        await ctx.send(embed=e)

    @commands.command(name="bio", description="Sets the bio on your profile.", extras={"usage": "bio text | clear", "example": "bio I love pizza"})
    @has_tier(TIER_MEMBER)
    async def bio(self, ctx: commands.Context, *, text: str) -> None:
        val = None if text.lower() in {"clear", "off", "none", "remove"} else text[:300]
        await _run(fdb.x, "INSERT INTO zx_profiles (guild_id, user_id, bio) VALUES (?, ?, ?) ON CONFLICT(guild_id, user_id) DO UPDATE SET bio = excluded.bio",
                   (ctx.guild.id, ctx.author.id, val))
        await ctx.send("✅ Bio " + ("cleared." if val is None else "saved."))

    @commands.command(name="rep", aliases=["reputation", "thanks"], description="Give someone a reputation point (once a day).")
    @has_tier(TIER_MEMBER)
    async def rep(self, ctx: commands.Context, member: FriendlyMember) -> None:
        if member.bot or member.id == ctx.author.id:
            await ctx.send("❌ You can't rep yourself or a bot.")
            return
        g, now = ctx.guild.id, time.time()

        def give() -> tuple[float, int]:
            with fdb.tx() as conn:
                me = conn.execute("SELECT last_rep FROM zx_profiles WHERE guild_id = ? AND user_id = ?", (g, ctx.author.id)).fetchone()
                left = (me["last_rep"] + 86400 - now) if me else 0
                if left > 0:
                    return left, 0
                conn.execute("INSERT INTO zx_profiles (guild_id, user_id, last_rep) VALUES (?, ?, ?) ON CONFLICT(guild_id, user_id) "
                             "DO UPDATE SET last_rep = excluded.last_rep", (g, ctx.author.id, now))
                conn.execute("INSERT INTO zx_profiles (guild_id, user_id, rep) VALUES (?, ?, 1) ON CONFLICT(guild_id, user_id) "
                             "DO UPDATE SET rep = rep + 1", (g, member.id))
                return 0, conn.execute("SELECT rep FROM zx_profiles WHERE guild_id = ? AND user_id = ?", (g, member.id)).fetchone()["rep"]

        left, total = await _run(give)
        if left:
            await ctx.send(f"⏳ You can give rep again <t:{int(now + left)}:R>.")
            return
        await ctx.send(f"⭐ {ctx.author.mention} gave {member.mention} a rep point! They have **{total}**.",
                       allowed_mentions=discord.AllowedMentions(users=[member]))

    # ---------- timezones ----------

    @commands.group(name="timezone", aliases=["tz"], invoke_without_command=True, description="Save your timezone so events and profiles show your time.",
                    extras={"usage": "timezone set Europe/Rome | UTC+2 · timezone remove", "example": "timezone set Europe/Rome"})
    @has_tier(TIER_MEMBER)
    async def timezone_cmd(self, ctx: commands.Context) -> None:
        row = await _run(fdb.one, "SELECT tz FROM zx_user_tz WHERE user_id = ?", (ctx.author.id,))
        await ctx.send(f"🕒 Your timezone: **{row['tz']}**." if row else f"No timezone saved. `{ctx.clean_prefix}timezone set Europe/Rome` (or `UTC+2`, `Tokyo`).")

    @timezone_cmd.command(name="set")
    async def tz_set(self, ctx: commands.Context, *, zone: str) -> None:
        tz = await _run(parse_tz, zone)
        if tz is None:
            await ctx.send("❌ Unknown timezone. Try `Europe/Rome`, `America/New_York`, `Tokyo` or `UTC+2`.")
            return
        await _run(fdb.x, "INSERT OR REPLACE INTO zx_user_tz (user_id, tz) VALUES (?, ?)", (ctx.author.id, tz.key))
        await ctx.send(f"✅ Saved **{tz.key}** — it's {datetime.now(tz).strftime('%H:%M')} there.")

    @timezone_cmd.command(name="remove")
    async def tz_remove(self, ctx: commands.Context) -> None:
        await _run(fdb.x, "DELETE FROM zx_user_tz WHERE user_id = ?", (ctx.author.id,))
        await ctx.send("✅ Timezone removed.")

    @commands.command(name="time", aliases=["localtime"], description="A member's local time (if they saved a timezone).")
    @has_tier(TIER_MEMBER)
    async def time_cmd(self, ctx: commands.Context, member: FriendlyMember = None) -> None:
        t = member or ctx.author
        row = await _run(fdb.one, "SELECT tz FROM zx_user_tz WHERE user_id = ?", (t.id,))
        if not row:
            await ctx.send(f"{t.display_name} hasn't saved a timezone (`{ctx.clean_prefix}timezone set ...`).")
            return
        now = datetime.now(ZoneInfo(row["tz"]))
        await ctx.send(f"🕒 It's **{now.strftime('%H:%M')}** ({now.strftime('%a %d %b')}) for {t.display_name} · {row['tz']}")

    async def _user_tz(self, user_id: int) -> ZoneInfo:
        row = await _run(fdb.one, "SELECT tz FROM zx_user_tz WHERE user_id = ?", (user_id,))
        return ZoneInfo(row["tz"]) if row else ZoneInfo("UTC")

    # ---------- events ----------

    @commands.group(name="rsvp", aliases=["events"], invoke_without_command=True, description="Events with RSVP buttons and a reminder.",
                    extras={"usage": "rsvp create Title | when | [description] · rsvp cancel id · events",
                            "example": "rsvp create Movie night | tomorrow 21:00 | We watch Dune"})
    @has_tier(TIER_MEMBER)
    async def event(self, ctx: commands.Context) -> None:
        rows = await _run(fdb.q, "SELECT * FROM zx_events WHERE guild_id = ? AND start > ? ORDER BY start LIMIT 15", (ctx.guild.id, time.time() - 3600))
        lines = [f"`#{r['id']}` **{truncate(r['title'], 60)}** — <t:{int(r['start'])}:F> (<t:{int(r['start'])}:R>) · "
                 f"✅ {sum(1 for v in json.loads(r['rsvps']).values() if v == 'go')}" for r in rows]
        await ctx.send(embed=discord.Embed(title="📅 Upcoming events", colour=discord.Colour.purple(), description="\n".join(lines) or
                                           f"None. Create one: `{ctx.clean_prefix}rsvp create Movie night | tomorrow 21:00 | description`"))

    @event.command(name="create", aliases=["new", "add"])
    @has_tier(TIER_ADMIN)
    async def event_create(self, ctx: commands.Context, *, spec: str) -> None:
        parts = [p.strip() for p in spec.split("|")]
        if len(parts) < 2:
            await ctx.send("❌ Use `rsvp create Title | when | description`. When: `tomorrow 21:00`, `2026-12-24 18:00`, `in 3h`.")
            return
        tz = await self._user_tz(ctx.author.id)
        start = parse_when(parts[1], tz)
        if start is None or start < time.time() or start > time.time() + 366 * 86400:
            await ctx.send(f"❌ I couldn't read that time (or it's in the past). Times use **{tz.key}** — change with `{ctx.clean_prefix}timezone set`.")
            return
        eid = await _run(fdb.x, "INSERT INTO zx_events (guild_id, channel_id, title, description, start, creator_id) VALUES (?, ?, ?, ?, ?, ?)",
                         (ctx.guild.id, ctx.channel.id, parts[0][:100], (parts[2] if len(parts) > 2 else "")[:1500], start, ctx.author.id))
        row = await _run(fdb.one, "SELECT * FROM zx_events WHERE id = ?", (eid,))
        msg = await ctx.send(embed=self._event_embed(row), view=self._event_view(eid))
        await _run(fdb.x, "UPDATE zx_events SET message_id = ? WHERE id = ?", (msg.id, eid))
        try:
            await ctx.message.delete()
        except discord.HTTPException:
            pass

    @event.command(name="cancel", aliases=["delete", "remove"])
    @has_tier(TIER_MEMBER)
    async def event_cancel(self, ctx: commands.Context, event_id: int) -> None:
        row = await _run(fdb.one, "SELECT * FROM zx_events WHERE id = ? AND guild_id = ?", (event_id, ctx.guild.id))
        if not row or (row["creator_id"] != ctx.author.id and get_user_tier(ctx.author) < TIER_ADMIN):
            await ctx.send("❌ No such event (or it isn't yours).")
            return
        await _run(fdb.x, "DELETE FROM zx_events WHERE id = ?", (event_id,))
        ch = ctx.guild.get_channel(row["channel_id"])
        if ch and row["message_id"]:
            try:
                m = await ch.fetch_message(row["message_id"])
                await m.edit(content="~~This event was cancelled.~~", view=None)
            except discord.HTTPException:
                pass
        await ctx.send(f"✅ Event **{row['title']}** cancelled.")

    def _event_embed(self, row: dict) -> discord.Embed:
        rsvps = json.loads(row["rsvps"])
        e = discord.Embed(title=f"📅 {row['title']}", description=row["description"] or None, colour=discord.Colour.purple())
        e.add_field(name="When", value=f"<t:{int(row['start'])}:F>\n<t:{int(row['start'])}:R>", inline=False)
        for key, (emoji, label) in RSVP.items():
            ids = [u for u, v in rsvps.items() if v == key]
            e.add_field(name=f"{emoji} {label} ({len(ids)})", value=" ".join(f"<@{u}>" for u in ids[:15]) + (" …" if len(ids) > 15 else "") or "—")
        e.set_footer(text=f"Event #{row['id']} · times show in your own timezone · going members get pinged 15 min before")
        return e

    def _event_view(self, eid: int) -> discord.ui.View:
        v = discord.ui.View(timeout=None)
        for key, (emoji, label) in RSVP.items():
            v.add_item(discord.ui.Button(label=label, emoji=emoji, custom_id=f"zxev:{eid}:{key}",
                                         style=discord.ButtonStyle.success if key == "go" else discord.ButtonStyle.secondary))
        return v

    async def _rsvp(self, interaction: discord.Interaction, eid: int, choice: str) -> None:
        def set_choice() -> dict | None:
            with fdb.tx() as conn:
                row = conn.execute("SELECT * FROM zx_events WHERE id = ?", (eid,)).fetchone()
                if not row or row["start"] < time.time():
                    return None
                rsvps = json.loads(row["rsvps"])
                uid = str(interaction.user.id)
                if rsvps.get(uid) == choice:
                    rsvps.pop(uid)
                else:
                    rsvps[uid] = choice
                row["rsvps"] = json.dumps(rsvps)
                conn.execute("UPDATE zx_events SET rsvps = ? WHERE id = ?", (row["rsvps"], eid))
                return row

        row = await _run(set_choice)
        if row is None:
            await interaction.response.send_message("This event already started or was cancelled.", ephemeral=True)
            return
        await interaction.response.edit_message(embed=self._event_embed(row))

    # ---------- button giveaways ----------

    @commands.command(name="gstart", aliases=["gcreate"], description="Button giveaway with optional required role and bonus-entry role.",
                      extras={"usage": "gstart 1h 2 prize [| need @role] [| bonus @role]", "example": "gstart 1d 1 Nitro | need @Level 10 | bonus @Booster"})
    @has_tier(TIER_ADMIN)
    async def gstart(self, ctx: commands.Context, duration: str, winners: int, *, spec: str) -> None:
        try:
            delta = parse_duration(duration)
        except ValueError as exc:
            await ctx.send(f"❌ {exc}")
            return
        if not 60 <= delta.total_seconds() <= 60 * 86400 or not 1 <= winners <= 20:
            await ctx.send("❌ Duration 1 minute to 60 days, 1-20 winners.")
            return
        parts = [p.strip() for p in spec.split("|")]
        prize, req, bonus = parts[0][:200], None, None
        for p in parts[1:]:
            word, _, rest = p.partition(" ")
            try:
                role = await FriendlyRole().convert(ctx, rest.strip())
            except commands.BadArgument:
                await ctx.send(f"❌ I couldn't find the role `{rest.strip()}`.")
                return
            if word.lower() in {"need", "req", "require", "role"}:
                req = role
            elif word.lower() in {"bonus", "extra", "double"}:
                bonus = role
        ends = time.time() + delta.total_seconds()
        gid = await _run(fdb.x, "INSERT INTO zx_giveaways (guild_id, channel_id, prize, winners, ends, req_role, bonus_role, host_id) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (ctx.guild.id, ctx.channel.id, prize, winners, ends,
                                                            req.id if req else None, bonus.id if bonus else None, ctx.author.id))
        row = await _run(fdb.one, "SELECT * FROM zx_giveaways WHERE id = ?", (gid,))
        msg = await ctx.send(embed=self._gw_embed(row), view=self._gw_view(gid))
        await _run(fdb.x, "UPDATE zx_giveaways SET message_id = ? WHERE id = ?", (msg.id, gid))

    def _gw_embed(self, row: dict) -> discord.Embed:
        n = len(json.loads(row["entrants"]))
        lines = [f"Ends <t:{int(row['ends'])}:R> (<t:{int(row['ends'])}:f>)", f"Winners: **{row['winners']}** · Entries: **{n}**",
                 f"Hosted by <@{row['host_id']}>"]
        if row["req_role"]:
            lines.append(f"🔒 Must have <@&{row['req_role']}>")
        if row["bonus_role"]:
            lines.append(f"✨ <@&{row['bonus_role']}> gets 2 entries")
        if row["ended"]:
            w = json.loads(row["winner_ids"])
            lines[0] = "**Ended** — winners: " + (", ".join(f"<@{u}>" for u in w) or "nobody entered")
        return discord.Embed(title=f"🎉 {row['prize']}", description="\n".join(lines),
                             colour=discord.Colour.dark_grey() if row["ended"] else discord.Colour.magenta()).set_footer(text=f"Giveaway #{row['id']}")

    def _gw_view(self, gid: int) -> discord.ui.View:
        v = discord.ui.View(timeout=None)
        v.add_item(discord.ui.Button(label="Enter", emoji="🎉", style=discord.ButtonStyle.primary, custom_id=f"zxgw:{gid}"))
        return v

    async def _gw_click(self, interaction: discord.Interaction, gid: int) -> None:
        member = interaction.user

        def toggle() -> tuple[str, dict | None]:
            with fdb.tx() as conn:
                row = conn.execute("SELECT * FROM zx_giveaways WHERE id = ?", (gid,)).fetchone()
                if not row or row["ended"]:
                    return "This giveaway has ended.", None
                if row["req_role"] and not any(r.id == row["req_role"] for r in getattr(member, "roles", [])):
                    return f"You need the <@&{row['req_role']}> role to enter.", None
                ent = json.loads(row["entrants"])
                if member.id in ent:
                    ent.remove(member.id)
                    msg = "You left the giveaway."
                else:
                    ent.append(member.id)
                    msg = "🎉 You're in! Press again to leave."
                row["entrants"] = json.dumps(ent)
                conn.execute("UPDATE zx_giveaways SET entrants = ? WHERE id = ?", (row["entrants"], gid))
                return msg, row

        msg, row = await _run(toggle)
        if row is None:
            await interaction.response.send_message(msg, ephemeral=True)
            return
        await interaction.response.send_message(msg, ephemeral=True)
        try:
            await interaction.message.edit(embed=self._gw_embed(row))
        except discord.HTTPException:
            pass

    def _pick(self, guild: discord.Guild, row: dict, count: int, exclude: set[int] = frozenset()) -> list[int]:
        pool = []
        for uid in json.loads(row["entrants"]):
            m = guild.get_member(uid)
            if m is None or uid in exclude or (row["req_role"] and not any(r.id == row["req_role"] for r in m.roles)):
                continue
            pool += [uid] * (2 if row["bonus_role"] and any(r.id == row["bonus_role"] for r in m.roles) else 1)
        winners: list[int] = []
        while pool and len(winners) < count:
            w = random.choice(pool)
            winners.append(w)
            pool = [u for u in pool if u != w]
        return winners

    async def _gw_end(self, row: dict) -> str:
        guild = self.bot.get_guild(row["guild_id"])
        if guild is None:
            return "server not found"
        winners = self._pick(guild, row, row["winners"])
        await _run(fdb.x, "UPDATE zx_giveaways SET ended = 1, winner_ids = ? WHERE id = ?", (json.dumps(winners), row["id"]))
        row = {**row, "ended": 1, "winner_ids": json.dumps(winners)}
        ch = guild.get_channel(row["channel_id"])
        if ch is not None:
            try:
                if row["message_id"]:
                    m = await ch.fetch_message(row["message_id"])
                    await m.edit(embed=self._gw_embed(row), view=None)
                text = (f"🎉 Congratulations {', '.join(f'<@{u}>' for u in winners)}! You won **{row['prize']}**." if winners
                        else f"😶 Nobody valid entered the giveaway for **{row['prize']}**.")
                await ch.send(text)
            except discord.HTTPException:
                pass
        return "ended"

    @commands.command(name="gend", description="Ends a button giveaway now.", extras={"usage": "gend id", "example": "gend 4"})
    @has_tier(TIER_ADMIN)
    async def gend(self, ctx: commands.Context, giveaway_id: int) -> None:
        row = await _run(fdb.one, "SELECT * FROM zx_giveaways WHERE id = ? AND guild_id = ? AND ended = 0", (giveaway_id, ctx.guild.id))
        if not row:
            await ctx.send("❌ No running giveaway with that number.")
            return
        await self._gw_end(row)

    @commands.command(name="greroll", description="Picks new winner(s) for an ended button giveaway.", extras={"usage": "greroll id [count]", "example": "greroll 4"})
    @has_tier(TIER_ADMIN)
    async def greroll(self, ctx: commands.Context, giveaway_id: int, count: int = 1) -> None:
        row = await _run(fdb.one, "SELECT * FROM zx_giveaways WHERE id = ? AND guild_id = ? AND ended = 1", (giveaway_id, ctx.guild.id))
        if not row:
            await ctx.send("❌ No ended giveaway with that number.")
            return
        new = self._pick(ctx.guild, row, max(1, min(count, 20)), set(json.loads(row["winner_ids"])))
        if not new:
            await ctx.send("😶 No other valid entrants to pick.")
            return
        await _run(fdb.x, "UPDATE zx_giveaways SET winner_ids = ? WHERE id = ?", (json.dumps(json.loads(row["winner_ids"]) + new), giveaway_id))
        await ctx.send(f"🎉 New winner(s) for **{row['prize']}**: {', '.join(f'<@{u}>' for u in new)}!")

    @commands.command(name="glist", description="Running button giveaways.")
    @has_tier(TIER_MEMBER)
    async def glist(self, ctx: commands.Context) -> None:
        rows = await _run(fdb.q, "SELECT * FROM zx_giveaways WHERE guild_id = ? AND ended = 0 ORDER BY ends", (ctx.guild.id,))
        lines = [f"`#{r['id']}` **{truncate(r['prize'], 60)}** — ends <t:{int(r['ends'])}:R> in <#{r['channel_id']}>" for r in rows]
        await ctx.send("\n".join(lines) or "No running giveaways.")

    # ---------- loop & buttons ----------

    @tasks.loop(seconds=60)
    async def ticker(self) -> None:
        try:
            await self._voice_tick()
        except Exception:  # noqa: BLE001
            log.exception("voice tick failed")
        msgs, voice = self._act, self._act_voice
        self._act, self._act_voice = Counter(), Counter()
        if msgs or voice:
            await _run(self._flush, msgs, voice)
        now = time.time()
        for row in await _run(fdb.q, "SELECT * FROM zx_giveaways WHERE ended = 0 AND ends <= ?", (now,)):
            await self._gw_end(row)
        for row in await _run(fdb.q, "SELECT * FROM zx_events WHERE reminded = 0 AND start <= ? AND start > ?", (now + 900, now - 600)):
            await _run(fdb.x, "UPDATE zx_events SET reminded = 1 WHERE id = ?", (row["id"],))
            ch = self.bot.get_channel(row["channel_id"])
            going = [u for u, v in json.loads(row["rsvps"]).items() if v == "go"]
            if ch is not None:
                try:
                    await ch.send(f"⏰ **{row['title']}** starts <t:{int(row['start'])}:R>! " + " ".join(f"<@{u}>" for u in going[:50]),
                                  allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False))
                except discord.HTTPException:
                    pass

    @ticker.before_loop
    async def _before(self) -> None:
        await self.bot.wait_until_ready()

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction) -> None:
        if interaction.type != discord.InteractionType.component:
            return
        cid = str((interaction.data or {}).get("custom_id") or "")
        try:
            if cid.startswith("zxev:"):
                _, eid, choice = cid.split(":")
                if choice in RSVP:
                    await self._rsvp(interaction, int(eid), choice)
            elif cid.startswith("zxgw:"):
                await self._gw_click(interaction, int(cid.split(":")[1]))
        except (discord.HTTPException, ValueError):
            log.exception("engagement button %s failed", cid)


def setup(bot: commands.Bot) -> None:
    bot.add_cog(Engagement(bot))
