"""Safety: temp-bans, per-member mod history, anti-nuke, captcha verification, ban appeals and
extra AutoMod filters (spam, mass mentions, caps, invites, links). No AI involved.

Buttons use fixed custom ids handled in on_interaction, so panels keep working after restarts."""

from __future__ import annotations

import asyncio
import io
import logging
import random
import re
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone

import discord
from discord.ext import commands, tasks

from cogs.moderation import log_mod_action
from database import get_db
from utils import feature_db as fdb
from utils.converters import FriendlyMember, FriendlyRole
from utils.helpers import format_duration, parse_duration, truncate
from utils.permissions import TIER_ADMIN, TIER_CONTROLLER, TIER_MOD, bot_can_moderate, get_user_tier, is_moderatable, has_tier

log = logging.getLogger("zerox.safety")
db = get_db()

INVITE_RE = re.compile(r"(?:discord(?:app)?\.com/invite|discord\.gg)/[\w-]+", re.I)
LINK_RE = re.compile(r"https?://([^\s/]+)", re.I)
DANGEROUS = ("administrator", "manage_guild", "manage_channels", "manage_roles", "ban_members", "kick_members", "manage_webhooks")
CAPTCHA_CHARS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
FILTER_DEFAULTS = {"spam": False, "mentions": 0, "caps": False, "invites": False, "links": False, "allow": []}


def _run(fn, *a, **k):
    return asyncio.to_thread(fn, *a, **k)


def captcha_image(code: str) -> io.BytesIO | None:
    """A noisy PNG of the code, or None if Pillow isn't installed."""
    try:
        from PIL import Image, ImageDraw, ImageFilter
    except ImportError:
        return None
    from utils.cards import font

    img = Image.new("RGB", (260, 90), (28, 30, 38))
    d = ImageDraw.Draw(img)
    for _ in range(9):
        d.line([(random.randint(0, 260), random.randint(0, 90)) for _ in range(2)], fill=tuple(random.randint(60, 140) for _ in range(3)), width=2)
    f = font(44, bold=True)
    for i, ch in enumerate(code):
        layer = Image.new("RGBA", (56, 70), (0, 0, 0, 0))
        ImageDraw.Draw(layer).text((8, 4), ch, font=f, fill=tuple(random.randint(170, 255) for _ in range(3)))
        layer = layer.rotate(random.randint(-28, 28), resample=Image.BICUBIC)
        img.paste(layer, (14 + i * 46, random.randint(4, 18)), layer)
    for _ in range(500):
        d.point((random.randint(0, 259), random.randint(0, 89)), fill=tuple(random.randint(80, 200) for _ in range(3)))
    buf = io.BytesIO()
    img.filter(ImageFilter.SMOOTH).save(buf, "PNG")
    buf.seek(0)
    return buf


class AppealModal(discord.ui.Modal):
    def __init__(self, cog: "Safety", guild_id: int) -> None:
        super().__init__(title="Ban appeal")
        self.cog, self.guild_id = cog, guild_id
        self.add_item(discord.ui.InputText(label="Why should you be unbanned?", style=discord.InputTextStyle.long, max_length=1500))

    async def callback(self, interaction: discord.Interaction) -> None:
        await self.cog.submit_appeal(interaction, self.guild_id, self.children[0].value or "")


class CaptchaModal(discord.ui.Modal):
    def __init__(self, cog: "Safety") -> None:
        super().__init__(title="Verification")
        self.cog = cog
        self.add_item(discord.ui.InputText(label="Type the code from the picture", min_length=4, max_length=10))

    async def callback(self, interaction: discord.Interaction) -> None:
        await self.cog.check_captcha(interaction, self.children[0].value or "")


class Safety(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._msgs: dict[tuple[int, int], deque] = defaultdict(lambda: deque(maxlen=12))
        self._nuke: dict[tuple[int, int], deque] = defaultdict(lambda: deque(maxlen=20))
        self._punished: dict[tuple[int, int], float] = {}
        self._captcha: dict[tuple[int, int], tuple[str, float, int]] = {}
        self.tempban_loop.start()

    def cog_unload(self) -> None:
        self.tempban_loop.cancel()

    # ---------- temp-bans ----------

    @commands.command(name="tempban", aliases=["tban"], description="Bans a member for a while, then unbans them automatically.",
                      extras={"usage": "tempban @user 7d [reason]", "example": "tempban alex 3d raiding"})
    @has_tier(TIER_ADMIN)
    async def tempban(self, ctx: commands.Context, member: FriendlyMember, duration: str, *, reason: str = "No reason provided") -> None:
        try:
            delta = parse_duration(duration)
        except ValueError as exc:
            await ctx.send(f"❌ {exc}")
            return
        if not timedelta(minutes=1) <= delta <= timedelta(days=365):
            await ctx.send("❌ A temp-ban lasts between 1 minute and 365 days.")
            return
        if not is_moderatable(ctx.author, member) or not bot_can_moderate(ctx.guild, member):
            await ctx.send("❌ You or I can't moderate that member (role hierarchy).")
            return
        await self._dm_appeal(member, ctx.guild, f"You were banned from **{ctx.guild.name}** for {format_duration(delta)}: {reason}")
        try:
            await member.ban(reason=f"Temp-ban by {ctx.author} ({format_duration(delta)}): {reason}", delete_message_seconds=0)
        except discord.HTTPException as exc:
            await ctx.send(f"❌ Couldn't ban them: `{exc}`")
            return
        until = time.time() + delta.total_seconds()
        await _run(fdb.x, "INSERT OR REPLACE INTO zx_tempbans (guild_id, user_id, until, reason) VALUES (?, ?, ?, ?)",
                   (ctx.guild.id, member.id, until, reason[:300]))
        e = discord.Embed(title="⏳ Member temp-banned", colour=discord.Colour.red(),
                          description=f"{member.mention} was banned by {ctx.author.mention} until <t:{int(until)}:F> (<t:{int(until)}:R>).")
        e.add_field(name="Reason", value=truncate(reason, 1000))
        e.set_footer(text=f"User ID: {member.id}")
        await ctx.send(embed=e)
        await log_mod_action(ctx.guild, e)

    @tasks.loop(seconds=30)
    async def tempban_loop(self) -> None:
        due = await _run(fdb.q, "SELECT guild_id, user_id FROM zx_tempbans WHERE until <= ?", (time.time(),))
        for row in due:
            guild = self.bot.get_guild(int(row["guild_id"]))
            if guild is None:
                continue  # keep it until the bot can see the server again
            try:
                await guild.unban(discord.Object(id=int(row["user_id"])), reason="ZeroX: temp-ban expired")
            except discord.NotFound:
                pass
            except discord.HTTPException:
                continue
            await _run(fdb.x, "DELETE FROM zx_tempbans WHERE guild_id = ? AND user_id = ?", (row["guild_id"], row["user_id"]))
            await log_mod_action(guild, discord.Embed(title="🔓 Temp-ban expired", colour=discord.Colour.green(),
                                                      description=f"<@{row['user_id']}> (`{row['user_id']}`) was unbanned."))

    @tempban_loop.before_loop
    async def _before_tempban(self) -> None:
        await self.bot.wait_until_ready()

    # ---------- mod history ----------

    @commands.command(name="modlogs", aliases=["history", "modhistory"], description="A member's warnings, bans, kicks and timeouts.",
                      extras={"usage": "modlogs @user|id", "example": "modlogs alex"})
    @has_tier(TIER_MOD)
    async def modlogs(self, ctx: commands.Context, *, user: str) -> None:
        uid: int | None = None
        try:
            uid = (await FriendlyMember().convert(ctx, user)).id
        except commands.BadArgument:
            digits = re.sub(r"\D", "", user)
            uid = int(digits) if 15 <= len(digits) <= 21 else None
        if uid is None:
            await ctx.send("❌ Give a member or a user ID.")
            return
        lines: list[str] = []
        for w in db.get_warnings(ctx.guild.id, uid)[:15]:
            wid, reason, mod_id, stamp = (w[k] for k in ("warn_id", "reason", "moderator_id", "timestamp")) if isinstance(w, dict) else w[:4]
            lines.append(f"⚠️ **Warn #{wid}** by <@{mod_id}> · {truncate(str(reason), 90)} · {str(stamp)[:10]}")
        actions = {discord.AuditLogAction.ban: "🔨 Ban", discord.AuditLogAction.unban: "🔓 Unban", discord.AuditLogAction.kick: "👢 Kick",
                   discord.AuditLogAction.member_update: "🔇 Timeout"}
        try:
            async for entry in ctx.guild.audit_logs(limit=300):
                if entry.action not in actions or getattr(entry.target, "id", None) != uid:
                    continue
                if entry.action == discord.AuditLogAction.member_update and not getattr(entry.after, "communication_disabled_until", None):
                    continue
                by = entry.user.mention if entry.user else "unknown"
                lines.append(f"{actions[entry.action]} by {by} · {truncate(entry.reason or 'no reason', 90)} · <t:{int(entry.created_at.timestamp())}:d>")
                if len(lines) >= 25:
                    break
        except discord.Forbidden:
            lines.append("_(I need **View Audit Log** to show bans, kicks and timeouts.)_")
        tb = await _run(fdb.one, "SELECT until FROM zx_tempbans WHERE guild_id = ? AND user_id = ?", (ctx.guild.id, uid))
        if tb:
            lines.insert(0, f"⏳ Temp-banned until <t:{int(tb['until'])}:F>")
        e = discord.Embed(title=f"📋 Mod history for {uid}", colour=discord.Colour.blurple(),
                          description="\n".join(lines)[:4000] or "Clean record. ✨")
        await ctx.send(embed=e)

    # ---------- AutoMod filters ----------

    @commands.group(name="filter", aliases=["automodplus"], invoke_without_command=True,
                    description="Extra AutoMod filters: spam, mass mentions, caps, invites, links.",
                    extras={"usage": "filter [spam|caps|invites|links on/off · mentions N · allow domain]", "example": "filter invites on"})
    @has_tier(TIER_ADMIN)
    async def filter(self, ctx: commands.Context) -> None:
        cfg = {**FILTER_DEFAULTS, **(await _run(fdb.kv_get, ctx.guild.id, "filters", {}))}
        onoff = lambda v: "✅ on" if v else "❌ off"  # noqa: E731
        mentions = f"✅ {cfg['mentions']}+ mentions" if cfg["mentions"] else "❌ off"
        e = discord.Embed(title="🧹 AutoMod filters", colour=discord.Colour.blurple(), description=(
            f"**spam** (fast message bursts → 5 min timeout): {onoff(cfg['spam'])}\n"
            f"**mentions** (mass pings): {mentions}\n"
            f"**caps** (shouting): {onoff(cfg['caps'])}\n**invites** (other servers' invites): {onoff(cfg['invites'])}\n"
            f"**links**: {onoff(cfg['links'])}" + (f" · allowed: {', '.join(cfg['allow'])}" if cfg["allow"] else "")
            + f"\n\nChange: `{ctx.clean_prefix}filter invites on` · `{ctx.clean_prefix}filter mentions 5` · `{ctx.clean_prefix}filter allow youtube.com`"
            "\nStaff (Bot Mod+) and ignored channels are never filtered."))
        await ctx.send(embed=e)

    @filter.command(name="spam")
    async def f_spam(self, ctx: commands.Context, state: str) -> None:
        await self._set_filter(ctx, "spam", state)

    @filter.command(name="caps")
    async def f_caps(self, ctx: commands.Context, state: str) -> None:
        await self._set_filter(ctx, "caps", state)

    @filter.command(name="invites")
    async def f_invites(self, ctx: commands.Context, state: str) -> None:
        await self._set_filter(ctx, "invites", state)

    @filter.command(name="links")
    async def f_links(self, ctx: commands.Context, state: str) -> None:
        await self._set_filter(ctx, "links", state)

    @filter.command(name="mentions")
    async def f_mentions(self, ctx: commands.Context, limit: str) -> None:
        n = 0 if limit.lower() in {"off", "0", "no"} else int(limit) if limit.isdigit() else -1
        if n < 0 or n == 1 or n > 50:
            await ctx.send("❌ Use a number from 2 to 50, or `off`.")
            return
        await self._save_filter(ctx, "mentions", n)

    @filter.command(name="allow")
    async def f_allow(self, ctx: commands.Context, domain: str) -> None:
        cfg = {**FILTER_DEFAULTS, **(await _run(fdb.kv_get, ctx.guild.id, "filters", {}))}
        dom = re.sub(r"^https?://|/.*$", "", domain.lower()).removeprefix("www.")
        allow = [d for d in cfg["allow"] if d != dom] if dom in cfg["allow"] else (cfg["allow"] + [dom])[:30]
        await self._save_filter(ctx, "allow", allow)

    async def _set_filter(self, ctx: commands.Context, key: str, state: str) -> None:
        if state.lower() not in {"on", "off", "yes", "no", "true", "false", "enable", "disable"}:
            await ctx.send("❌ Say `on` or `off`.")
            return
        await self._save_filter(ctx, key, state.lower() in {"on", "yes", "true", "enable"})

    async def _save_filter(self, ctx: commands.Context, key: str, value) -> None:
        cfg = {**FILTER_DEFAULTS, **(await _run(fdb.kv_get, ctx.guild.id, "filters", {}))}
        cfg[key] = value
        await _run(fdb.kv_set, ctx.guild.id, "filters", cfg)
        shown = ", ".join(value) or "none" if isinstance(value, list) else ("on" if value is True else "off" if value in (False, 0) else value)
        await ctx.send(f"✅ Filter **{key}** → **{shown}**.")

    @commands.Cog.listener("on_message")
    async def _filters(self, message: discord.Message) -> None:
        if message.guild is None or message.author.bot or not isinstance(message.author, discord.Member):
            return
        cfg = await _run(fdb.kv_get, message.guild.id, "filters", None)
        if not cfg or get_user_tier(message.author) >= TIER_MOD or db.is_automod_ignored(message.guild.id, message.channel.id):
            return
        cfg = {**FILTER_DEFAULTS, **cfg}
        why = None
        if cfg["spam"]:
            dq = self._msgs[(message.guild.id, message.author.id)]
            now = time.monotonic()
            dq.append(now)
            if len([t for t in dq if now - t < 8]) >= 7:
                dq.clear()
                await self._timeout(message, 5, "sending messages too fast")
                return
        content = message.content or ""
        if cfg["mentions"] and len({u.id for u in message.mentions}) + len(message.role_mentions) >= int(cfg["mentions"]):
            await self._timeout(message, 10, "mass mentions", delete=True)
            return
        if cfg["invites"] and INVITE_RE.search(content):
            why = "invite links aren't allowed here"
        elif cfg["links"]:
            hosts = [h.lower().removeprefix("www.") for h in LINK_RE.findall(content)]
            if any(not any(h == a or h.endswith("." + a) for a in cfg["allow"]) for h in hosts):
                why = "links aren't allowed here"
        if not why and cfg["caps"]:
            letters = [c for c in content if c.isalpha()]
            if len(letters) >= 12 and sum(c.isupper() for c in letters) / len(letters) >= 0.75:
                why = "too many capital letters"
        if why:
            try:
                await message.delete()
                await message.channel.send(f"🧹 {message.author.mention}, {why}.", delete_after=6)
            except discord.HTTPException:
                pass

    async def _timeout(self, message: discord.Message, minutes: int, why: str, *, delete: bool = False) -> None:
        try:
            if delete:
                await message.delete()
            await message.author.timeout(datetime.now(timezone.utc) + timedelta(minutes=minutes), reason=f"ZeroX filter: {why}")
            await message.channel.send(f"🔇 {message.author.mention} was timed out for {minutes} min ({why}).", delete_after=10)
        except discord.HTTPException:
            return
        await log_mod_action(message.guild, discord.Embed(title="🧹 Filter timeout", colour=discord.Colour.orange(),
                                                          description=f"{message.author.mention} · {minutes} min · {why} · {message.channel.mention}"))

    # ---------- anti-nuke ----------

    @commands.group(name="antinuke", invoke_without_command=True, description="Stops rogue admins or bots mass-deleting channels/roles or mass-banning.",
                    extras={"usage": "antinuke on|off [limit] · antinuke whitelist @user", "example": "antinuke on 3"})
    @has_tier(TIER_CONTROLLER)
    async def antinuke(self, ctx: commands.Context, state: str = "", limit: int = 3) -> None:
        cfg = await _run(fdb.kv_get, ctx.guild.id, "antinuke", {}) or {}
        if state.lower() in {"on", "off"}:
            cfg.update(on=state.lower() == "on", limit=max(2, min(limit, 20)))
            await _run(fdb.kv_set, ctx.guild.id, "antinuke", cfg)
        wl = ", ".join(f"<@{u}>" for u in cfg.get("whitelist", [])) or "nobody"
        perm = "" if ctx.guild.me.guild_permissions.view_audit_log else "\n⚠️ I need **View Audit Log** for this to work."
        await ctx.send(f"🛡️ Anti-nuke is **{'on' if cfg.get('on') else 'off'}** — limit **{cfg.get('limit', 3)}** deletes/bans/kicks per minute "
                       f"per person, then their dangerous roles are removed (other bots get kicked).\nWhitelisted: {wl}{perm}")

    @antinuke.command(name="whitelist")
    async def antinuke_whitelist(self, ctx: commands.Context, member: FriendlyMember) -> None:
        cfg = await _run(fdb.kv_get, ctx.guild.id, "antinuke", {}) or {}
        wl = set(cfg.get("whitelist", []))
        wl ^= {member.id}
        cfg["whitelist"] = sorted(wl)
        await _run(fdb.kv_set, ctx.guild.id, "antinuke", cfg)
        await ctx.send(f"✅ {member.mention} is {'now' if member.id in wl else 'no longer'} whitelisted from anti-nuke.")

    async def _nuke_check(self, guild: discord.Guild, action: discord.AuditLogAction, target_id: int, what: str) -> None:
        cfg = await _run(fdb.kv_get, guild.id, "antinuke", None)
        if not cfg or not cfg.get("on") or not guild.me.guild_permissions.view_audit_log:
            return
        await asyncio.sleep(1)  # the audit-log entry lands a moment after the event
        try:
            entry = next((e async for e in guild.audit_logs(limit=6, action=action) if getattr(e.target, "id", None) == target_id
                          and (discord.utils.utcnow() - e.created_at).total_seconds() < 30), None)
        except discord.HTTPException:
            return
        actor = entry.user if entry else None
        if actor is None or actor.id in {self.bot.user.id, guild.owner_id} or actor.id in cfg.get("whitelist", []):
            return
        key = (guild.id, actor.id)
        dq = self._nuke[key]
        now = time.monotonic()
        dq.append(now)
        if len([t for t in dq if now - t < 60]) < int(cfg.get("limit", 3)) or now - self._punished.get(key, 0) < 120:
            return
        self._punished[key] = now
        member = guild.get_member(actor.id)
        done = "couldn't act (they're above me)"
        if member is not None:
            try:
                if member.bot:
                    await member.kick(reason="ZeroX anti-nuke")
                    done = "kicked the bot"
                else:
                    roles = [r for r in member.roles if not r.is_default() and not r.managed and r < guild.me.top_role
                             and any(getattr(r.permissions, p) for p in DANGEROUS)]
                    if roles:
                        await member.remove_roles(*roles, reason="ZeroX anti-nuke")
                    done = f"removed {len(roles)} dangerous role(s)"
            except discord.HTTPException:
                pass
        e = discord.Embed(title="🚨 Anti-nuke triggered", colour=discord.Colour.dark_red(),
                          description=f"{actor.mention} ({actor.id}) did {len(dq)} × **{what}** in a minute. I {done}.")
        await log_mod_action(guild, e)
        if guild.owner:
            try:
                await guild.owner.send(embed=e)
            except discord.HTTPException:
                pass

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel) -> None:
        await self._nuke_check(channel.guild, discord.AuditLogAction.channel_delete, channel.id, "channel deletes")

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role: discord.Role) -> None:
        await self._nuke_check(role.guild, discord.AuditLogAction.role_delete, role.id, "role deletes")

    @commands.Cog.listener()
    async def on_member_ban(self, guild: discord.Guild, user: discord.User) -> None:
        await self._nuke_check(guild, discord.AuditLogAction.ban, user.id, "bans")
        tb = await _run(fdb.one, "SELECT 1 AS x FROM zx_tempbans WHERE guild_id = ? AND user_id = ?", (guild.id, user.id))
        if not tb:  # temp-bans already DM'd the appeal button before banning
            await self._dm_appeal(user, guild, f"You were banned from **{guild.name}**.")

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member) -> None:
        await self._nuke_check(member.guild, discord.AuditLogAction.kick, member.id, "kicks")

    # ---------- ban appeals ----------

    @commands.command(name="appeals", description="Where ban appeals go. Banned members get an Appeal button in DMs.",
                      extras={"usage": "appeals #channel | off", "example": "appeals #ban-appeals"})
    @has_tier(TIER_ADMIN)
    async def appeals(self, ctx: commands.Context, channel: str) -> None:
        if channel.lower() in {"off", "none", "disable"}:
            await _run(fdb.kv_set, ctx.guild.id, "appeals", None)
            await ctx.send("✅ Ban appeals are off.")
            return
        ch = await commands.TextChannelConverter().convert(ctx, channel)
        await _run(fdb.kv_set, ctx.guild.id, "appeals", {"channel": ch.id})
        await ctx.send(f"✅ Ban appeals go to {ch.mention}. Members banned from now on get an **Appeal** button in DMs "
                       "(if their DMs are open).")

    async def _dm_appeal(self, user: discord.abc.User, guild: discord.Guild, text: str) -> None:
        cfg = await _run(fdb.kv_get, guild.id, "appeals", None)
        view = None
        if cfg:
            view = discord.ui.View(timeout=None)
            view.add_item(discord.ui.Button(label="Appeal", emoji="📨", style=discord.ButtonStyle.primary, custom_id=f"zxappeal:open:{guild.id}"))
            text += "\nIf you think this was a mistake, press **Appeal**."
        try:
            await user.send(text, view=view)
        except (discord.HTTPException, AttributeError):
            pass

    async def submit_appeal(self, interaction: discord.Interaction, guild_id: int, text: str) -> None:
        guild = self.bot.get_guild(guild_id)
        cfg = await _run(fdb.kv_get, guild_id, "appeals", None) if guild else None
        ch = guild.get_channel(int(cfg["channel"])) if cfg else None
        if ch is None:
            await interaction.response.send_message("❌ That server isn't taking appeals right now.")
            return
        uid = interaction.user.id
        open_ = await _run(fdb.one, "SELECT id FROM zx_appeals WHERE guild_id = ? AND user_id = ? AND status = 'open'", (guild_id, uid))
        total = await _run(fdb.one, "SELECT COUNT(*) AS n FROM zx_appeals WHERE guild_id = ? AND user_id = ?", (guild_id, uid))
        if open_ or (total and total["n"] >= 3):
            await interaction.response.send_message("❌ You already have an open appeal (or used all 3 appeals).")
            return
        aid = await _run(fdb.x, "INSERT INTO zx_appeals (guild_id, user_id, text, created) VALUES (?, ?, ?, ?)", (guild_id, uid, text[:1500], time.time()))
        e = discord.Embed(title=f"📨 Ban appeal #{aid}", description=truncate(text, 3500), colour=discord.Colour.gold())
        e.set_author(name=f"{interaction.user} ({uid})", icon_url=interaction.user.display_avatar.url)
        view = discord.ui.View(timeout=None)
        view.add_item(discord.ui.Button(label="Unban", style=discord.ButtonStyle.success, custom_id=f"zxappeal:unban:{aid}"))
        view.add_item(discord.ui.Button(label="Deny", style=discord.ButtonStyle.danger, custom_id=f"zxappeal:deny:{aid}"))
        try:
            await ch.send(embed=e, view=view)
        except discord.HTTPException:
            await interaction.response.send_message("❌ I couldn't deliver your appeal. Try again later.")
            return
        await interaction.response.send_message("✅ Your appeal was sent to the staff. You'll get a DM with the decision.")

    async def _decide_appeal(self, interaction: discord.Interaction, aid: int, unban: bool) -> None:
        guild = interaction.guild
        if guild is None or not isinstance(interaction.user, discord.Member) or get_user_tier(interaction.user) < TIER_ADMIN:
            await interaction.response.send_message("❌ Only Bot Admins and up can decide appeals.", ephemeral=True)
            return
        row = await _run(fdb.one, "SELECT * FROM zx_appeals WHERE id = ? AND guild_id = ?", (aid, guild.id))
        if not row or row["status"] != "open":
            await interaction.response.send_message("This appeal was already decided.", ephemeral=True)
            return
        if unban:
            try:
                await guild.unban(discord.Object(id=int(row["user_id"])), reason=f"Appeal #{aid} accepted by {interaction.user}")
            except discord.NotFound:
                pass
            except discord.HTTPException as exc:
                await interaction.response.send_message(f"❌ Couldn't unban: {exc}", ephemeral=True)
                return
            await _run(fdb.x, "DELETE FROM zx_tempbans WHERE guild_id = ? AND user_id = ?", (guild.id, row["user_id"]))
        status = "accepted" if unban else "denied"
        await _run(fdb.x, "UPDATE zx_appeals SET status = ? WHERE id = ?", (status, aid))
        e = interaction.message.embeds[0] if interaction.message and interaction.message.embeds else discord.Embed(title=f"Appeal #{aid}")
        e.colour = discord.Colour.green() if unban else discord.Colour.red()
        e.set_footer(text=f"{status.title()} by {interaction.user}")
        await interaction.response.edit_message(embed=e, view=None)
        user = self.bot.get_user(int(row["user_id"]))
        if user:
            try:
                await user.send(f"Your ban appeal for **{guild.name}** was **{status}**." + (" You can rejoin with an invite." if unban else ""))
            except discord.HTTPException:
                pass

    # ---------- captcha ----------

    @commands.command(name="captcha", description="Picture-code verification: members solve a captcha to get a role.",
                      extras={"usage": "captcha #channel @role | off", "example": "captcha #verify @Verified"})
    @has_tier(TIER_ADMIN)
    async def captcha(self, ctx: commands.Context, channel: str, *, role: FriendlyRole = None) -> None:
        if channel.lower() in {"off", "none", "disable"}:
            await _run(fdb.kv_set, ctx.guild.id, "captcha", None)
            await ctx.send("✅ Captcha verification is off.")
            return
        ch = await commands.TextChannelConverter().convert(ctx, channel)
        if role is None:
            await ctx.send("❌ Give the role to hand out, like `captcha #verify @Verified`.")
            return
        if role >= ctx.guild.me.top_role or role.managed:
            await ctx.send("❌ That role is above mine (or managed by an integration), so I can't give it.")
            return
        await _run(fdb.kv_set, ctx.guild.id, "captcha", {"channel": ch.id, "role": role.id})
        view = discord.ui.View(timeout=None)
        view.add_item(discord.ui.Button(label="Verify", emoji="✅", style=discord.ButtonStyle.success, custom_id="zxcaptcha:start"))
        e = discord.Embed(title="🔐 Verification", colour=discord.Colour.green(),
                          description="Press **Verify**, then type the code from the picture to unlock the server.")
        await ch.send(embed=e, view=view)
        await ctx.send(f"✅ Captcha posted in {ch.mention}; solving it gives {role.mention}. Tip: hide your other channels from "
                       f"@everyone and show them to {role.name}.")

    async def _captcha_start(self, interaction: discord.Interaction) -> None:
        guild, member = interaction.guild, interaction.user
        cfg = await _run(fdb.kv_get, guild.id, "captcha", None) if guild else None
        role = guild.get_role(int(cfg["role"])) if cfg else None
        if role is None or not isinstance(member, discord.Member):
            await interaction.response.send_message("❌ Verification isn't set up here anymore.", ephemeral=True)
            return
        if role in member.roles:
            await interaction.response.send_message("✅ You're already verified.", ephemeral=True)
            return
        code = "".join(random.choice(CAPTCHA_CHARS) for _ in range(5))
        self._captcha[(guild.id, member.id)] = (code, time.time() + 300, 0)
        view = discord.ui.View(timeout=300)
        view.add_item(discord.ui.Button(label="Enter code", emoji="⌨️", style=discord.ButtonStyle.primary, custom_id="zxcaptcha:answer"))
        img = await asyncio.to_thread(captcha_image, code)
        if img is None:  # no Pillow: fall back to a text code broken up with zero-width spaces
            await interaction.response.send_message(f"Your code: **{chr(8203).join(code)}**", view=view, ephemeral=True)
        else:
            await interaction.response.send_message("Type this code (5 minutes):", file=discord.File(img, "captcha.png"), view=view, ephemeral=True)

    async def check_captcha(self, interaction: discord.Interaction, answer: str) -> None:
        guild, member = interaction.guild, interaction.user
        key = (guild.id, member.id)
        code, expires, tries = self._captcha.get(key, ("", 0, 0))
        if not code or time.time() > expires:
            await interaction.response.send_message("⌛ That code expired. Press **Verify** again.", ephemeral=True)
            return
        if answer.strip().upper().replace(" ", "") != code:
            tries += 1
            if tries >= 3:
                self._captcha.pop(key, None)
                await interaction.response.send_message("❌ Wrong 3 times. Press **Verify** for a new code.", ephemeral=True)
            else:
                self._captcha[key] = (code, expires, tries)
                await interaction.response.send_message(f"❌ Wrong code ({3 - tries} tries left).", ephemeral=True)
            return
        self._captcha.pop(key, None)
        cfg = await _run(fdb.kv_get, guild.id, "captcha", None)
        role = guild.get_role(int(cfg["role"])) if cfg else None
        try:
            await member.add_roles(role, reason="ZeroX captcha solved")
        except (discord.HTTPException, AttributeError):
            await interaction.response.send_message("❌ Solved, but I couldn't give the role. Tell the staff.", ephemeral=True)
            return
        await interaction.response.send_message(f"🎉 Verified! Welcome to **{guild.name}**.", ephemeral=True)

    # ---------- buttons ----------

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction) -> None:
        if interaction.type != discord.InteractionType.component:
            return
        cid = str((interaction.data or {}).get("custom_id") or "")
        try:
            if cid.startswith("zxappeal:"):
                _, kind, ident = cid.split(":", 2)
                if kind == "open":
                    await interaction.response.send_modal(AppealModal(self, int(ident)))
                else:
                    await self._decide_appeal(interaction, int(ident), kind == "unban")
            elif cid == "zxcaptcha:start" and interaction.guild:
                await self._captcha_start(interaction)
            elif cid == "zxcaptcha:answer" and interaction.guild:
                await interaction.response.send_modal(CaptchaModal(self))
        except (discord.HTTPException, ValueError):
            log.exception("safety button %s failed", cid)


def setup(bot: commands.Bot) -> None:
    bot.add_cog(Safety(bot))
