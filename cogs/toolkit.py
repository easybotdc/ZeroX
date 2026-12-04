"""Toolkit: ticket controls, an embed builder, unit & currency conversion, timers, server backups,
social notifications (YouTube, Twitch, Reddit, any RSS/Atom feed) and the bot language. No AI involved."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import os
import re
import time
import xml.etree.ElementTree as ET
from typing import Any
from urllib.parse import quote, urlparse

import aiohttp
import discord
from discord.ext import commands, tasks

from utils import feature_db as fdb
from utils.converters import FriendlyMember
from utils.helpers import parse_color, parse_duration, truncate
from utils.permissions import TIER_ADMIN, TIER_CONTROLLER, TIER_MEMBER, TIER_MOD, get_user_tier, has_tier

log = logging.getLogger("zerox.toolkit")
UA = {"User-Agent": "ZeroX/1.0 (Discord bot feed reader)"}
MAX_FEEDS = 15
LANGS = {"en": "English", "it": "Italiano"}

UNITS: dict[str, tuple[str, float]] = {}
for dim, table in {
    "length": {"mm": .001, "cm": .01, "m": 1, "km": 1000, "in": .0254, "ft": .3048, "yd": .9144, "mi": 1609.344, "nmi": 1852},
    "mass": {"mg": .001, "g": 1, "kg": 1000, "t": 1e6, "oz": 28.349523125, "lb": 453.59237, "st": 6350.29318},
    "volume": {"ml": .001, "cl": .01, "l": 1, "m3": 1000, "tsp": .00492892, "tbsp": .0147868, "floz": .0295735296, "cup": .2365882365,
               "pt": .473176473, "qt": .946352946, "gal": 3.785411784},
    "speed": {"mps": 1, "kmh": 1 / 3.6, "kph": 1 / 3.6, "mph": .44704, "knot": .514444, "kn": .514444},
    "time": {"ms": .001, "s": 1, "sec": 1, "min": 60, "h": 3600, "hr": 3600, "d": 86400, "day": 86400, "wk": 604800, "week": 604800,
             "yr": 31557600, "year": 31557600},
    "data": {"bit": .125, "byte": 1, "kb": 1e3, "mb": 1e6, "gb": 1e9, "tb": 1e12, "kib": 1024, "mib": 1024 ** 2, "gib": 1024 ** 3, "tib": 1024 ** 4},
    "area": {"m2": 1, "km2": 1e6, "ha": 1e4, "acre": 4046.8564224, "ft2": .09290304, "mi2": 2589988.110336},
}.items():
    for unit, factor in table.items():
        UNITS[unit] = (dim, factor)
ALIASES = {"meter": "m", "meters": "m", "metre": "m", "kilometers": "km", "kilometer": "km", "miles": "mi", "mile": "mi", "feet": "ft",
           "foot": "ft", "inch": "in", "inches": "in", "yards": "yd", "kilograms": "kg", "kilos": "kg", "grams": "g", "pounds": "lb",
           "lbs": "lb", "ounces": "oz", "liters": "l", "litres": "l", "gallons": "gal", "km/h": "kmh", "m/s": "mps", "hours": "h",
           "minutes": "min", "seconds": "s", "days": "d", "weeks": "wk", "years": "yr", "celsius": "c", "fahrenheit": "f", "kelvin": "k",
           "°c": "c", "°f": "f", "bytes": "byte", "bits": "bit"}


def convert_units(value: float, src: str, dst: str) -> float | None:
    a, b = ALIASES.get(src.lower(), src.lower()), ALIASES.get(dst.lower(), dst.lower())
    temps = {"c", "f", "k"}
    if a in temps and b in temps:
        c = value if a == "c" else (value - 32) * 5 / 9 if a == "f" else value - 273.15
        return c if b == "c" else c * 9 / 5 + 32 if b == "f" else c + 273.15
    if a in UNITS and b in UNITS and UNITS[a][0] == UNITS[b][0]:
        return value * UNITS[a][1] / UNITS[b][1]
    return None


def safe_url(url: str) -> bool:
    """Only public http(s) hosts — no localhost or private IPs (feeds are fetched from the bot's machine)."""
    try:
        p = urlparse(url)
    except ValueError:
        return False
    if p.scheme not in {"http", "https"} or not p.hostname:
        return False
    host = p.hostname.lower()
    if host in {"localhost"} or host.endswith((".local", ".internal", ".localhost")):
        return False
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_global
    except ValueError:
        return True


def parse_feed(text: str) -> list[dict[str, str]]:
    """RSS 2.0 or Atom → [{id, title, link}] newest first (as the feed lists them)."""
    root = ET.fromstring(text)
    out = []
    for el in root.iter():
        tag = el.tag.split("}")[-1]
        if tag not in {"item", "entry"}:
            continue
        get = {c.tag.split("}")[-1]: c for c in el}
        link = get.get("link")
        href = (link.get("href") or link.text or "").strip() if link is not None else ""
        ident = (get["guid"].text if "guid" in get else get["id"].text if "id" in get else href) or ""
        title = (get["title"].text if "title" in get else "") or ""
        if ident or href:
            out.append({"id": ident.strip() or href, "title": title.strip(), "link": href})
    return out


def backup_snapshot(guild: discord.Guild) -> dict[str, Any]:
    def ows(ch: discord.abc.GuildChannel) -> list[dict]:
        res = []
        for target, ow in ch.overwrites.items():
            if isinstance(target, discord.Role) and not target.managed:
                allow, deny = ow.pair()
                res.append({"role": "@everyone" if target.is_default() else target.name, "allow": allow.value, "deny": deny.value})
        return res

    roles = [{"name": r.name, "color": r.colour.value, "hoist": r.hoist, "mentionable": r.mentionable, "perms": r.permissions.value}
             for r in sorted(guild.roles, key=lambda r: r.position) if not r.is_default() and not r.managed]
    chans = []
    for ch in sorted(guild.channels, key=lambda c: (c.position, c.id)):
        kind = {discord.ChannelType.text: "text", discord.ChannelType.voice: "voice", discord.ChannelType.category: "category",
                discord.ChannelType.news: "text", discord.ChannelType.stage_voice: "stage", discord.ChannelType.forum: "forum"}.get(ch.type)
        if kind is None:
            continue
        chans.append({"name": ch.name, "type": kind, "category": ch.category.name if getattr(ch, "category", None) else None,
                      "topic": getattr(ch, "topic", None), "nsfw": getattr(ch, "nsfw", False), "slowmode": getattr(ch, "slowmode_delay", 0),
                      "user_limit": getattr(ch, "user_limit", 0), "overwrites": ows(ch)})
    return {"name": guild.name, "everyone_perms": guild.default_role.permissions.value, "roles": roles, "channels": chans,
            "created": time.time()}


class EmbedModal(discord.ui.Modal):
    def __init__(self, channel: discord.abc.Messageable) -> None:
        super().__init__(title="Embed builder")
        self.channel = channel
        self.add_item(discord.ui.InputText(label="Title", max_length=256, required=False))
        self.add_item(discord.ui.InputText(label="Text", style=discord.InputTextStyle.long, max_length=4000, required=False))
        self.add_item(discord.ui.InputText(label="Colour (hex or name)", max_length=20, required=False, placeholder="#5865F2"))
        self.add_item(discord.ui.InputText(label="Image URL", max_length=500, required=False))
        self.add_item(discord.ui.InputText(label="Footer", max_length=2048, required=False))

    async def callback(self, interaction: discord.Interaction) -> None:
        title, text, colour, image, footer = (c.value.strip() if c.value else "" for c in self.children)
        if not (title or text or image):
            await interaction.response.send_message("❌ Give at least a title, text or an image.", ephemeral=True)
            return
        try:
            col = parse_color(colour) if colour else discord.Colour.blurple()
        except (ValueError, TypeError):
            col = discord.Colour.blurple()
        e = discord.Embed(title=title or None, description=text or None, colour=col)
        if image.startswith(("http://", "https://")):
            e.set_image(url=image)
        if footer:
            e.set_footer(text=footer)
        try:
            await self.channel.send(embed=e)
        except discord.HTTPException as exc:
            await interaction.response.send_message(f"❌ Couldn't post it: {exc}", ephemeral=True)
            return
        await interaction.response.send_message("✅ Embed posted.", ephemeral=True)


class OpenBuilder(discord.ui.View):
    def __init__(self, author_id: int, channel: discord.abc.Messageable) -> None:
        super().__init__(timeout=300)
        self.author_id, self.channel = author_id, channel

    @discord.ui.button(label="Open embed builder", emoji="🧱", style=discord.ButtonStyle.primary)
    async def open(self, button: discord.ui.Button, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("This builder isn't yours.", ephemeral=True)
            return
        await interaction.response.send_modal(EmbedModal(self.channel))


class Toolkit(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._http: aiohttp.ClientSession | None = None
        self._twitch_token: tuple[str, float] | None = None
        self._timers: dict[int, list[asyncio.Task]] = {}
        self.feed_loop.start()

    def cog_unload(self) -> None:
        self.feed_loop.cancel()
        for tasks_ in self._timers.values():
            for t in tasks_:
                t.cancel()
        if self._http and not self._http.closed:
            asyncio.ensure_future(self._http.close())

    async def shutdown(self) -> None:
        if self._http and not self._http.closed:
            await self._http.close()

    async def http(self) -> aiohttp.ClientSession:
        if self._http is None or self._http.closed:
            self._http = aiohttp.ClientSession(headers=UA, timeout=aiohttp.ClientTimeout(total=15))
        return self._http

    async def fetch(self, url: str, *, as_json: bool = False, headers: dict | None = None) -> Any:
        if not safe_url(url):
            raise ValueError("that address isn't allowed")
        s = await self.http()
        host = (urlparse(url).hostname or "").lower()
        # EU visitors get a cookie-consent page instead of the channel; SOCS=CAI is YouTube's "reject all" choice
        cookies = {"SOCS": "CAI"} if host == "youtube.com" or host.endswith(".youtube.com") else None
        async with s.get(url, headers=headers, cookies=cookies) as r:
            if r.status >= 400:
                raise ValueError(f"the site answered HTTP {r.status}")
            if int(r.headers.get("Content-Length") or 0) > 3_000_000:
                raise ValueError("the response is too large")
            buf = bytearray()
            async for chunk in r.content.iter_chunked(65536):  # read() alone returns only the first chunk
                buf += chunk
                if len(buf) > 3_000_000:
                    raise ValueError("the response is too large")
            text = bytes(buf).decode(r.charset or "utf-8", errors="replace")
            return json.loads(text) if as_json else text

    # ---------- tickets ----------

    @commands.group(name="ticket", invoke_without_command=True, description="Ticket controls inside a ticket channel.",
                    extras={"usage": "ticket close|claim|add @user|remove @user|rename name", "example": "ticket add alex"})
    @has_tier(TIER_MEMBER)
    async def ticket(self, ctx: commands.Context) -> None:
        p = ctx.clean_prefix
        await ctx.send(f"🎫 `{p}ticket close` · `{p}ticket claim` · `{p}ticket add @user` · `{p}ticket remove @user` · `{p}ticket rename name`\n"
                       f"Set up the Open-ticket button with `{p}ticketpanel`.")

    async def _ticket_row(self, ctx: commands.Context, staff_only: bool) -> dict | None:
        from zeroai.storage.db import db as aidb

        ai = self.bot.get_cog("AI")
        if ai is not None:
            ai._ensure_db()
        row = await aidb.a_get_ticket_by_channel(ctx.guild.id, ctx.channel.id)
        if row is None:
            await ctx.send("❌ This isn't an open ticket channel.")
            return None
        is_staff = get_user_tier(ctx.author) >= TIER_MOD
        if staff_only and not is_staff or not (is_staff or int(row["opener_id"]) == ctx.author.id):
            await ctx.send("❌ Only staff" + ("" if staff_only else " or the ticket owner") + " can do that.")
            return None
        return row

    @ticket.command(name="close")
    async def ticket_close(self, ctx: commands.Context, *, reason: str = "") -> None:
        from zeroai.storage.db import db as aidb
        from zeroai.tools.community.tickets import _post_transcript

        row = await self._ticket_row(ctx, staff_only=False)
        if row is None:
            return
        await ctx.send("🔒 Closing in 5 seconds — a transcript goes to the mod log." + (f" Reason: {truncate(reason, 200)}" if reason else ""))
        await _post_transcript(ctx.guild, ctx.channel, int(row["id"]), row)
        await aidb.a_close_ticket(ctx.guild.id, int(row["id"]))
        opener = ctx.guild.get_member(int(row["opener_id"]))
        if opener and opener.id != ctx.author.id:
            try:
                await opener.send(f"🎫 Your ticket in **{ctx.guild.name}** was closed by {ctx.author.display_name}." + (f" Reason: {reason[:300]}" if reason else ""))
            except discord.HTTPException:
                pass
        await asyncio.sleep(5)
        try:
            await ctx.channel.delete(reason=f"Ticket closed by {ctx.author}")
        except discord.HTTPException:
            await ctx.send("❌ I couldn't delete this channel (missing Manage Channels?).")

    @ticket.command(name="claim")
    async def ticket_claim(self, ctx: commands.Context) -> None:
        if await self._ticket_row(ctx, staff_only=True) is None:
            return
        try:
            await ctx.channel.edit(topic=f"{ctx.channel.topic or ''} · claimed by {ctx.author}"[:1024])
        except discord.HTTPException:
            pass
        await ctx.send(f"🙋 {ctx.author.mention} claimed this ticket and will help you.")

    @ticket.command(name="add")
    async def ticket_add(self, ctx: commands.Context, member: FriendlyMember) -> None:
        if await self._ticket_row(ctx, staff_only=False) is None:
            return
        try:
            await ctx.channel.set_permissions(member, view_channel=True, send_messages=True, read_message_history=True, attach_files=True,
                                              reason=f"Added to ticket by {ctx.author}")
        except discord.HTTPException as exc:
            await ctx.send(f"❌ {exc}")
            return
        await ctx.send(f"➕ {member.mention} was added to the ticket.")

    @ticket.command(name="remove")
    async def ticket_remove(self, ctx: commands.Context, member: FriendlyMember) -> None:
        row = await self._ticket_row(ctx, staff_only=False)
        if row is None:
            return
        if member.id == int(row["opener_id"]):
            await ctx.send("❌ You can't remove the ticket owner — close the ticket instead.")
            return
        try:
            await ctx.channel.set_permissions(member, overwrite=None, reason=f"Removed from ticket by {ctx.author}")
        except discord.HTTPException as exc:
            await ctx.send(f"❌ {exc}")
            return
        await ctx.send(f"➖ {member.display_name} was removed from the ticket.")

    @ticket.command(name="rename")
    async def ticket_rename(self, ctx: commands.Context, *, name: str) -> None:
        if await self._ticket_row(ctx, staff_only=True) is None:
            return
        try:
            await ctx.channel.edit(name=name[:90])
        except discord.HTTPException as exc:
            await ctx.send(f"❌ {exc}")
            return
        await ctx.send(f"✏️ Renamed to **{ctx.channel.name}** (Discord allows 2 renames per 10 minutes).")

    # ---------- embed builder ----------

    @commands.command(name="embedbuilder", aliases=["buildembed", "eb"], description="Build an embed in a form and post it.",
                      extras={"usage": "embedbuilder [#channel]", "example": "embedbuilder #announcements"})
    @has_tier(TIER_ADMIN)
    async def embedbuilder(self, ctx: commands.Context, channel: discord.TextChannel = None) -> None:
        target = channel or ctx.channel
        if not target.permissions_for(ctx.author).send_messages:
            await ctx.send("❌ You can't post in that channel yourself.")
            return
        await ctx.send(f"Press the button to build the embed for {target.mention}.", view=OpenBuilder(ctx.author.id, target))

    # ---------- convert & timer ----------

    @commands.command(name="convert", aliases=["conv", "units"], description="Convert units (km→mi, c→f, kg→lb…) and currencies (usd→eur).",
                      extras={"usage": "convert amount from to", "example": "convert 100 usd eur"})
    @has_tier(TIER_MEMBER)
    async def convert(self, ctx: commands.Context, amount: str, src: str, dst: str = "", *, rest: str = "") -> None:
        if dst.lower() in {"to", "in"}:
            dst = rest.split()[0] if rest else ""
        try:
            value = float(amount.replace(",", "."))
        except ValueError:
            await ctx.send("❌ Start with a number: `convert 10 km mi`.")
            return
        if not dst:
            await ctx.send("❌ Say what to convert to: `convert 10 km mi`.")
            return
        res = convert_units(value, src, dst)
        if res is not None:
            await ctx.send(f"🔁 **{value:g} {src}** = **{res:,.4g} {dst}**")
            return
        a, b = src.upper(), dst.upper()
        if not (re.fullmatch(r"[A-Z]{3}", a) and re.fullmatch(r"[A-Z]{3}", b)):
            await ctx.send("❌ I don't know those units. Try km/mi, kg/lb, c/f, l/gal, mb/gb, or currency codes like usd/eur.")
            return
        data = None
        for url in (f"https://api.frankfurter.dev/v1/latest?amount={value}&from={a}&to={b}", f"https://api.frankfurter.app/latest?amount={value}&from={a}&to={b}"):
            try:
                data = await self.fetch(url, as_json=True)
                break
            except (ValueError, aiohttp.ClientError, asyncio.TimeoutError):
                continue
        rate = (data or {}).get("rates", {}).get(b)
        if rate is None:
            await ctx.send("❌ I couldn't get that exchange rate (unknown currency or the rates service is down).")
            return
        await ctx.send(f"💱 **{value:,.2f} {a}** = **{rate:,.2f} {b}** (ECB rate of {data.get('date', 'today')})")

    @commands.command(name="timer", description="A countdown that pings you when it ends (max 24h).",
                      extras={"usage": "timer 10m [label]", "example": "timer 25m study"})
    @has_tier(TIER_MEMBER)
    async def timer(self, ctx: commands.Context, duration: str, *, label: str = "Timer") -> None:
        try:
            secs = parse_duration(duration).total_seconds()
        except ValueError as exc:
            await ctx.send(f"❌ {exc}")
            return
        if not 5 <= secs <= 86400:
            await ctx.send("❌ Timers last 5 seconds to 24 hours (use `remind` for longer).")
            return
        mine = [t for t in self._timers.get(ctx.author.id, []) if not t.done()]
        if len(mine) >= 3:
            await ctx.send("❌ You already have 3 timers running.")
            return
        end = int(time.time() + secs)
        await ctx.send(f"⏱️ **{truncate(label, 80)}** ends <t:{end}:R>.")

        async def ring() -> None:
            await asyncio.sleep(secs)
            try:
                await ctx.send(f"⏰ {ctx.author.mention} your timer **{truncate(label, 80)}** is done!",
                               allowed_mentions=discord.AllowedMentions(users=[ctx.author]))
            except discord.HTTPException:
                pass

        mine.append(asyncio.create_task(ring()))
        self._timers[ctx.author.id] = mine

    # ---------- backups ----------

    @commands.group(name="backup", invoke_without_command=True, description="Save the server's roles, channels and permissions; restore what's missing.",
                    extras={"usage": "backup create [name] · list · info id · load id confirm · delete id", "example": "backup create before-revamp"})
    @has_tier(TIER_CONTROLLER)
    async def backup(self, ctx: commands.Context) -> None:
        await self.backup_list(ctx)

    @backup.command(name="create", aliases=["save"])
    async def backup_create(self, ctx: commands.Context, *, name: str = "") -> None:
        count = await asyncio.to_thread(fdb.one, "SELECT COUNT(*) AS n FROM zx_backups WHERE guild_id = ?", (ctx.guild.id,))
        if count and count["n"] >= 10:
            await ctx.send("❌ You have 10 backups already. Delete one first.")
            return
        snap = backup_snapshot(ctx.guild)
        bid = await asyncio.to_thread(fdb.x, "INSERT INTO zx_backups (guild_id, name, created, data) VALUES (?, ?, ?, ?)",
                                      (ctx.guild.id, (name or time.strftime("%Y-%m-%d %H:%M"))[:60], time.time(), json.dumps(snap)))
        await ctx.send(f"💾 Backup **#{bid}** saved: {len(snap['roles'])} roles, {len(snap['channels'])} channels with their permissions. "
                       "(Messages and members aren't included.)")

    @backup.command(name="list")
    async def backup_list(self, ctx: commands.Context) -> None:
        rows = await asyncio.to_thread(fdb.q, "SELECT id, name, created FROM zx_backups WHERE guild_id = ? ORDER BY id DESC", (ctx.guild.id,))
        p = ctx.clean_prefix
        lines = [f"`#{r['id']}` **{r['name']}** — <t:{int(r['created'])}:f>" for r in rows]
        await ctx.send(embed=discord.Embed(title="💾 Backups", colour=discord.Colour.blurple(), description="\n".join(lines) or
                                           f"None yet. `{p}backup create name`").set_footer(text=f"{p}backup load id confirm restores missing roles & channels"))

    async def _get_backup(self, ctx: commands.Context, bid: int) -> dict | None:
        row = await asyncio.to_thread(fdb.one, "SELECT * FROM zx_backups WHERE id = ? AND guild_id = ?", (bid, ctx.guild.id))
        if not row:
            await ctx.send("❌ No backup with that number.")
            return None
        return json.loads(row["data"]) | {"_name": row["name"]}

    @backup.command(name="info")
    async def backup_info(self, ctx: commands.Context, backup_id: int) -> None:
        data = await self._get_backup(ctx, backup_id)
        if data is None:
            return
        have_r = {r.name for r in ctx.guild.roles}
        have_c = {(c.name, c.category.name if getattr(c, "category", None) else None) for c in ctx.guild.channels}
        miss_r = [r["name"] for r in data["roles"] if r["name"] not in have_r]
        miss_c = [c["name"] for c in data["channels"] if (c["name"], c["category"]) not in have_c]
        await ctx.send(f"💾 **#{backup_id} {data['_name']}**: {len(data['roles'])} roles, {len(data['channels'])} channels.\n"
                       f"Missing now: **{len(miss_r)}** roles ({truncate(', '.join(miss_r), 300) or '—'}), "
                       f"**{len(miss_c)}** channels ({truncate(', '.join(miss_c), 300) or '—'}).")

    @backup.command(name="load", aliases=["restore"])
    async def backup_load(self, ctx: commands.Context, backup_id: int, confirm: str = "") -> None:
        data = await self._get_backup(ctx, backup_id)
        if data is None:
            return
        if confirm.lower() != "confirm":
            await ctx.send(f"⚠️ This re-creates roles and channels from backup #{backup_id} that are **missing** now (nothing is deleted or changed). "
                           f"Run `{ctx.clean_prefix}backup load {backup_id} confirm` to go.")
            return
        g, me = ctx.guild, ctx.guild.me
        if not (me.guild_permissions.manage_roles and me.guild_permissions.manage_channels):
            await ctx.send("❌ I need Manage Roles and Manage Channels.")
            return
        await ctx.send("⏳ Restoring… this can take a while because of Discord rate limits.")
        made_r = made_c = failed = 0
        roles = {r.name: r for r in g.roles}
        for r in data["roles"]:
            if r["name"] in roles:
                continue
            perms = discord.Permissions(r["perms"] & me.guild_permissions.value)  # never grant more than the bot has
            try:
                roles[r["name"]] = await g.create_role(name=r["name"], colour=discord.Colour(r["color"]), hoist=r["hoist"],
                                                       mentionable=r["mentionable"], permissions=perms, reason=f"Backup #{backup_id} restore")
                made_r += 1
            except discord.HTTPException:
                failed += 1
        roles["@everyone"] = g.default_role

        def overwrites(spec: list[dict]) -> dict:
            out = {}
            for o in spec:
                role = roles.get(o["role"])
                if role is not None:
                    out[role] = discord.PermissionOverwrite.from_pair(discord.Permissions(o["allow"]), discord.Permissions(o["deny"]))
            return out

        cats = {c.name: c for c in g.categories}
        existing = {(c.name, c.category.name if getattr(c, "category", None) else None) for c in g.channels}
        for c in [c for c in data["channels"] if c["type"] == "category"] + [c for c in data["channels"] if c["type"] != "category"]:
            if (c["name"], c["category"]) in existing:
                continue
            try:
                ow, cat = overwrites(c["overwrites"]), cats.get(c["category"]) if c["category"] else None
                if c["type"] == "category":
                    cats[c["name"]] = await g.create_category(c["name"], overwrites=ow, reason="Backup restore")
                elif c["type"] == "voice":
                    await g.create_voice_channel(c["name"], category=cat, overwrites=ow, user_limit=c.get("user_limit") or 0, reason="Backup restore")
                elif c["type"] == "stage":
                    await g.create_stage_channel(c["name"], category=cat, overwrites=ow, reason="Backup restore")
                elif c["type"] == "forum":
                    await g.create_forum_channel(c["name"], category=cat, overwrites=ow, reason="Backup restore")
                else:
                    await g.create_text_channel(c["name"], category=cat, overwrites=ow, topic=c.get("topic") or None,
                                                nsfw=bool(c.get("nsfw")), slowmode_delay=c.get("slowmode") or 0, reason="Backup restore")
                existing.add((c["name"], c["category"]))
                made_c += 1
            except discord.HTTPException:
                failed += 1
        await ctx.send(f"✅ Restore done: {made_r} roles and {made_c} channels created" + (f", {failed} failed." if failed else ".") +
                       " Role order may need a quick drag in Server Settings.")

    @backup.command(name="delete", aliases=["remove"])
    async def backup_delete(self, ctx: commands.Context, backup_id: int) -> None:
        await asyncio.to_thread(fdb.x, "DELETE FROM zx_backups WHERE id = ? AND guild_id = ?", (backup_id, ctx.guild.id))
        await ctx.send(f"🗑️ Backup #{backup_id} deleted (if it existed).")

    # ---------- social notifications ----------

    @commands.group(name="notify", aliases=["feeds", "social"], invoke_without_command=True,
                    description="Posts new YouTube videos, Twitch streams, Reddit posts or RSS items in a channel.",
                    extras={"usage": "notify youtube|twitch|reddit|rss <source> #channel [message] · notify list · notify remove id",
                            "example": "notify youtube @MrBeast #videos"})
    @has_tier(TIER_ADMIN)
    async def notify(self, ctx: commands.Context) -> None:
        await self.notify_list(ctx)

    @notify.command(name="list")
    async def notify_list(self, ctx: commands.Context) -> None:
        rows = await asyncio.to_thread(fdb.q, "SELECT * FROM zx_feeds WHERE guild_id = ? ORDER BY id", (ctx.guild.id,))
        p = ctx.clean_prefix
        icons = {"youtube": "▶️", "twitch": "🟣", "reddit": "🟠", "rss": "📰"}
        lines = [f"`#{r['id']}` {icons.get(r['kind'], '📰')} **{truncate(r['label'] or r['source'], 60)}** → <#{r['channel_id']}>" for r in rows]
        await ctx.send(embed=discord.Embed(title="📢 Notifications", colour=discord.Colour.blurple(), description="\n".join(lines) or "None yet.").set_footer(
            text=f"{p}notify youtube @handle #ch · {p}notify twitch name #ch · {p}notify reddit memes #ch · {p}notify rss url #ch · {p}notify remove id"))

    @notify.command(name="remove", aliases=["delete"])
    async def notify_remove(self, ctx: commands.Context, feed_id: int) -> None:
        await asyncio.to_thread(fdb.x, "DELETE FROM zx_feeds WHERE id = ? AND guild_id = ?", (feed_id, ctx.guild.id))
        await ctx.send(f"✅ Notification #{feed_id} removed (if it existed).")

    @notify.command(name="youtube", aliases=["yt"])
    async def notify_youtube(self, ctx: commands.Context, source: str, channel: discord.TextChannel, *, message: str = "") -> None:
        cid = re.search(r"(UC[\w-]{22})", source)
        label = source
        if not cid:
            handle = source.rstrip("/").split("/")[-1]
            handle = handle if handle.startswith("@") else "@" + handle
            try:
                page = await self.fetch(f"https://www.youtube.com/{quote(handle, safe='@')}")
                cid = (re.search(r'"externalId":"(UC[\w-]{22})"', page) or re.search(r'rel="canonical" href="https://www\.youtube\.com/channel/(UC[\w-]{22})"', page))
                label = handle
            except (ValueError, aiohttp.ClientError, asyncio.TimeoutError):
                cid = None
        if not cid:
            await ctx.send("❌ I couldn't find that YouTube channel. Use its @handle or channel link.")
            return
        await self._add_feed(ctx, "youtube", f"https://www.youtube.com/feeds/videos.xml?channel_id={cid.group(1)}", label, channel, message)

    @notify.command(name="reddit")
    async def notify_reddit(self, ctx: commands.Context, subreddit: str, channel: discord.TextChannel, *, message: str = "") -> None:
        sub = re.sub(r"^(?:https?://(?:www\.)?reddit\.com)?/?r/", "", subreddit).strip("/").split("/")[0]
        if not re.fullmatch(r"\w{2,21}", sub):
            await ctx.send("❌ That's not a subreddit name.")
            return
        await self._add_feed(ctx, "reddit", f"https://www.reddit.com/r/{sub}/new/.rss", f"r/{sub}", channel, message)

    @notify.command(name="rss", aliases=["feed", "atom"])
    async def notify_rss(self, ctx: commands.Context, url: str, channel: discord.TextChannel, *, message: str = "") -> None:
        url = url.strip("<>")
        if not safe_url(url):
            await ctx.send("❌ Give a public http(s) feed URL.")
            return
        await self._add_feed(ctx, "rss", url, urlparse(url).hostname, channel, message)

    @notify.command(name="twitch")
    async def notify_twitch(self, ctx: commands.Context, login: str, channel: discord.TextChannel, *, message: str = "") -> None:
        if not (os.getenv("TWITCH_CLIENT_ID") and os.getenv("TWITCH_CLIENT_SECRET")):
            await ctx.send("❌ Twitch alerts need `TWITCH_CLIENT_ID` and `TWITCH_CLIENT_SECRET` in the bot's .env (free at dev.twitch.tv/console).")
            return
        name = login.rstrip("/").split("/")[-1].lower()
        if not re.fullmatch(r"\w{3,25}", name):
            await ctx.send("❌ That's not a Twitch username.")
            return
        await self._add_feed(ctx, "twitch", name, name, channel, message)

    async def _add_feed(self, ctx: commands.Context, kind: str, source: str, label: str, channel: discord.TextChannel, message: str) -> None:
        n = await asyncio.to_thread(fdb.one, "SELECT COUNT(*) AS n FROM zx_feeds WHERE guild_id = ?", (ctx.guild.id,))
        if n and n["n"] >= MAX_FEEDS:
            await ctx.send(f"❌ Up to {MAX_FEEDS} notifications per server.")
            return
        if not channel.permissions_for(ctx.guild.me).send_messages:
            await ctx.send(f"❌ I can't send messages in {channel.mention}.")
            return
        try:  # check it works now, and remember what's already there so we only post new things
            items = await self._poll(kind, source)
        except (ValueError, ET.ParseError, aiohttp.ClientError, asyncio.TimeoutError, KeyError) as exc:
            await ctx.send(f"❌ I couldn't read that source: {exc}")
            return
        fid = await asyncio.to_thread(fdb.x, "INSERT INTO zx_feeds (guild_id, kind, source, label, channel_id, message, seen, primed) "
                                      "VALUES (?, ?, ?, ?, ?, ?, ?, 1)", (ctx.guild.id, kind, source, label, channel.id, message[:500] or None,
                                                                         json.dumps([i["id"] for i in items][:200])))
        await ctx.send(f"✅ Notification **#{fid}**: new {kind} posts from **{label}** go to {channel.mention} (checked every 5 minutes)."
                       + ("" if message else f"\nCustom text: `{ctx.clean_prefix}notify {kind} … #channel @Role new upload: {{title}} {{link}}`"))

    async def _twitch(self, login: str) -> list[dict[str, str]]:
        cid, secret = os.getenv("TWITCH_CLIENT_ID", ""), os.getenv("TWITCH_CLIENT_SECRET", "")
        s = await self.http()
        if not self._twitch_token or self._twitch_token[1] < time.time() + 60:
            async with s.post("https://id.twitch.tv/oauth2/token", params={"client_id": cid, "client_secret": secret,
                                                                          "grant_type": "client_credentials"}) as r:
                tok = await r.json()
            if "access_token" not in tok:
                raise ValueError("Twitch rejected the client id/secret")
            self._twitch_token = (tok["access_token"], time.time() + int(tok.get("expires_in", 3600)))
        async with s.get("https://api.twitch.tv/helix/streams", params={"user_login": login},
                         headers={"Client-ID": cid, "Authorization": f"Bearer {self._twitch_token[0]}"}) as r:
            data = await r.json()
        return [{"id": st["id"], "title": st.get("title") or "Live now", "link": f"https://twitch.tv/{login}"} for st in data.get("data", [])]

    async def _poll(self, kind: str, source: str) -> list[dict[str, str]]:
        if kind == "twitch":
            return await self._twitch(source)
        return parse_feed(await self.fetch(source))

    @tasks.loop(minutes=5)
    async def feed_loop(self) -> None:
        rows = await asyncio.to_thread(fdb.q, "SELECT * FROM zx_feeds ORDER BY id")
        for row in rows:
            ch = self.bot.get_channel(row["channel_id"])
            if ch is None:
                continue
            try:
                items = await self._poll(row["kind"], row["source"])
            except Exception as exc:  # noqa: BLE001 - one broken feed must not stop the others
                log.info("feed #%s failed: %s", row["id"], exc)
                continue
            seen = json.loads(row["seen"])
            new = [i for i in items if i["id"] not in seen][:3]
            for item in reversed(new):
                tmpl = row["message"] or ("🔴 **{name}** is live: {title}\n{link}" if row["kind"] == "twitch" else "📢 New from **{name}**: {title}\n{link}")
                text = tmpl.replace("{name}", row["label"] or "").replace("{title}", item["title"] or "").replace("{link}", item["link"] or "")
                try:
                    await ch.send(text[:2000], allowed_mentions=discord.AllowedMentions(roles=True, users=False, everyone=False))
                except discord.HTTPException:
                    break
            if items:
                merged = [i["id"] for i in items] + [s for s in seen if s not in {i["id"] for i in items}]
                await asyncio.to_thread(fdb.x, "UPDATE zx_feeds SET seen = ? WHERE id = ?", (json.dumps(merged[:200]), row["id"]))
            await asyncio.sleep(1)

    @feed_loop.before_loop
    async def _before_feeds(self) -> None:
        await self.bot.wait_until_ready()

    # ---------- language ----------

    @commands.command(name="language", aliases=["lang", "lingua"], description="Bot language for help and command descriptions (en / it).",
                      extras={"usage": "language en|it", "example": "language it"})
    @has_tier(TIER_ADMIN)
    async def language(self, ctx: commands.Context, code: str = "") -> None:
        code = code.lower()[:2]
        if code not in LANGS:
            cur = await asyncio.to_thread(fdb.kv_get, ctx.guild.id, "lang", "en")
            await ctx.send(f"🌐 Language: **{LANGS.get(cur, 'English')}**. Options: " + ", ".join(f"`{k}` {v}" for k, v in LANGS.items()))
            return
        await asyncio.to_thread(fdb.kv_set, ctx.guild.id, "lang", None if code == "en" else code)
        await ctx.send("✅ Lingua impostata su **Italiano** (help e descrizioni dei comandi)." if code == "it" else "✅ Language set to **English**.")


def setup(bot: commands.Bot) -> None:
    bot.add_cog(Toolkit(bot))
