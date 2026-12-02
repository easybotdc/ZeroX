from __future__ import annotations

import ast
import base64
import codecs
import operator
import re
import time
from datetime import datetime, timezone

import discord
from discord.ext import commands

from database import get_db
from utils.permissions import has_tier, get_user_tier, TIER_MEMBER, TIER_NAMES
from utils.helpers import (
    parse_duration_from_start, format_duration, truncate, embed_text,
    live_prefix, with_prefix, parse_color,
)
from utils.converters import FriendlyMember, FriendlyRole

_CALC_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}

_CUSTOM_EMOJI_RE = re.compile(r"<a?:(\w+):(\d+)>")


def _safe_calc(expr: str):
    tree = ast.parse(expr, mode="eval")

    def ev(node):
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            if abs(node.value) > 1e12:
                raise ValueError("Number too large.")
            return node.value
        if isinstance(node, ast.UnaryOp) and type(node.op) in _CALC_OPS:
            return _CALC_OPS[type(node.op)](ev(node.operand))
        if isinstance(node, ast.BinOp) and type(node.op) in _CALC_OPS:
            left, right = ev(node.left), ev(node.right)
            if isinstance(node.op, ast.Pow) and (abs(left) > 1000 or abs(right) > 12):
                raise ValueError("Power too large.")
            if isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)) and right == 0:
                raise ValueError("Cannot divide by zero.")
            result = _CALC_OPS[type(node.op)](left, right)
            if abs(result) > 1e15:
                raise ValueError("Result too large.")
            return result
        raise ValueError("Use numbers and + - * / ( ).")

    return ev(tree)

db = get_db()


class Utility(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.command(name="ping", description="Checks the bot's latency.")
    @has_tier(TIER_MEMBER)
    async def ping(self, ctx):
        start = time.perf_counter()
        msg = await ctx.send("🏓 Pinging…")
        rtt_ms = int((time.perf_counter() - start) * 1000)
        ws_ms = int(self.bot.latency * 1000)
        await msg.edit(content=f"🏓 Pong! **{rtt_ms}ms** round-trip, **{ws_ms}ms** gateway.")

    @commands.command(name="uptime", description="Shows how long the bot has been running.")
    @has_tier(TIER_MEMBER)
    async def uptime(self, ctx):
        secs = int((datetime.now(timezone.utc) - self.bot.start_time).total_seconds())
        h, rem = divmod(secs, 3600)
        m, s = divmod(rem, 60)
        await ctx.send(f"🦔 ZeroX uptime: **{h}h {m}m {s}s**")

    @commands.command(name="about", aliases=["zerox"], description="About the ZeroX bot.")
    @has_tier(TIER_MEMBER)
    async def about(self, ctx):
        prefix = live_prefix(self.bot)
        embed = discord.Embed(
            title="🦔 ZeroX",
            description="Free, all-in-one Discord moderation & fun bot. No premium tiers, no paywalls.",
            color=discord.Color.purple(),
        )
        embed.add_field(name="Prefix", value=f"`{prefix}`", inline=True)
        embed.add_field(name="Servers", value=str(len(self.bot.guilds)), inline=True)
        embed.add_field(
            name="Tier system", value="Bot Member → Bot Mod → Bot Admin → Bot Controller", inline=False
        )
        embed.set_footer(text=with_prefix("Use !help or /help to see all commands.", prefix))
        await ctx.send(embed=embed)

    @commands.command(name="rank", aliases=["myrank"], description="Shows your ZeroX access tier.")
    @has_tier(TIER_MEMBER)
    async def rank(self, ctx):
        tier = get_user_tier(ctx.author)
        await ctx.send(
            f"🛡️ {ctx.author.mention}, your ZeroX rank is "
            f"**{TIER_NAMES.get(tier, 'Unknown')}** (Tier {tier})."
        )

    @commands.command(name="invite", description="Creates an invite link for ZeroX.")
    @has_tier(TIER_MEMBER)
    async def invite(self, ctx):
        permissions = discord.Permissions(
            view_channel=True,
            send_messages=True,
            embed_links=True,
            add_reactions=True,
            read_message_history=True,
            manage_messages=True,
            moderate_members=True,
            kick_members=True,
            ban_members=True,
            manage_channels=True,
            manage_roles=True,
            manage_nicknames=True,
            change_nickname=True,
            manage_events=True,
        )
        url = discord.utils.oauth_url(
            self.bot.user.id,
            permissions=permissions,
            scopes=("bot", "applications.commands"),
        )
        embed = discord.Embed(
            title="🦔 Invite ZeroX",
            description=f"[Click here to add ZeroX to another server]({url})",
            color=discord.Color.purple(),
        )
        embed.set_footer(text="You need Manage Server permission to add bots.")
        await ctx.send(embed=embed)

    @commands.command(
        name="poll", description="Creates a poll. Yes/no by default, or add options with `|`.",
        extras={"usage": "poll question [| A | B]", "example": "poll Pizza tonight? | Yes | No | Later"},
    )
    @has_tier(TIER_MEMBER)
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def poll(self, ctx, *, question: str):
        numbers = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]
        if "|" in question:
            parts = [part.strip() for part in question.split("|") if part.strip()]
            title = parts[0]
            options = parts[1:]
            if len(options) < 2:
                return await ctx.send("❌ Give at least two options after the question. Example: `Pizza? | Yes | No`.")
            if len(options) > 10:
                return await ctx.send("❌ Polls can have at most 10 options.")
            if len(title) > 240:
                return await ctx.send("❌ Keep the poll question under 240 characters.")
            listing = "\n".join(f"{numbers[i]} {option}" for i, option in enumerate(options))
            embed = discord.Embed(
                title="📊 Poll",
                description=embed_text(f"**{title}**\n\n{listing}", 4000),
                color=discord.Color.blurple(),
                timestamp=discord.utils.utcnow(),
            )
            embed.set_footer(text=f"Started by {ctx.author.display_name}")
            message = await ctx.send(embed=embed)
            for i in range(len(options)):
                await message.add_reaction(numbers[i])
            return

        if len(question) > 240:
            return await ctx.send("❌ Keep the poll question under 240 characters.")
        embed = discord.Embed(
            title="📊 Poll",
            description=question,
            color=discord.Color.blurple(),
            timestamp=discord.utils.utcnow(),
        )
        embed.set_footer(text=f"Started by {ctx.author.display_name}")
        message = await ctx.send(embed=embed)
        await message.add_reaction("👍")
        await message.add_reaction("👎")

    @commands.command(
        name="membercount",
        aliases=["members"],
        description="Shows the server's member count.",
    )
    @has_tier(TIER_MEMBER)
    async def membercount(self, ctx):
        humans = sum(1 for member in ctx.guild.members if not member.bot)
        bots = sum(1 for member in ctx.guild.members if member.bot)
        await ctx.send(
            f"👥 **{ctx.guild.name}** has **{ctx.guild.member_count or humans + bots}** "
            f"members — **{humans}** humans and **{bots}** bots."
        )

    @commands.command(name="avatar", description="Shows a member's avatar.")
    @has_tier(TIER_MEMBER)
    async def avatar(self, ctx, member: FriendlyMember = None):
        member = member or ctx.author
        embed = discord.Embed(title=f"{member.display_name}'s avatar", color=discord.Color.blue())
        embed.set_image(url=member.display_avatar.url)
        await ctx.send(embed=embed)

    @commands.command(name="roleinfo", description="Shows details about a role.")
    @has_tier(TIER_MEMBER)
    async def roleinfo(self, ctx, role: FriendlyRole):
        member_count = sum(1 for m in ctx.guild.members if role in m.roles)
        embed = discord.Embed(title=f"🎭 {role.name}", color=role.color)
        embed.add_field(name="ID", value=str(role.id), inline=True)
        embed.add_field(name="Members", value=str(member_count), inline=True)
        embed.add_field(name="Position", value=str(role.position), inline=True)
        embed.add_field(name="Hoisted", value=str(role.hoist), inline=True)
        embed.add_field(name="Mentionable", value=str(role.mentionable), inline=True)
        embed.add_field(name="Color", value=str(role.color), inline=True)
        await ctx.send(embed=embed)

    @commands.command(name="serverinfo", aliases=["server", "si"], description="Displays detailed server specifications.")
    @has_tier(TIER_MEMBER)
    async def serverinfo(self, ctx):
        guild = ctx.guild
        humans = sum(1 for m in guild.members if not m.bot)
        bots = sum(1 for m in guild.members if m.bot)
        text = len(guild.text_channels)
        voice = len(guild.voice_channels)
        categories = len(guild.categories)
        created_at = guild.created_at.strftime('%Y-%m-%d')

        embed = discord.Embed(title=f"🏰 {guild.name} Server Specs", color=discord.Color.blurple(), timestamp=discord.utils.utcnow())
        if guild.icon:
            embed.set_thumbnail(url=guild.icon.url)

        embed.add_field(name="Server ID", value=guild.id, inline=True)
        embed.add_field(name="Server Owner", value=f"{guild.owner.mention} ({guild.owner.name})" if guild.owner else "Unknown", inline=True)
        embed.add_field(name="Created Date", value=f"`{created_at}`", inline=True)
        embed.add_field(name="👥 Members Count", value=f"• Total: `{guild.member_count}`\n• Humans: `{humans}`\n• Bots: `{bots}`", inline=True)
        embed.add_field(name="📁 Channels", value=f"• Text: `{text}`\n• Voice: `{voice}`\n• Categories: `{categories}`", inline=True)
        embed.add_field(name="💎 Server Boost Status", value=f"• Tier: `{guild.premium_tier}`\n• Boosts: `{guild.premium_subscription_count}`", inline=True)

        features = ", ".join(guild.features) if guild.features else "None"
        if len(features) > 200:
            features = features[:200] + "..."

        embed.add_field(name="Verification Level", value=str(guild.verification_level).capitalize(), inline=True)
        embed.add_field(name="Total Roles", value=f"`{len(guild.roles)}`", inline=True)
        embed.add_field(name="Guild Features", value=f"`{features}`", inline=False)
        embed.set_footer(text=f"Requested by {ctx.author.name}", icon_url=ctx.author.avatar.url if ctx.author.avatar else None)

        await ctx.send(embed=embed)

    @commands.command(name="userinfo", aliases=["whois", "ui"], description="Displays detailed statistics for a user.")
    @has_tier(TIER_MEMBER)
    async def userinfo(self, ctx, member: FriendlyMember = None):
        member = member or ctx.author

        tier = get_user_tier(member)
        tier_names = {0: "No Access", 1: "Bot Member", 2: "Bot Mod", 3: "Bot Admin", 4: "Bot Controller"}
        tier_name = tier_names.get(tier, "Unknown")

        warnings_count = db.get_warning_count(ctx.guild.id, member.id)

        created_at = member.created_at.strftime('%Y-%m-%d')
        joined_at = member.joined_at.strftime('%Y-%m-%d') if member.joined_at else "N/A"

        roles = [role.mention for role in member.roles[1:]]
        roles_count = len(roles)
        roles_str = " ".join(roles[:15]) if roles else "No roles assigned"
        if roles_count > 15:
            roles_str += f" ...and {roles_count - 15} more roles"

        embed = discord.Embed(
            title=f"👤 User Dossier: {member.name}",
            color=member.top_role.color if member.top_role.color.value != 0 else discord.Color.blue(),
            timestamp=discord.utils.utcnow(),
        )
        if member.avatar:
            embed.set_thumbnail(url=member.avatar.url)

        embed.add_field(name="User ID", value=member.id, inline=True)
        embed.add_field(name="Top Role", value=member.top_role.mention, inline=True)
        embed.add_field(name="Permission Tier", value=f"**{tier_name}** (Tier {tier})", inline=True)
        embed.add_field(name="Account Created", value=f"`{created_at}`", inline=True)
        embed.add_field(name="Joined Server", value=f"`{joined_at}`", inline=True)
        embed.add_field(name="Logged Warnings", value=f"`{warnings_count}`", inline=True)
        embed.add_field(name="Is Bot?", value=f"`{member.bot}`", inline=True)
        embed.add_field(name=f"Assigned Roles ({roles_count})", value=embed_text(roles_str), inline=False)
        embed.set_footer(text=f"Requested by {ctx.author.name}", icon_url=ctx.author.avatar.url if ctx.author.avatar else None)

        await ctx.send(embed=embed)


    @commands.command(name="banner", description="Shows a member's banner, if they have one.")
    @has_tier(TIER_MEMBER)
    async def banner(self, ctx, member: FriendlyMember = None):
        member = member or ctx.author
        try:
            user = await self.bot.fetch_user(member.id)
        except discord.HTTPException:
            return await ctx.send("❌ Could not fetch that user's profile.")
        if not user.banner:
            return await ctx.send(f"❌ {member.display_name} does not have a banner.")
        embed = discord.Embed(title=f"{member.display_name}'s banner", color=discord.Color.blue())
        embed.set_image(url=user.banner.url)
        await ctx.send(embed=embed)

    @commands.command(name="channelinfo", aliases=["ci"], description="Shows details about a channel.")
    @has_tier(TIER_MEMBER)
    async def channelinfo(self, ctx, channel: discord.abc.GuildChannel = None):
        channel = channel or ctx.channel
        embed = discord.Embed(title=f"#{channel.name}", color=discord.Color.blurple())
        embed.add_field(name="ID", value=str(channel.id), inline=True)
        embed.add_field(name="Type", value=str(getattr(channel, "type", "unknown")), inline=True)
        created = getattr(channel, "created_at", None)
        if created:
            embed.add_field(name="Created", value=discord.utils.format_dt(created, "R"), inline=True)
        topic = getattr(channel, "topic", None)
        if topic:
            embed.add_field(name="Topic", value=truncate(topic, 300), inline=False)
        await ctx.send(embed=embed)

    @commands.command(name="id", description="Shows IDs for a user, role, or channel mention.")
    @has_tier(TIER_MEMBER)
    async def id_cmd(self, ctx, target: discord.Member | discord.Role | discord.abc.GuildChannel = None):
        target = target or ctx.author
        kind = type(target).__name__
        await ctx.send(f"🆔 **{getattr(target, 'name', target)}** (`{kind}`) ID: `{target.id}`")

    @commands.command(name="servericon", aliases=["icon"], description="Shows the server icon.")
    @has_tier(TIER_MEMBER)
    async def servericon(self, ctx):
        if not ctx.guild.icon:
            return await ctx.send("❌ This server has no icon.")
        embed = discord.Embed(title=f"{ctx.guild.name} icon", color=discord.Color.blurple())
        embed.set_image(url=ctx.guild.icon.url)
        await ctx.send(embed=embed)

    @commands.command(name="emojis", aliases=["emotes"], description="Lists custom server emojis.")
    @has_tier(TIER_MEMBER)
    async def emojis(self, ctx):
        if not ctx.guild.emojis:
            return await ctx.send("This server has no custom emojis.")
        listing = " ".join(str(e) for e in ctx.guild.emojis[:40])
        extra = f"\n…and {len(ctx.guild.emojis) - 40} more." if len(ctx.guild.emojis) > 40 else ""
        await ctx.send(f"**{len(ctx.guild.emojis)} emojis:**\n{listing}{extra}")

    @commands.command(
        name="remind", aliases=["reminder"],
        description="Reminds you later. Example: remind 10 minutes stretch",
        extras={"usage": "remind 10m text", "example": "remind 10 minutes stretch"},
    )
    @has_tier(TIER_MEMBER)
    async def remind(self, ctx, *, rest: str):
        try:
            delta, text = parse_duration_from_start(rest)
        except ValueError as e:
            return await ctx.send(f"❌ {e}")
        if not text:
            return await ctx.send("❌ What should I remind you about? Example: `remind 10 minutes stretch`.")
        seconds = int(delta.total_seconds())
        if seconds < 30:
            return await ctx.send("❌ Reminders must be at least 30 seconds.")
        if seconds > 60 * 60 * 24 * 30:
            return await ctx.send("❌ Reminders can be at most 30 days.")
        remind_at = (datetime.now(timezone.utc) + delta).isoformat()
        db.add_reminder(ctx.guild.id, ctx.channel.id, ctx.author.id, truncate(text, 500), remind_at)
        await ctx.send(f"⏰ I'll remind you in **{format_duration(delta)}**: {truncate(text, 200)}")

    @commands.command(
        name="perms",
        description="Shows a member's permissions in this channel.",
        extras={"usage": "perms [member]", "example": "perms alex"},
    )
    @has_tier(TIER_MEMBER)
    async def perms(self, ctx, member: FriendlyMember = None):
        member = member or ctx.author
        perms = ctx.channel.permissions_for(member)
        granted = [name.replace("_", " ") for name, value in perms if value]
        denied = [name.replace("_", " ") for name, value in perms if not value]
        embed = discord.Embed(title=f"Permissions · {member}", color=discord.Color.blurple())
        embed.add_field(name="Allowed", value=embed_text(", ".join(granted[:30]) or "None", 1000), inline=False)
        embed.add_field(name="Denied", value=embed_text(", ".join(denied[:20]) or "None", 1000), inline=False)
        await ctx.send(embed=embed)

    @commands.command(name="roles", description="Lists this server's roles.")
    @has_tier(TIER_MEMBER)
    async def roles(self, ctx):
        roles = [role for role in reversed(ctx.guild.roles) if not role.is_default()]
        if not roles:
            return await ctx.send("This server has no roles besides @everyone.")
        listing = ", ".join(role.mention for role in roles[:40])
        extra = f"\n…and {len(roles) - 40} more." if len(roles) > 40 else ""
        await ctx.send(f"**{len(roles)} roles:** {listing}{extra}")

    @commands.command(
        name="inrole",
        description="Lists members who have a role.",
        extras={"usage": "inrole @Role", "example": "inrole Bot Mod"},
    )
    @has_tier(TIER_MEMBER)
    async def inrole(self, ctx, role: FriendlyRole):
        members = [m.display_name for m in role.members[:30]]
        if not members:
            return await ctx.send(f"Nobody has {role.mention}.")
        extra = f"\n…and {len(role.members) - 30} more." if len(role.members) > 30 else ""
        await ctx.send(f"**{len(role.members)} in {role.mention}:** {', '.join(members)}{extra}")

    @commands.command(name="boosters", description="Lists current server boosters.")
    @has_tier(TIER_MEMBER)
    async def boosters(self, ctx):
        people = [m.mention for m in ctx.guild.premium_subscribers[:30]]
        if not people:
            return await ctx.send("This server has no boosters right now.")
        extra = f"\n…and {len(ctx.guild.premium_subscribers) - 30} more." if len(ctx.guild.premium_subscribers) > 30 else ""
        await ctx.send(f"**{ctx.guild.premium_subscription_count or 0} boosts:** {', '.join(people)}{extra}")

    @commands.command(name="oldest", description="Shows the longest-standing members.")
    @has_tier(TIER_MEMBER)
    async def oldest(self, ctx):
        members = [m for m in ctx.guild.members if m.joined_at]
        members.sort(key=lambda m: m.joined_at)
        lines = [
            f"{i}. {m.mention} · <t:{int(m.joined_at.timestamp())}:R>"
            for i, m in enumerate(members[:10], start=1)
        ]
        await ctx.send(embed=discord.Embed(
            title="Oldest members",
            description="\n".join(lines) or "No join dates available.",
            color=discord.Color.blurple(),
        ))

    @commands.command(name="youngest", description="Shows the newest members.")
    @has_tier(TIER_MEMBER)
    async def youngest(self, ctx):
        members = [m for m in ctx.guild.members if m.joined_at]
        members.sort(key=lambda m: m.joined_at, reverse=True)
        lines = [
            f"{i}. {m.mention} · <t:{int(m.joined_at.timestamp())}:R>"
            for i, m in enumerate(members[:10], start=1)
        ]
        await ctx.send(embed=discord.Embed(
            title="Newest members",
            description="\n".join(lines) or "No join dates available.",
            color=discord.Color.blurple(),
        ))

    @commands.command(
        name="firstmessage",
        description="Jumps to the first message in a channel.",
        extras={"usage": "firstmessage [#channel]", "example": "firstmessage #general"},
    )
    @has_tier(TIER_MEMBER)
    async def firstmessage(self, ctx, channel: discord.TextChannel = None):
        channel = channel or ctx.channel
        try:
            async for message in channel.history(limit=1, oldest_first=True):
                return await ctx.send(f"📜 First message in {channel.mention}: {message.jump_url}")
        except discord.Forbidden:
            return await ctx.send("❌ I can't read that channel's history.")
        await ctx.send("That channel has no messages I can see.")

    @commands.command(name="prefix", description="Shows the current command prefix.")
    @has_tier(TIER_MEMBER)
    async def prefix(self, ctx):
        prefix = live_prefix(self.bot)
        await ctx.send(f"The prefix is `{prefix}`. You can also mention me.")

    @commands.command(
        name="snowflake",
        description="Shows when a Discord ID was created.",
        extras={"usage": "snowflake 123456789", "example": "snowflake 123456789012345678"},
    )
    @has_tier(TIER_MEMBER)
    async def snowflake(self, ctx, snowflake: str):
        if not snowflake.isdigit():
            return await ctx.send("❌ Give a numeric Discord ID.")
        created = discord.utils.snowflake_time(int(snowflake))
        await ctx.send(f"❄️ `{snowflake}` was created <t:{int(created.timestamp())}:F> (<t:{int(created.timestamp())}:R>).")

    @commands.command(
        name="color",
        description="Shows a color from a name or hex code.",
        extras={"usage": "color red", "example": "color #5865F2"},
    )
    @has_tier(TIER_MEMBER)
    async def color(self, ctx, *, value: str):
        try:
            parsed = parse_color(value)
        except ValueError as e:
            return await ctx.send(f"❌ {e}")
        embed = discord.Embed(title=str(parsed), color=parsed)
        embed.description = f"`#{parsed.value:06X}`"
        await ctx.send(embed=embed)

    @commands.command(
        name="enlarge",
        description="Shows a large version of a custom emoji.",
        extras={"usage": "enlarge :emoji:", "example": "enlarge :blob:"},
    )
    @has_tier(TIER_MEMBER)
    async def enlarge(self, ctx, emoji: str):
        match = _CUSTOM_EMOJI_RE.search(emoji)
        if not match:
            return await ctx.send("❌ Give a custom emoji from this or another server.")
        animated = emoji.startswith("<a:")
        ext = "gif" if animated else "png"
        url = f"https://cdn.discordapp.com/emojis/{match.group(2)}.{ext}"
        embed = discord.Embed(title=match.group(1), color=discord.Color.blurple())
        embed.set_image(url=url)
        await ctx.send(embed=embed)

    @commands.command(
        name="calc",
        description="Evaluates a simple math expression.",
        extras={"usage": "calc 2+2*3", "example": "calc (10+5)/3"},
    )
    @has_tier(TIER_MEMBER)
    async def calc(self, ctx, *, expression: str):
        if len(expression) > 80:
            return await ctx.send("❌ Keep the expression under 80 characters.")
        try:
            result = _safe_calc(expression)
        except (ValueError, SyntaxError, TypeError, OverflowError):
            return await ctx.send("❌ I can only do numbers and + - * / ( ).")
        await ctx.send(f"🧮 `{expression}` = **{result}**")

    @commands.command(
        name="timestamp",
        description="Builds a Discord timestamp. Use `now` or a duration from now.",
        extras={"usage": "timestamp 2h", "example": "timestamp 1d"},
    )
    @has_tier(TIER_MEMBER)
    async def timestamp(self, ctx, *, when: str = "now"):
        if when.strip().lower() == "now":
            moment = datetime.now(timezone.utc)
        else:
            try:
                delta, leftover = parse_duration_from_start(when)
            except ValueError as e:
                return await ctx.send(f"❌ {e}")
            if leftover:
                return await ctx.send("❌ Use `now` or a duration like `2h`.")
            moment = datetime.now(timezone.utc) + delta
        unix = int(moment.timestamp())
        await ctx.send(
            f"<t:{unix}:F> · `<t:{unix}:F>`\n"
            f"<t:{unix}:R> · `<t:{unix}:R>`"
        )

    @commands.command(
        name="encode",
        description="Encodes text as base64, hex, or rot13.",
        extras={"usage": "encode base64 text", "example": "encode base64 hello"},
    )
    @has_tier(TIER_MEMBER)
    async def encode(self, ctx, mode: str, *, text: str):
        mode = mode.lower()
        if mode == "base64":
            out = base64.b64encode(text.encode("utf-8")).decode("ascii")
        elif mode == "hex":
            out = text.encode("utf-8").hex()
        elif mode == "rot13":
            out = codecs.encode(text, "rot_13")
        else:
            return await ctx.send("❌ Mode must be `base64`, `hex`, or `rot13`.")
        await ctx.send(f"```{truncate(out, 1900)}```")

    @commands.command(
        name="decode",
        description="Decodes text from base64, hex, or rot13.",
        extras={"usage": "decode base64 text", "example": "decode base64 aGVsbG8="},
    )
    @has_tier(TIER_MEMBER)
    async def decode(self, ctx, mode: str, *, text: str):
        mode = mode.lower()
        try:
            if mode == "base64":
                out = base64.b64decode(text.encode("ascii"), validate=True).decode("utf-8")
            elif mode == "hex":
                out = bytes.fromhex(text).decode("utf-8")
            elif mode == "rot13":
                out = codecs.decode(text, "rot_13")
            else:
                return await ctx.send("❌ Mode must be `base64`, `hex`, or `rot13`.")
        except Exception:
            return await ctx.send("❌ That text could not be decoded.")
        await ctx.send(f"```{truncate(out, 1900)}```")

    @commands.command(
        name="joined",
        description="Shows when a member joined this server.",
        extras={"usage": "joined [member]", "example": "joined alex"},
    )
    @has_tier(TIER_MEMBER)
    async def joined(self, ctx, member: FriendlyMember = None):
        member = member or ctx.author
        if member.joined_at is None:
            return await ctx.send(f"I don't have a join date for {member.mention}.")
        await ctx.send(
            f"{member.mention} joined <t:{int(member.joined_at.timestamp())}:F> "
            f"(<t:{int(member.joined_at.timestamp())}:R>)."
        )

    @commands.command(name="serverbanner", description="Shows the server banner.")
    @has_tier(TIER_MEMBER)
    async def serverbanner(self, ctx):
        if not ctx.guild.banner:
            return await ctx.send("❌ This server has no banner.")
        embed = discord.Embed(title=f"{ctx.guild.name} banner", color=discord.Color.blurple())
        embed.set_image(url=ctx.guild.banner.url)
        await ctx.send(embed=embed)


def setup(bot):
    bot.add_cog(Utility(bot))
