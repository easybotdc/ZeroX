"""Popular community features (the kind Dyno, Carl-bot, MEE6 and friends offer) as plain commands, no AI:
birthdays, starboard, temp voice rooms, ticket panels, role menus, verification, server logs, sticky
messages, auto-replies, anti-raid, modmail, stat channels, counting and invite tracking.

They reuse the same feature engine the AI uses (via utils.toolbridge), so behaviour is identical either way."""

from __future__ import annotations

import calendar
import re

import discord
from discord.ext import commands

from utils.helpers import truncate
from utils.permissions import TIER_ADMIN, TIER_MEMBER, has_tier
from utils.toolbridge import call_tool, reply_result

_MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m} | {
    m.lower(): i for i, m in enumerate(calendar.month_abbr) if m
}


def parse_birthday(text: str) -> tuple[int, int] | None:
    """'12-25', '25/12', 'Dec 25', '25 December' → (month, day)."""
    t = text.strip().lower().replace(",", " ")
    m = re.fullmatch(r"(\d{1,2})\s*[-/.]\s*(\d{1,2})", t)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        month, day = (a, b) if a <= 12 else (b, a)
    else:
        parts = t.split()
        if len(parts) != 2:
            return None
        if parts[0] in _MONTHS and parts[1].isdigit():
            month, day = _MONTHS[parts[0]], int(parts[1])
        elif parts[1] in _MONTHS and parts[0].isdigit():
            month, day = _MONTHS[parts[1]], int(parts[0])
        else:
            return None
    if not 1 <= month <= 12:
        return None
    max_day = calendar.monthrange(2024, month)[1]  # leap year, so Feb 29 is allowed
    return (month, day) if 1 <= day <= max_day else None


class Community(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    # ---------- birthdays ----------

    @commands.group(name="birthday", aliases=["bday"], invoke_without_command=True,
                    description="Set your birthday: birthday set Dec 25. Shows yours otherwise.")
    @has_tier(TIER_MEMBER)
    async def birthday(self, ctx: commands.Context) -> None:
        await ctx.send(f"Set yours with `{ctx.prefix}birthday set Dec 25` (or `12-25`), remove it with "
                       f"`{ctx.prefix}birthday remove`, and see everyone's with `{ctx.prefix}birthdays`.")

    @birthday.command(name="set")
    async def birthday_set(self, ctx: commands.Context, *, date: str) -> None:
        parsed = parse_birthday(date)
        if parsed is None:
            await ctx.send("❌ I couldn't read that date. Try `Dec 25`, `25 December` or `12-25`.")
            return
        data = await call_tool(ctx, "set_birthday", member=str(ctx.author.id), month=parsed[0], day=parsed[1])
        await reply_result(ctx, data, f"🎂 Saved: **{calendar.month_name[parsed[0]]} {parsed[1]}**.")

    @birthday.command(name="remove", aliases=["delete", "clear"])
    async def birthday_remove(self, ctx: commands.Context) -> None:
        data = await call_tool(ctx, "remove_birthday", member=str(ctx.author.id))
        await reply_result(ctx, data, "🗑️ Your birthday was removed.")

    @commands.command(name="birthdays", aliases=["bdays"], description="Lists birthdays (optionally for one month).")
    @has_tier(TIER_MEMBER)
    async def birthdays(self, ctx: commands.Context, *, month: str = "") -> None:
        m = _MONTHS.get(month.strip().lower()) if month else None
        data = await call_tool(ctx, "list_birthdays", month=m)
        rows = data.get("birthdays") or []
        if not rows:
            await ctx.send("No birthdays saved yet. Add yours with `birthday set Dec 25`.")
            return
        rows.sort(key=lambda r: (r["month"], r["day"]))
        lines = [f"🎂 **{r['birthday']}** — {truncate(r['member_name'] or r['member_id'], 32)}" for r in rows[:40]]
        await ctx.send(embed=discord.Embed(title="🎂 Birthdays", description="\n".join(lines), colour=discord.Colour(0xFF6FB5)))

    @commands.command(name="birthdaychannel", description="Where birthday wishes are posted (or 'off').")
    @has_tier(TIER_ADMIN)
    async def birthdaychannel(self, ctx: commands.Context, *, channel: str) -> None:
        data = await call_tool(ctx, "set_birthday_channel", channel=None if channel.lower() == "off" else channel)
        await reply_result(ctx, data, f"✅ Birthday channel: **{channel}**.")

    # ---------- starboard ----------

    @commands.command(name="starboard", description="starboard #channel [min stars] [emoji], or starboard off.")
    @has_tier(TIER_ADMIN)
    async def starboard(self, ctx: commands.Context, channel: str, min_stars: int = 3, emoji: str = "⭐") -> None:
        if channel.lower() == "off":
            await reply_result(ctx, await call_tool(ctx, "disable_starboard"), "✅ Starboard turned off.")
            return
        data = await call_tool(ctx, "setup_starboard", channel=channel, min_stars=min_stars, emoji=emoji)
        await reply_result(ctx, data, f"⭐ Messages with {min_stars}+ {emoji} now go to {channel}.")

    # ---------- temp voice ----------

    @commands.command(name="tempvc", aliases=["jointocreate"], description="Join-to-create voice rooms: tempvc <hub voice channel> [category], or tempvc off.")
    @has_tier(TIER_ADMIN)
    async def tempvc(self, ctx: commands.Context, hub: str, *, category: str = None) -> None:
        if hub.lower() == "off":
            await reply_result(ctx, await call_tool(ctx, "disable_join_to_create"), "✅ Join-to-create rooms turned off.")
            return
        data = await call_tool(ctx, "setup_join_to_create", hub_channel=hub, category=category)
        await reply_result(ctx, data, f"🔊 Joining **{hub}** now creates a personal voice room.")

    # ---------- tickets / role menus / verification ----------

    @commands.command(name="ticketpanel", description="Posts an Open-ticket button: ticketpanel [#channel] [@staff role].")
    @has_tier(TIER_ADMIN)
    async def ticketpanel(self, ctx: commands.Context, channel: str = None, *, staff_role: str = None) -> None:
        data = await call_tool(ctx, "create_ticket_panel", channel=channel, staff_role=staff_role)
        await reply_result(ctx, data, "🎫 Ticket panel posted. Members click it to open a private ticket.")

    @commands.command(name="rolemenu", description="Self-assign role buttons: rolemenu @Role1 @Role2 … (in this channel).")
    @has_tier(TIER_ADMIN)
    async def rolemenu(self, ctx: commands.Context, *, roles: str) -> None:
        # role ids survive names with commas or spaces; plain names are a fallback
        names = [str(r.id) for r in ctx.message.role_mentions] or [p.strip() for p in roles.split(",") if p.strip()]
        if not names:
            await ctx.send(f"Mention the roles, e.g. `{ctx.prefix}rolemenu @Gamer @Artist @Musician`.")
            return
        data = await call_tool(ctx, "create_button_role_menu", roles=",".join(names), channel=str(ctx.channel.id))
        await reply_result(ctx, data, f"✅ Role menu posted with {len(names)} role(s).")

    @commands.command(name="verification", aliases=["verify-setup"], description="Verify button: verification #channel @VerifiedRole, or verification off.")
    @has_tier(TIER_ADMIN)
    async def verification(self, ctx: commands.Context, channel: str, *, verified_role: str = None) -> None:
        if channel.lower() == "off":
            await reply_result(ctx, await call_tool(ctx, "disable_verification"), "✅ Verification turned off.")
            return
        if not verified_role:
            await ctx.send(f"Give the role members get, e.g. `{ctx.prefix}verification #verify @Verified`.")
            return
        data = await call_tool(ctx, "setup_verification", channel=channel, verified_role=verified_role)
        await reply_result(ctx, data, f"✅ Verification is set up in {channel}.")

    # ---------- logs / sticky / auto-replies ----------

    @commands.command(name="logs", aliases=["serverlogs"], description="Server logs (deletes, edits, joins, bans…): logs #channel, or logs off.")
    @has_tier(TIER_ADMIN)
    async def logs(self, ctx: commands.Context, *, channel: str) -> None:
        if channel.lower() == "off":
            await reply_result(ctx, await call_tool(ctx, "disable_logging"), "✅ Server logging turned off.")
            return
        data = await call_tool(ctx, "set_log_channel", channel=channel)
        await reply_result(ctx, data, f"📜 Server logs now go to {channel}.")

    @commands.command(name="sticky", description="Keeps a message at the bottom of this channel: sticky <text>, or sticky off.")
    @has_tier(TIER_ADMIN)
    async def sticky(self, ctx: commands.Context, *, text: str) -> None:
        if text.strip().lower() == "off":
            data = await call_tool(ctx, "clear_sticky", channel=str(ctx.channel.id))
            await reply_result(ctx, data, "✅ Sticky message removed.")
            return
        data = await call_tool(ctx, "pin_sticky", content=text, channel=str(ctx.channel.id), repost=True)
        await reply_result(ctx, data, "📌 Sticky message set.")

    @commands.group(name="autoreply", aliases=["ar"], invoke_without_command=True,
                    description="Auto-replies: autoreply add trigger | response · autoreply remove <id> · autoreplies")
    @has_tier(TIER_ADMIN)
    async def autoreply(self, ctx: commands.Context) -> None:
        await ctx.send(f"`{ctx.prefix}autoreply add hello | Hi there!` · `{ctx.prefix}autoreply remove 3` · `{ctx.prefix}autoreplies`")

    @autoreply.command(name="add")
    async def autoreply_add(self, ctx: commands.Context, *, spec: str) -> None:
        if "|" not in spec:
            await ctx.send(f"Separate trigger and reply with `|`, e.g. `{ctx.prefix}autoreply add ip | play.server.net`.")
            return
        trigger, response = (p.strip() for p in spec.split("|", 1))
        data = await call_tool(ctx, "add_auto_response", trigger=trigger, response=response)
        await reply_result(ctx, data, f"✅ When someone says **{truncate(trigger, 60)}**, I'll reply.")

    @autoreply.command(name="remove", aliases=["delete"])
    async def autoreply_remove(self, ctx: commands.Context, rule_id: str) -> None:
        data = await call_tool(ctx, "remove_auto_response", id=rule_id.lstrip("#"))
        await reply_result(ctx, data, "🗑️ Auto-reply removed.")

    @commands.command(name="autoreplies", description="Lists auto-replies.")
    @has_tier(TIER_ADMIN)
    async def autoreplies(self, ctx: commands.Context) -> None:
        data = await call_tool(ctx, "list_auto_responses")
        rows = data.get("auto_responses") or data.get("rules") or data.get("responses") or []
        if not rows:
            await ctx.send(f"No auto-replies. Add one with `{ctx.prefix}autoreply add trigger | reply`.")
            return
        lines = [f"**#{r.get('id')}** `{truncate(str(r.get('trigger')), 40)}` → {truncate(str(r.get('response')), 60)}" for r in rows[:25]]
        await ctx.send(embed=discord.Embed(title="💬 Auto-replies", description="\n".join(lines), colour=discord.Colour(0x5865F2)))

    # ---------- safety / modmail / stats / counting / invites ----------

    @commands.command(name="antiraid", description="Automatic anti-raid: antiraid on|off.")
    @has_tier(TIER_ADMIN)
    async def antiraid(self, ctx: commands.Context, state: str) -> None:
        on = state.lower() in {"on", "enable", "yes"}
        data = await call_tool(ctx, "set_antiraid", enabled=on, action="alert" if on else None)
        await reply_result(ctx, data, "🛡️ Anti-raid is **on** (alerts staff on join floods)." if on else "✅ Anti-raid is off.")

    @commands.command(name="modmail", description="Members DM the bot to reach staff: modmail #staff-channel [@staff], or modmail off.")
    @has_tier(TIER_ADMIN)
    async def modmail(self, ctx: commands.Context, channel: str, *, staff_role: str = None) -> None:
        if channel.lower() == "off":
            await reply_result(ctx, await call_tool(ctx, "disable_modmail"), "✅ Modmail turned off.")
            return
        data = await call_tool(ctx, "setup_modmail", channel=channel, staff_role=staff_role)
        await reply_result(ctx, data, f"📨 Modmail is on — DMs to me open a thread in {channel}.")

    @commands.command(name="statchannel", description="Live counter channel: members, humans, bots, boosts, roles or channels.")
    @has_tier(TIER_ADMIN)
    async def statchannel(self, ctx: commands.Context, kind: str = "members") -> None:
        data = await call_tool(ctx, "create_stats_channel", kind=kind.lower())
        await reply_result(ctx, data, f"📊 Created a live **{kind}** counter channel (updates every 10 minutes).")

    @commands.command(name="counting", description="Turns this channel into a counting channel (run again to turn off).")
    @has_tier(TIER_ADMIN)
    async def counting(self, ctx: commands.Context, state: str = "on") -> None:
        on = state.lower() not in {"off", "disable", "no"}
        data = await call_tool(ctx, "set_channel_automation", channel=str(ctx.channel.id), counting=on)
        await reply_result(ctx, data, "🔢 Counting is on here — start at **1**!" if on else "✅ Counting turned off here.")

    @commands.command(name="invitetracking", description="Tracks who invited whom: invitetracking on|off.")
    @has_tier(TIER_ADMIN)
    async def invitetracking(self, ctx: commands.Context, state: str = "on") -> None:
        on = state.lower() not in {"off", "disable", "no"}
        data = await call_tool(ctx, "enable_invite_tracking", enabled=on)
        await reply_result(ctx, data, "📨 Invite tracking is on." if on else "✅ Invite tracking is off.")

    @commands.command(name="inviteboard", aliases=["topinvites"], description="Top inviters (needs invite tracking on).")
    @has_tier(TIER_MEMBER)
    async def inviteboard(self, ctx: commands.Context) -> None:
        data = await call_tool(ctx, "invite_leaderboard", limit=10)
        rows = data.get("leaderboard") or data.get("top") or []
        if data.get("ok") is False or not rows:
            await ctx.send(data.get("error") or "No invite data yet (an admin can run `invitetracking on`).")
            return
        lines = [f"**{r.get('rank', i)}.** {r.get('member')} — {r.get('invited', 0)} invites ({r.get('still_here', 0)} still here)"
                 for i, r in enumerate(rows, 1)]
        await ctx.send(embed=discord.Embed(title="📨 Top inviters", description="\n".join(lines), colour=discord.Colour(0x5865F2)),
                       allowed_mentions=discord.AllowedMentions.none())


def setup(bot: commands.Bot) -> None:
    bot.add_cog(Community(bot))
