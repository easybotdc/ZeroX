import discord
from discord.ext import commands
from database import get_db
from utils.permissions import (
    has_tier, is_moderatable, bot_can_moderate,
    TIER_MEMBER, TIER_MOD, TIER_ADMIN,
)
from datetime import datetime, timezone, timedelta

from utils.helpers import (
    parse_duration_from_start, parse_seconds, format_duration,
    truncate, embed_text, live_prefix, with_prefix,
)
from utils.converters import FriendlyMember

db = get_db()

MAX_TIMEOUT = timedelta(days=28)


async def log_mod_action(guild: discord.Guild, embed: discord.Embed):
    """Posts moderation logs to the configured mod-log channel."""
    channel_id = db.get_mod_log_channel(guild.id)
    channel = guild.get_channel(channel_id) if channel_id else None
    if not channel:
        channel = discord.utils.get(guild.text_channels, name="reports")
    if channel:
        try:
            await channel.send(embed=embed)
        except (discord.Forbidden, discord.HTTPException):
            pass


def hierarchy_error(member: discord.Member) -> discord.Embed:
    return discord.Embed(
        title="❌ Hierarchy Violation",
        description=f"You do not have permission to moderate {member.mention}.",
        color=discord.Color.red(),
    )


def bot_hierarchy_error(member: discord.Member) -> discord.Embed:
    return discord.Embed(
        title="❌ I Can't Do That",
        description=(
            f"My highest role is not above {member.mention}'s highest role, "
            "so Discord won't let me moderate them. Move my role higher."
        ),
        color=discord.Color.red(),
    )


class Moderation(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def _check_moderatable(self, ctx, member: discord.Member) -> bool:
        if not is_moderatable(ctx.author, member):
            await ctx.send(embed=hierarchy_error(member))
            return False
        if not bot_can_moderate(ctx.guild, member):
            await ctx.send(embed=bot_hierarchy_error(member))
            return False
        return True

    @commands.command(
        name="kick", aliases=["boot"], description="Kicks a member from the server.",
        extras={"usage": "kick @user [reason]", "example": "kick alex being rude"},
    )
    @has_tier(TIER_MOD)
    async def kick(self, ctx, member: FriendlyMember, *, reason: str = "No reason provided"):
        if not await self._check_moderatable(ctx, member):
            return

        try:
            await member.kick(reason=f"Kicked by {ctx.author.name}: {reason}")
            embed = discord.Embed(
                title="👢 Member Kicked",
                description=f"{member.mention} was kicked by {ctx.author.mention}.",
                color=discord.Color.orange(),
            )
            embed.add_field(name="Reason", value=embed_text(reason))
            embed.set_footer(text=f"User ID: {member.id}")
            await ctx.send(embed=embed)
            await log_mod_action(ctx.guild, embed)
        except discord.Forbidden:
            await ctx.send("❌ I do not have permission to kick this member.")
        except discord.HTTPException as e:
            await ctx.send(f"❌ Could not kick that member: `{e}`")

    @commands.command(
        name="ban", description="Bans a member from the server.",
        extras={"usage": "ban @user [reason]", "example": "ban alex raid"},
    )
    @has_tier(TIER_ADMIN)
    async def ban(self, ctx, member: FriendlyMember, *, reason: str = "No reason provided"):
        if not await self._check_moderatable(ctx, member):
            return

        try:
            await member.ban(reason=f"Banned by {ctx.author.name}: {reason}", delete_message_seconds=86400)
            embed = discord.Embed(
                title="🔨 Member Banned",
                description=f"{member.mention} was banned by {ctx.author.mention}.",
                color=discord.Color.red(),
            )
            embed.add_field(name="Reason", value=embed_text(reason))
            embed.set_footer(text=f"User ID: {member.id}")
            await ctx.send(embed=embed)
            await log_mod_action(ctx.guild, embed)
        except discord.Forbidden:
            await ctx.send("❌ I do not have permission to ban this member.")
        except discord.HTTPException as e:
            await ctx.send(f"❌ Could not ban that member: `{e}`")

    @commands.command(
        name="unban", description="Unbans a user from the server by username or ID.",
        extras={"usage": "unban <name or id>", "example": "unban 123456789012345678"},
    )
    @has_tier(TIER_ADMIN)
    async def unban(self, ctx, *, user_info: str):
        user_info = user_info.strip()
        if user_info.isdigit():
            try:
                await ctx.guild.unban(
                    discord.Object(id=int(user_info)),
                    reason=f"Unbanned by {ctx.author.name}",
                )
                embed = discord.Embed(
                    title="🔓 Member Unbanned",
                    description=f"Unbanned `{user_info}` by {ctx.author.mention}.",
                    color=discord.Color.green(),
                )
                embed.set_footer(text=f"User ID: {user_info}")
                await ctx.send(embed=embed)
                await log_mod_action(ctx.guild, embed)
                return
            except discord.NotFound:
                return await ctx.send("❌ That user ID is not banned.")
            except discord.Forbidden:
                return await ctx.send("❌ I do not have permission to unban this user.")

        query = user_info.lower()
        exact = None
        partial = []
        async for entry in ctx.guild.bans():
            name = entry.user.name.lower()
            if name == query or str(entry.user.id) == query:
                exact = entry
                break
            if query in name:
                partial.append(entry)

        ban_entry = exact
        if ban_entry is None and len(partial) == 1:
            ban_entry = partial[0]
        elif ban_entry is None and len(partial) > 1:
            names = ", ".join(entry.user.name for entry in partial[:5])
            return await ctx.send(f"❌ Several banned users match `{user_info}`: {names}. Use their ID.")

        if not ban_entry:
            return await ctx.send(embed=discord.Embed(
                title="❌ User Not Found",
                description=f"Could not find a banned user matching `{user_info}`.",
                color=discord.Color.red(),
            ))

        try:
            await ctx.guild.unban(ban_entry.user, reason=f"Unbanned by {ctx.author.name}")
            embed = discord.Embed(
                title="🔓 Member Unbanned",
                description=f"{ban_entry.user.mention} was unbanned by {ctx.author.mention}.",
                color=discord.Color.green(),
            )
            embed.set_footer(text=f"User ID: {ban_entry.user.id}")
            await ctx.send(embed=embed)
            await log_mod_action(ctx.guild, embed)
        except discord.Forbidden:
            await ctx.send("❌ I do not have permission to unban this user.")

    @commands.command(
        name="mute", description="Mutes a member (Muted role, no 28-day cap). Defaults to 10 minutes.",
        extras={"usage": "mute @user [10m] [reason]", "example": "mute alex 2 hours spam"},
    )
    @has_tier(TIER_MOD)
    async def mute(self, ctx, member: FriendlyMember, *, rest: str = "10m"):
        if not await self._check_moderatable(ctx, member):
            return

        try:
            duration_delta, reason = parse_duration_from_start(rest or "10m")
        except ValueError as e:
            guess = (rest or "").strip()
            if guess.lower().startswith("for "):
                guess = guess[4:].strip()
            if guess[:1].isdigit():
                return await ctx.send(embed=discord.Embed(
                    title="❌ Invalid Duration", description=str(e), color=discord.Color.red(),
                ))
            duration_delta, reason = parse_duration_from_start("10m")[0], (rest or "").strip()
        reason = reason or "No reason provided"
        duration_label = format_duration(duration_delta)

        muted_role_id = db.get_muted_role(ctx.guild.id)
        muted_role = ctx.guild.get_role(muted_role_id) if muted_role_id else None
        if not muted_role:
            muted_role = discord.utils.get(ctx.guild.roles, name="Muted")

        if not muted_role:
            try:
                muted_role = await ctx.guild.create_role(name="Muted", reason="ZeroX Mute: Auto-creating muted role.")
                for channel in ctx.guild.channels:
                    try:
                        if isinstance(channel, discord.VoiceChannel):
                            await channel.set_permissions(muted_role, speak=False, send_messages=False)
                        else:
                            await channel.set_permissions(muted_role, send_messages=False, add_reactions=False)
                    except discord.Forbidden:
                        pass
            except discord.Forbidden:
                return await ctx.send("❌ I do not have permission to create the 'Muted' role.")
        db.set_muted_role(ctx.guild.id, muted_role.id)

        try:
            await member.add_roles(muted_role, reason=f"Muted by {ctx.author.name} for {duration_label}: {reason}")
            unmute_at = (datetime.now(timezone.utc) + duration_delta).isoformat()
            db.add_mute(ctx.guild.id, member.id, unmute_at)

            embed = discord.Embed(
                title="🔇 Member Muted",
                description=f"{member.mention} was muted by {ctx.author.mention} for `{duration_label}`.",
                color=discord.Color.orange(),
            )
            embed.add_field(name="Reason", value=embed_text(reason))
            embed.set_footer(text=f"User ID: {member.id}")
            await ctx.send(embed=embed)
            await log_mod_action(ctx.guild, embed)
        except discord.Forbidden:
            await ctx.send("❌ I do not have permission to add the 'Muted' role to this member.")
        except discord.HTTPException as e:
            await ctx.send(f"❌ Could not mute that member: `{e}`")

    @commands.command(
        name="unmute", description="Unmutes a member.",
        extras={"usage": "unmute @user", "example": "unmute alex"},
    )
    @has_tier(TIER_MOD)
    async def unmute(self, ctx, member: FriendlyMember):
        muted_role_id = db.get_muted_role(ctx.guild.id)
        muted_role = ctx.guild.get_role(muted_role_id) if muted_role_id else None
        if not muted_role:
            muted_role = discord.utils.get(ctx.guild.roles, name="Muted")

        if not muted_role or muted_role not in member.roles:
            return await ctx.send(f"❌ {member.mention} is not muted.")

        try:
            await member.remove_roles(muted_role, reason=f"Unmuted by {ctx.author.name}")
            db.remove_mute(ctx.guild.id, member.id)

            embed = discord.Embed(
                title="🔊 Member Unmuted",
                description=f"{member.mention} was unmuted by {ctx.author.mention}.",
                color=discord.Color.green(),
            )
            embed.set_footer(text=f"User ID: {member.id}")
            await ctx.send(embed=embed)
            await log_mod_action(ctx.guild, embed)
        except discord.Forbidden:
            await ctx.send("❌ I do not have permission to remove the 'Muted' role from this member.")

    @commands.command(
        name="timeout", aliases=["to", "tm"],
        description="Times out a member (max 28 days). Defaults to 10 minutes.",
        extras={"usage": "timeout @user [10m] [reason]", "example": "timeout alex 10 minutes spam"},
    )
    @has_tier(TIER_MOD)
    async def timeout(self, ctx, member: FriendlyMember, *, rest: str = "10m"):
        if not await self._check_moderatable(ctx, member):
            return

        try:
            duration_delta, reason = parse_duration_from_start(rest or "10m")
        except ValueError as e:
            guess = (rest or "").strip()
            if guess.lower().startswith("for "):
                guess = guess[4:].strip()
            if guess[:1].isdigit():
                return await ctx.send(embed=discord.Embed(
                    title="❌ Invalid Duration", description=str(e), color=discord.Color.red(),
                ))
            duration_delta, reason = parse_duration_from_start("10m")[0], (rest or "").strip()
        reason = reason or "No reason provided"
        duration_label = format_duration(duration_delta)

        if duration_delta > MAX_TIMEOUT:
            return await ctx.send(
                with_prefix(
                    "❌ Discord timeouts cannot exceed 28 days. Use `!mute` for longer durations.",
                    live_prefix(self.bot),
                )
            )

        try:
            until = datetime.now(timezone.utc) + duration_delta
            await member.timeout(until, reason=f"Timeout by {ctx.author.name}: {reason}")

            embed = discord.Embed(
                title="⏳ Member Timed Out",
                description=f"{member.mention} was timed out by {ctx.author.mention} for `{duration_label}`.",
                color=discord.Color.orange(),
            )
            embed.add_field(name="Reason", value=embed_text(reason))
            embed.set_footer(text=f"User ID: {member.id}")
            await ctx.send(embed=embed)
            await log_mod_action(ctx.guild, embed)
        except discord.Forbidden:
            await ctx.send("❌ I do not have permission to timeout this member.")
        except discord.HTTPException as e:
            await ctx.send(f"❌ Could not timeout that member: `{e}`")

    @commands.command(
        name="untimeout", aliases=["unto"], description="Removes a native Discord timeout from a member.",
        extras={"usage": "untimeout @user", "example": "untimeout alex"},
    )
    @has_tier(TIER_MOD)
    async def untimeout(self, ctx, member: FriendlyMember):
        if not member.timed_out:
            return await ctx.send(f"❌ {member.mention} is not currently timed out.")

        try:
            await member.timeout(None, reason=f"Timeout removed by {ctx.author.name}")
            embed = discord.Embed(
                title="⏳ Timeout Removed",
                description=f"Timeout for {member.mention} was removed by {ctx.author.mention}.",
                color=discord.Color.green(),
            )
            embed.set_footer(text=f"User ID: {member.id}")
            await ctx.send(embed=embed)
            await log_mod_action(ctx.guild, embed)
        except discord.Forbidden:
            await ctx.send("❌ I do not have permission to remove timeout from this member.")

    @commands.command(
        name="warn", description="Issues a warning to a member and logs it.",
        extras={"usage": "warn @user [reason]", "example": "warn alex spam"},
    )
    @has_tier(TIER_MOD)
    async def warn(self, ctx, member: FriendlyMember, *, reason: str = "No reason provided"):
        if not is_moderatable(ctx.author, member):
            return await ctx.send(embed=hierarchy_error(member))

        warn_count = db.add_warning(
            guild_id=ctx.guild.id, user_id=member.id, reason=reason, moderator_id=ctx.author.id
        )

        embed = discord.Embed(
            title="⚠️ Member Warned",
            description=f"{member.mention} was warned by {ctx.author.mention}.\n**Total Warnings:** `{warn_count}`",
            color=discord.Color.yellow(),
        )
        embed.add_field(name="Reason", value=embed_text(reason))
        embed.set_footer(text=f"User ID: {member.id}")
        await ctx.send(embed=embed)
        await log_mod_action(ctx.guild, embed)

        settings = db.get_automod_settings(ctx.guild.id)
        if warn_count == settings["timeout_threshold"] and bot_can_moderate(ctx.guild, member):
            try:
                await member.timeout(
                    datetime.now(timezone.utc) + timedelta(minutes=10),
                    reason="Auto-mod: warning threshold reached.",
                )
                await ctx.send(f"⚠️ {member.mention} has been auto-timed out for 10 minutes ({warn_count} warnings).")
            except discord.Forbidden:
                pass
        elif warn_count >= settings["kick_threshold"] and bot_can_moderate(ctx.guild, member):
            try:
                await member.kick(reason="Auto-mod: warning threshold reached.")
                await ctx.send(f"🚨 {member.mention} has been auto-kicked ({warn_count} warnings).")
            except discord.Forbidden:
                pass

    @commands.command(
        name="warnings", aliases=["warns", "warnlist"], description="Displays all warnings for a member.",
        extras={"usage": "warnings @user", "example": "warnings alex"},
    )
    @has_tier(TIER_MOD)
    async def warnings(self, ctx, member: FriendlyMember):
        warnings_list = db.get_warnings(ctx.guild.id, member.id)

        embed = discord.Embed(
            title=f"⚠️ Warnings for {member.name}",
            description=f"Total warning records: `{len(warnings_list)}`",
            color=discord.Color.yellow(),
        )

        if not warnings_list:
            embed.description = f"{member.mention} has zero warning records."
        else:
            for i, warn in enumerate(warnings_list[:10], 1):
                mod = ctx.guild.get_member(warn["moderator_id"])
                mod_name = mod.mention if mod else f"ID: {warn['moderator_id']}"
                embed.add_field(
                    name=f"{i}. Warning ID: {warn['warn_id']}",
                    value=f"**Reason:** {embed_text(warn['reason'], 800)}\n**Moderator:** {mod_name}\n**Date:** {warn['timestamp']}",
                    inline=False,
                )
            if len(warnings_list) > 10:
                embed.set_footer(text=f"Showing 10 of {len(warnings_list)} warnings.")

        await ctx.send(embed=embed)

    @commands.command(
        name="clearwarnings", aliases=["clearwarns"], description="Clears all warnings for a member.",
        extras={"usage": "clearwarnings @user", "example": "clearwarnings alex"},
    )
    @has_tier(TIER_ADMIN)
    async def clearwarnings(self, ctx, member: FriendlyMember):
        cleared_count = db.clear_warnings(ctx.guild.id, member.id)
        embed = discord.Embed(
            title="🧹 Warnings Cleared",
            description=f"Cleared `{cleared_count}` warnings for {member.mention}.",
            color=discord.Color.green(),
        )
        embed.set_footer(text=f"User ID: {member.id}")
        await ctx.send(embed=embed)
        await log_mod_action(ctx.guild, embed)

    @commands.command(
        name="report", description="Reports a member to server staff.",
        extras={"usage": "report @user <reason>", "example": "report alex harassment"},
    )
    @has_tier(TIER_MEMBER)
    async def report(self, ctx, member: FriendlyMember, *, reason: str):
        if member.id == ctx.author.id:
            return await ctx.send("❌ You cannot report yourself.")

        report_id = db.add_report(ctx.guild.id, ctx.author.id, member.id, reason)

        channel_id = db.get_report_channel(ctx.guild.id)
        reports_channel = ctx.guild.get_channel(channel_id) if channel_id else None
        if not reports_channel:
            reports_channel = discord.utils.get(ctx.guild.text_channels, name="reports")

        if reports_channel:
            log_embed = discord.Embed(
                title=f"📩 New Member Report (#{report_id})",
                color=discord.Color.dark_red(),
                timestamp=discord.utils.utcnow(),
            )
            log_embed.add_field(name="Reported User", value=f"{member.mention} ({member.name})", inline=True)
            log_embed.add_field(name="Reporter", value=f"{ctx.author.mention} ({ctx.author.name})", inline=True)
            log_embed.add_field(name="Reason", value=embed_text(reason), inline=False)
            log_embed.add_field(name="Channel", value=ctx.channel.mention, inline=True)
            log_embed.set_footer(text=f"Resolve with {live_prefix(self.bot)}resolvereport {report_id}")
            try:
                await reports_channel.send(embed=log_embed)
            except discord.Forbidden:
                pass
        else:
            await ctx.send("⚠️ No reports channel is configured; this report was only saved to the database.")

        try:
            await ctx.message.delete()
        except discord.Forbidden:
            pass

        await ctx.send(f"✅ Thank you, your report against {member.name} has been submitted (`#{report_id}`).", delete_after=5)

    @commands.command(name="reports", description="Lists open (unresolved) reports.")
    @has_tier(TIER_MOD)
    async def reports(self, ctx):
        open_reports = db.get_open_reports(ctx.guild.id)
        if not open_reports:
            return await ctx.send("✅ No open reports.")

        embed = discord.Embed(title="📋 Open Reports", color=discord.Color.dark_red())
        for report_id, reporter_id, target_id, reason, created_at in open_reports[:15]:
            embed.add_field(
                name=f"#{report_id} • {created_at}",
                value=embed_text(f"<@{reporter_id}> → <@{target_id}>\n{reason}"),
                inline=False,
            )
        if len(open_reports) > 15:
            embed.set_footer(text=f"Showing 15 of {len(open_reports)} open reports.")
        await ctx.send(embed=embed)

    @commands.command(
        name="resolvereport", aliases=["closereport", "rresolve", "closereports"],
        description="Marks a report as resolved.",
        extras={"usage": "resolvereport <id>", "example": "resolvereport 3"},
    )
    @has_tier(TIER_MOD)
    async def resolvereport(self, ctx, report_id: int):
        if db.resolve_report(ctx.guild.id, report_id, ctx.author.id):
            await ctx.send(f"✅ Report `#{report_id}` marked as resolved.")
        else:
            await ctx.send(f"❌ Report `#{report_id}` not found or already resolved.")

    @commands.command(
        name="slowmode", aliases=["sm"],
        description="Sets slowmode. Use `off` to disable. Defaults to this channel.",
        extras={"usage": "slowmode 10s [#channel]", "example": "slowmode off"},
    )
    @has_tier(TIER_MOD)
    async def slowmode(self, ctx, *, spec: str = ""):
        channel = ctx.channel
        delay = spec.strip()
        if ctx.message.channel_mentions:
            channel = ctx.message.channel_mentions[0]
            for mention in (channel.mention, f"<#{channel.id}>"):
                delay = delay.replace(mention, "")
            delay = delay.strip()

        if not isinstance(channel, (discord.TextChannel, discord.Thread, discord.ForumChannel)):
            return await ctx.send("❌ Slowmode only works in text channels.")

        if not delay:
            current = getattr(channel, "slowmode_delay", 0) or 0
            if current:
                return await ctx.send(f"🐢 Slowmode in {channel.mention} is **{current}s**. Use `{live_prefix(self.bot)}slowmode off` to disable.")
            return await ctx.send(f"🐢 Slowmode is off in {channel.mention}. Example: `{live_prefix(self.bot)}slowmode 10s`.")

        try:
            seconds = parse_seconds(delay, maximum=21600)
        except ValueError as e:
            return await ctx.send(f"❌ {e}")
        try:
            await channel.edit(slowmode_delay=seconds)
            if seconds == 0:
                await ctx.send(f"✅ Slowmode disabled in {channel.mention}.")
            else:
                await ctx.send(f"✅ Slowmode set to `{seconds}s` in {channel.mention}.")
        except discord.Forbidden:
            await ctx.send("❌ I do not have permission to edit that channel.")

    @commands.command(
        name="purge",
        aliases=["clear", "prune"],
        description="Deletes up to 100 recent, non-pinned messages.",
        extras={"usage": "purge [10]", "example": "purge 25"},
    )
    @has_tier(TIER_MOD)
    @commands.cooldown(1, 3, commands.BucketType.channel)
    async def purge(self, ctx, amount: str = "10"):
        if not isinstance(ctx.channel, discord.TextChannel):
            return await ctx.send("❌ This command only works in a text channel.")
        if amount.lower() in ("all", "max"):
            amount = 100
        else:
            if not amount.isdigit():
                return await ctx.send("❌ Choose an amount between 1 and 100, or `all`.")
            amount = int(amount)
        if amount < 1 or amount > 100:
            return await ctx.send("❌ Choose an amount between 1 and 100.")

        try:
            deleted = await ctx.channel.purge(
                limit=amount + 1,
                check=lambda message: not message.pinned,
                reason=f"Purged by {ctx.author}",
            )
            deleted_count = max(0, len(deleted) - 1)
            notice = await ctx.send(f"🧹 Deleted **{deleted_count}** message(s).")
            await notice.delete(delay=4)
        except discord.Forbidden:
            await ctx.send("❌ I need **Manage Messages** to purge this channel.")
        except discord.HTTPException:
            await ctx.send(
                "❌ Discord could not delete those messages. Messages older than 14 days "
                "cannot be bulk deleted."
            )

    @commands.command(name="lock", description="Locks a channel (denies @everyone send permission).")
    @has_tier(TIER_MOD)
    async def lock(self, ctx, channel: discord.TextChannel = None):
        channel = channel or ctx.channel
        try:
            await channel.set_permissions(ctx.guild.default_role, send_messages=False)
            await ctx.send(f"🔒 Locked {channel.mention}.")
        except discord.Forbidden:
            await ctx.send("❌ I do not have permission to edit that channel.")

    @commands.command(name="unlock", description="Unlocks a previously locked channel.")
    @has_tier(TIER_MOD)
    async def unlock(self, ctx, channel: discord.TextChannel = None):
        channel = channel or ctx.channel
        try:
            overwrite = channel.overwrites_for(ctx.guild.default_role)
            overwrite.send_messages = None
            await channel.set_permissions(ctx.guild.default_role, overwrite=overwrite)
            await ctx.send(f"🔓 Unlocked {channel.mention}.")
        except discord.Forbidden:
            await ctx.send("❌ I do not have permission to edit that channel.")

    @commands.command(
        name="nick", aliases=["nickname"], description="Sets or clears a member's nickname.",
        extras={"usage": "nick @user [name]", "example": "nick alex reset"},
    )
    @has_tier(TIER_MOD)
    async def nick(self, ctx, member: FriendlyMember, *, nickname: str = None):
        if member.id != ctx.author.id and not await self._check_moderatable(ctx, member):
            return
        nickname = nickname.strip() if nickname else None
        if nickname == "reset" or nickname == "clear":
            nickname = None
        if nickname and len(nickname) > 32:
            return await ctx.send("❌ Nicknames can be at most 32 characters.")
        try:
            await member.edit(nick=nickname, reason=f"Nickname changed by {ctx.author}")
            if nickname:
                await ctx.send(f"✅ Set {member.mention}'s nickname to **{nickname}**.")
            else:
                await ctx.send(f"✅ Cleared {member.mention}'s nickname.")
        except discord.Forbidden:
            await ctx.send("❌ I cannot change that nickname. Move my role higher.")

    @commands.command(name="pin", description="Pins a message by ID, or the message you reply to.")
    @has_tier(TIER_MOD)
    async def pin(self, ctx, message_id: int = None):
        target = None
        if ctx.message.reference and ctx.message.reference.message_id:
            try:
                target = await ctx.channel.fetch_message(ctx.message.reference.message_id)
            except (discord.NotFound, discord.HTTPException):
                pass
        if target is None and message_id:
            try:
                target = await ctx.channel.fetch_message(message_id)
            except (discord.NotFound, discord.HTTPException):
                return await ctx.send("❌ Message not found in this channel.")
        if target is None:
            return await ctx.send(with_prefix("❌ Reply to a message or give a message ID. Example: `!pin` (as a reply).", live_prefix(self.bot)))
        try:
            await target.pin(reason=f"Pinned by {ctx.author}")
            await ctx.send("📌 Pinned that message.")
        except discord.Forbidden:
            await ctx.send("❌ I need **Manage Messages** to pin.")
        except discord.HTTPException as e:
            await ctx.send(f"❌ Could not pin that message: `{e}`")

    @commands.command(name="unpin", description="Unpins a message by ID, or the message you reply to.")
    @has_tier(TIER_MOD)
    async def unpin(self, ctx, message_id: int = None):
        target = None
        if ctx.message.reference and ctx.message.reference.message_id:
            try:
                target = await ctx.channel.fetch_message(ctx.message.reference.message_id)
            except (discord.NotFound, discord.HTTPException):
                pass
        if target is None and message_id:
            try:
                target = await ctx.channel.fetch_message(message_id)
            except (discord.NotFound, discord.HTTPException):
                return await ctx.send("❌ Message not found in this channel.")
        if target is None:
            return await ctx.send("❌ Reply to a pinned message or give a message ID.")
        try:
            await target.unpin(reason=f"Unpinned by {ctx.author}")
            await ctx.send("📌 Unpinned that message.")
        except discord.Forbidden:
            await ctx.send("❌ I need **Manage Messages** to unpin.")

    @commands.command(name="hide", description="Hides a channel from @everyone.")
    @has_tier(TIER_MOD)
    async def hide(self, ctx, channel: discord.TextChannel = None):
        channel = channel or ctx.channel
        try:
            await channel.set_permissions(ctx.guild.default_role, view_channel=False)
            await ctx.send(f"🙈 Hidden {channel.mention} from @everyone.")
        except discord.Forbidden:
            await ctx.send("❌ I do not have permission to edit that channel.")

    @commands.command(name="unhide", description="Unhides a previously hidden channel.")
    @has_tier(TIER_MOD)
    async def unhide(self, ctx, channel: discord.TextChannel = None):
        channel = channel or ctx.channel
        try:
            overwrite = channel.overwrites_for(ctx.guild.default_role)
            overwrite.view_channel = None
            await channel.set_permissions(ctx.guild.default_role, overwrite=overwrite)
            await ctx.send(f"👀 Unhidden {channel.mention}.")
        except discord.Forbidden:
            await ctx.send("❌ I do not have permission to edit that channel.")

    @commands.command(name="snipe", description="Shows the last deleted message in this channel.")
    @has_tier(TIER_MOD)
    async def snipe(self, ctx):
        data = getattr(self.bot, "snipe_cache", {}).get(ctx.channel.id)
        if not data:
            return await ctx.send("Nothing to snipe in this channel.")
        embed = discord.Embed(
            title="🎯 Sniped message",
            description=truncate(data["content"], 1000),
            color=discord.Color.orange(),
            timestamp=data["created_at"],
        )
        embed.set_author(name=data["author"])
        if data.get("attachment"):
            embed.add_field(name="Attachment", value=data["attachment"], inline=False)
        await ctx.send(embed=embed)

    @commands.command(
        name="editsnipe",
        description="Shows the last edited message in this channel.",
    )
    @has_tier(TIER_MOD)
    async def editsnipe(self, ctx):
        data = getattr(self.bot, "editsnipe_cache", {}).get(ctx.channel.id)
        if not data:
            return await ctx.send("Nothing to editsnipe in this channel.")
        embed = discord.Embed(
            title="✏️ Last edit",
            color=discord.Color.orange(),
            timestamp=data.get("created_at") or datetime.now(timezone.utc),
        )
        embed.add_field(name="Before", value=truncate(data["before"], 500), inline=False)
        embed.add_field(name="After", value=truncate(data["after"], 500), inline=False)
        embed.set_author(name=data["author"])
        await ctx.send(embed=embed)

    @commands.command(
        name="softban",
        description="Bans then unbans a member to wipe recent messages.",
        extras={"usage": "softban @user [reason]", "example": "softban alex raid"},
    )
    @has_tier(TIER_ADMIN)
    async def softban(self, ctx, member: FriendlyMember, *, reason: str = "No reason provided"):
        if not await self._check_moderatable(ctx, member):
            return
        try:
            await member.ban(
                reason=f"Softbanned by {ctx.author.name}: {reason}",
                delete_message_seconds=86400,
            )
            try:
                await ctx.guild.unban(discord.Object(id=member.id), reason=f"Softban complete ({ctx.author})")
            except discord.HTTPException:
                return await ctx.send(
                    f"⚠️ Banned {member.mention}, but I could not unban them to finish the softban. Unban them manually."
                )
            embed = discord.Embed(
                title="🧹 Member Softbanned",
                description=f"{member.mention} was softbanned by {ctx.author.mention}.",
                color=discord.Color.orange(),
            )
            embed.add_field(name="Reason", value=embed_text(reason))
            await ctx.send(embed=embed)
            await log_mod_action(ctx.guild, embed)
        except discord.Forbidden:
            await ctx.send("❌ I do not have permission to softban this member.")
        except discord.HTTPException as e:
            await ctx.send(f"❌ Could not softban that member: `{e}`")

    @commands.command(
        name="idban",
        description="Bans a user by Discord ID, even if they left.",
        extras={"usage": "idban 123456789 [reason]", "example": "idban 123456789 raid"},
    )
    @has_tier(TIER_ADMIN)
    async def idban(self, ctx, user_id: str, *, reason: str = "No reason provided"):
        if not user_id.isdigit():
            return await ctx.send("❌ Give a numeric user ID.")
        target_id = int(user_id)
        member = ctx.guild.get_member(target_id)
        if member and not await self._check_moderatable(ctx, member):
            return
        try:
            await ctx.guild.ban(
                discord.Object(id=target_id),
                reason=f"ID-banned by {ctx.author.name}: {reason}",
                delete_message_seconds=86400,
            )
            embed = discord.Embed(
                title="🔨 User ID-Banned",
                description=f"`{target_id}` was banned by {ctx.author.mention}.",
                color=discord.Color.red(),
            )
            embed.add_field(name="Reason", value=embed_text(reason))
            await ctx.send(embed=embed)
            await log_mod_action(ctx.guild, embed)
        except discord.Forbidden:
            await ctx.send("❌ I do not have permission to ban that user.")
        except discord.HTTPException as e:
            await ctx.send(f"❌ Could not ban that ID: `{e}`")

    @commands.command(
        name="unwarn",
        description="Deletes one warning by ID.",
        extras={"usage": "unwarn 3", "example": "unwarn 3"},
    )
    @has_tier(TIER_MOD)
    async def unwarn(self, ctx, warn_id: int):
        if not db.delete_warning(ctx.guild.id, warn_id):
            return await ctx.send("❌ That warning was not found.")
        embed = discord.Embed(
            title="⚠️ Warning Removed",
            description=f"Warning `{warn_id}` was removed by {ctx.author.mention}.",
            color=discord.Color.green(),
        )
        await ctx.send(embed=embed)
        await log_mod_action(ctx.guild, embed)

    async def _voice_member(self, ctx, member: discord.Member):
        if not await self._check_moderatable(ctx, member):
            return None
        if member.voice is None or member.voice.channel is None:
            await ctx.send(f"❌ {member.mention} is not in a voice channel.")
            return None
        return member

    @commands.command(
        name="voicekick",
        description="Disconnects a member from voice.",
        extras={"usage": "voicekick @user", "example": "voicekick alex"},
    )
    @has_tier(TIER_MOD)
    async def voicekick(self, ctx, member: FriendlyMember):
        member = await self._voice_member(ctx, member)
        if not member:
            return
        try:
            await member.move_to(None, reason=f"Voice-kicked by {ctx.author}")
            await ctx.send(f"🔇 Disconnected {member.mention} from voice.")
        except discord.Forbidden:
            await ctx.send("❌ I need **Move Members** to disconnect people.")
        except discord.HTTPException as e:
            await ctx.send(f"❌ Could not disconnect them: `{e}`")

    @commands.command(
        name="voicemute",
        description="Server-mutes a member in voice.",
        extras={"usage": "voicemute @user", "example": "voicemute alex"},
    )
    @has_tier(TIER_MOD)
    async def voicemute(self, ctx, member: FriendlyMember):
        member = await self._voice_member(ctx, member)
        if not member:
            return
        try:
            await member.edit(mute=True, reason=f"Voice-muted by {ctx.author}")
            await ctx.send(f"🔇 Voice-muted {member.mention}.")
        except discord.Forbidden:
            await ctx.send("❌ I need **Mute Members** for that.")
        except discord.HTTPException as e:
            await ctx.send(f"❌ Could not voice-mute them: `{e}`")

    @commands.command(
        name="voiceunmute",
        description="Removes a server voice mute.",
        extras={"usage": "voiceunmute @user", "example": "voiceunmute alex"},
    )
    @has_tier(TIER_MOD)
    async def voiceunmute(self, ctx, member: FriendlyMember):
        if not await self._check_moderatable(ctx, member):
            return
        try:
            await member.edit(mute=False, reason=f"Voice-unmuted by {ctx.author}")
            await ctx.send(f"🔊 Voice-unmuted {member.mention}.")
        except discord.Forbidden:
            await ctx.send("❌ I need **Mute Members** for that.")
        except discord.HTTPException as e:
            await ctx.send(f"❌ Could not voice-unmute them: `{e}`")

    @commands.command(
        name="deafen",
        description="Server-deafens a member in voice.",
        extras={"usage": "deafen @user", "example": "deafen alex"},
    )
    @has_tier(TIER_MOD)
    async def deafen(self, ctx, member: FriendlyMember):
        member = await self._voice_member(ctx, member)
        if not member:
            return
        try:
            await member.edit(deafen=True, reason=f"Deafened by {ctx.author}")
            await ctx.send(f"🔇 Deafened {member.mention}.")
        except discord.Forbidden:
            await ctx.send("❌ I need **Deafen Members** for that.")
        except discord.HTTPException as e:
            await ctx.send(f"❌ Could not deafen them: `{e}`")

    @commands.command(
        name="undeafen",
        description="Removes a server deafen.",
        extras={"usage": "undeafen @user", "example": "undeafen alex"},
    )
    @has_tier(TIER_MOD)
    async def undeafen(self, ctx, member: FriendlyMember):
        if not await self._check_moderatable(ctx, member):
            return
        try:
            await member.edit(deafen=False, reason=f"Undeafened by {ctx.author}")
            await ctx.send(f"🔊 Undeafened {member.mention}.")
        except discord.Forbidden:
            await ctx.send("❌ I need **Deafen Members** for that.")
        except discord.HTTPException as e:
            await ctx.send(f"❌ Could not undeafen them: `{e}`")

    @commands.command(
        name="move",
        description="Moves a member to another voice channel.",
        extras={"usage": "move @user #voice", "example": "move alex Music"},
    )
    @has_tier(TIER_MOD)
    async def move(self, ctx, member: FriendlyMember, *, channel: discord.VoiceChannel):
        if not await self._check_moderatable(ctx, member):
            return
        if member.voice is None or member.voice.channel is None:
            return await ctx.send(f"❌ {member.mention} is not in a voice channel.")
        try:
            await member.move_to(channel, reason=f"Moved by {ctx.author}")
            await ctx.send(f"➡️ Moved {member.mention} to {channel.mention}.")
        except discord.Forbidden:
            await ctx.send("❌ I need **Move Members** for that.")
        except discord.HTTPException as e:
            await ctx.send(f"❌ Could not move them: `{e}`")

    @commands.command(
        name="cleanup",
        description="Deletes recent messages from bots in this channel.",
        extras={"usage": "cleanup [20]", "example": "cleanup 15"},
    )
    @has_tier(TIER_MOD)
    @commands.cooldown(1, 5, commands.BucketType.channel)
    async def cleanup(self, ctx, amount: str = "20"):
        if not isinstance(ctx.channel, discord.TextChannel):
            return await ctx.send("❌ This command only works in a text channel.")
        if not amount.isdigit():
            return await ctx.send("❌ Choose an amount between 1 and 100.")
        amount = int(amount)
        if amount < 1 or amount > 100:
            return await ctx.send("❌ Choose an amount between 1 and 100.")
        try:
            deleted = await ctx.channel.purge(
                limit=min(amount + 1, 100),
                check=lambda message: message.author.bot and not message.pinned,
                reason=f"Cleanup by {ctx.author}",
            )
            notice = await ctx.send(f"🧹 Removed **{len(deleted)}** bot message(s).")
            await notice.delete(delay=4)
        except discord.Forbidden:
            await ctx.send("❌ I need **Manage Messages** to clean up.")
        except discord.HTTPException:
            await ctx.send("❌ Discord could not bulk-delete those messages.")

    @commands.command(
        name="topic",
        description="Sets this channel's topic.",
        extras={"usage": "topic text", "example": "topic Read the rules first."},
    )
    @has_tier(TIER_MOD)
    async def topic(self, ctx, *, text: str):
        if not isinstance(ctx.channel, discord.TextChannel):
            return await ctx.send("❌ Topics only work in text channels.")
        try:
            await ctx.channel.edit(topic=text[:1024], reason=f"Topic set by {ctx.author}")
            await ctx.send("✅ Updated the channel topic.")
        except discord.Forbidden:
            await ctx.send("❌ I need **Manage Channels** to set a topic.")
        except discord.HTTPException as e:
            await ctx.send(f"❌ Could not set the topic: `{e}`")


def setup(bot):
    bot.add_cog(Moderation(bot))
