import discord
from discord.ext import commands
from database import get_db
from utils.permissions import has_tier, TIER_ADMIN, TIER_CONTROLLER
from datetime import datetime, timezone, timedelta
import re

import aiohttp

from utils.helpers import (
    live_prefix, with_prefix, parse_duration_from_start, format_duration,
    parse_bool_word, parse_color, looks_like_color, truncate,
)
from utils.converters import FriendlyRole, split_member_role

CUSTOM_EMOJI_RE = re.compile(r"<a?:(\w+):(\d+)>")

db = get_db()

CHANNEL_TYPES = {
    "text": "text", "chat": "text",
    "forum": "forum",
    "voice": "voice", "vc": "voice",
    "stage": "stage", "stagevc": "stage",
    "announcement": "news", "news": "news",
}

PERM_ALIASES = {
    "administrator": "administrator", "admin": "administrator",
    "kick_members": "kick_members", "kick": "kick_members",
    "ban_members": "ban_members", "ban": "ban_members",
    "manage_channels": "manage_channels",
    "manage_guild": "manage_guild", "manage_server": "manage_guild",
    "manage_messages": "manage_messages",
    "manage_roles": "manage_roles",
    "manage_nicknames": "manage_nicknames",
    "manage_webhooks": "manage_webhooks",
    "manage_events": "manage_events",
    "manage_threads": "manage_threads",
    "moderate_members": "moderate_members", "timeout_members": "moderate_members",
    "view_audit_log": "view_audit_log",
    "view_channel": "view_channel", "read": "view_channel",
    "send_messages": "send_messages",
    "embed_links": "embed_links",
    "attach_files": "attach_files",
    "add_reactions": "add_reactions",
    "mention_everyone": "mention_everyone",
    "read_message_history": "read_message_history",
    "connect": "connect",
    "speak": "speak",
    "mute_members": "mute_members",
    "deafen_members": "deafen_members",
    "move_members": "move_members",
    "change_nickname": "change_nickname",
    "use_external_emojis": "use_external_emojis",
    "create_instant_invite": "create_instant_invite", "invite": "create_instant_invite",
}


def parse_permissions(text: str) -> discord.Permissions:
    kwargs = {}
    unknown = []
    for part in text.split(","):
        trimmed = part.strip()
        if not trimmed:
            continue
        key = re.sub(r"[\s-]+", "_", trimmed.lower())
        attr = PERM_ALIASES.get(key)
        if not attr or not hasattr(discord.Permissions, attr):
            unknown.append(trimmed)
            continue
        kwargs[attr] = True
    if unknown:
        raise ValueError(f"Unknown permission(s): {', '.join(unknown)}")
    if not kwargs:
        raise ValueError("No valid permissions given.")
    return discord.Permissions(**kwargs)


class Administration(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    # --- Setup ---
    @commands.command(name="setup", description="(Re)creates ZeroX's Bot Mod/Admin/Controller roles.")
    @has_tier(TIER_CONTROLLER)
    async def setup_roles(self, ctx):
        from utils.staff_roles import ensure_staff_roles

        resolved = await ensure_staff_roles(ctx.guild, reason=f"ZeroX setup by {ctx.author}")
        missing = [name for name, role in resolved.items() if role is None]
        if missing:
            return await ctx.send(
                f"❌ I couldn't create {', '.join(missing)}. Give me the Manage Roles permission and try again."
            )
        db.set_onboarded(ctx.guild.id)
        await ctx.send(
            f"✅ Roles ready (lowest → highest): {resolved['Bot Mod'].mention} → {resolved['Bot Admin'].mention} "
            f"→ {resolved['Bot Controller'].mention}. Give them to your staff."
        )

    @commands.command(
        name="setreportchannel", aliases=["setreport", "setreports"],
        description="Sets the channel where report submissions are posted.",
        extras={"usage": "setreportchannel #channel", "example": "setreportchannel #staff-logs"},
    )
    @has_tier(TIER_CONTROLLER)
    async def setreportchannel(self, ctx, channel: discord.TextChannel):
        db.set_report_channel(ctx.guild.id, channel.id)
        await ctx.send(f"✅ Report channel set to {channel.mention}.")

    @commands.command(
        name="setmodlog", aliases=["setlogs", "modlog"],
        description="Sets the channel where moderation actions are logged.",
        extras={"usage": "setmodlog #channel", "example": "setmodlog #staff-logs"},
    )
    @has_tier(TIER_CONTROLLER)
    async def setmodlog(self, ctx, channel: discord.TextChannel):
        db.set_mod_log_channel(ctx.guild.id, channel.id)
        await ctx.send(f"✅ Mod log channel set to {channel.mention}.")

    # --- Automod configuration ---
    @commands.command(
        name="automod",
        description="Views or edits the blocked-word filter.",
        extras={"usage": "automod [on|off]", "example": "automod on"},
    )
    @has_tier(TIER_ADMIN)
    async def automod(self, ctx, action: str = None, *args):
        prefix = live_prefix(self.bot)
        if action is None:
            s = db.get_automod_settings(ctx.guild.id)
            embed = discord.Embed(title="🛡️ Automod Settings", color=discord.Color.blue())
            embed.add_field(name="Enabled", value="on" if s["enabled"] else "off", inline=True)
            embed.add_field(name="Whole-word match", value="on" if s["whole_word"] else "off", inline=True)
            embed.add_field(name="Timeout after", value=f"{s['timeout_threshold']} warns", inline=True)
            embed.add_field(name="Kick after", value=f"{s['kick_threshold']} warns", inline=True)
            embed.set_footer(text=f"{prefix}automod on  ·  {prefix}automod wholeword on  ·  {prefix}automod thresholds 3 5")
            return await ctx.send(embed=embed)

        action = action.lower()
        enabled = parse_bool_word(action)
        if enabled is not None and not args:
            db.set_automod_enabled(ctx.guild.id, enabled)
            return await ctx.send("✅ Automod enabled." if enabled else "✅ Automod disabled.")
        if action == "wholeword" and args:
            value = parse_bool_word(args[0])
            if value is None:
                return await ctx.send(with_prefix("❌ Use `!automod wholeword on` or `off`.", prefix))
            db.set_automod_whole_word(ctx.guild.id, value)
            return await ctx.send(f"✅ Whole-word matching: **{'on' if value else 'off'}**.")
        if action in ("thresholds", "threshold", "warns") and len(args) >= 2 and args[0].isdigit() and args[1].isdigit():
            timeout_at, kick_at = int(args[0]), int(args[1])
            if not 1 <= timeout_at < kick_at <= 50:
                return await ctx.send(
                    "❌ Timeout warnings must be lower than kick warnings, both between 1 and 50."
                )
            db.set_automod_thresholds(ctx.guild.id, timeout_at, kick_at)
            return await ctx.send(
                f"✅ Thresholds set: timeout at `{timeout_at}`, kick at `{kick_at}`."
            )

        await ctx.send(with_prefix(
            "❌ Try `!automod on`, `!automod off`, `!automod wholeword on`, or `!automod thresholds 3 5`.",
            prefix,
        ))

    # --- Blocked Words ---
    @commands.command(name="blockedwords", aliases=["filters", "filterlist"], description="Lists all blocked words for this server.")
    @has_tier(TIER_ADMIN)
    async def blockedwords(self, ctx):
        words = db.get_blocked_words(ctx.guild.id)
        embed = discord.Embed(title="🚫 Blocked Words List", color=discord.Color.blue())
        listing = "\n".join(f"• `{word}`" for word in words) if words else "There are no blocked words configured for this server."
        if len(listing) > 4000:
            listing = listing[:3999] + "…"
        embed.description = listing
        await ctx.send(embed=embed)

    @commands.command(name="addblocked", aliases=["blockword", "block"], description="Adds a word to the server's blocked words filter.")
    @has_tier(TIER_ADMIN)
    async def addblocked(self, ctx, *, word: str):
        word = word.strip().lower()
        if len(word) < 2:
            return await ctx.send("❌ Blocked words must be at least 2 characters.")
        if len(word) > 64:
            return await ctx.send("❌ Keep blocked words under 64 characters.")
        if db.add_blocked_word(ctx.guild.id, word):
            await ctx.send(embed=discord.Embed(
                title="✅ Blocked Word Added", description=f"Added `{word}` to the blocked words list.",
                color=discord.Color.green(),
            ))
        else:
            await ctx.send(f"❌ `{word}` is already in the blocked words list.")

    @commands.command(name="delblocked", aliases=["unblockword", "unblock"], description="Removes a word from the server's blocked words filter.")
    @has_tier(TIER_ADMIN)
    async def delblocked(self, ctx, *, word: str):
        word = word.strip().lower()
        if db.remove_blocked_word(ctx.guild.id, word):
            await ctx.send(embed=discord.Embed(
                title="✅ Blocked Word Removed", description=f"Removed `{word}` from the blocked words list.",
                color=discord.Color.green(),
            ))
        else:
            await ctx.send(f"❌ `{word}` was not found in the blocked words list.")

    # --- Member Role Mapping ---
    @commands.command(name="setmemberrole", description="Binds the Bot Member tier to a specific role. Use 'none' to reset.")
    @has_tier(TIER_CONTROLLER)
    async def setmemberrole(self, ctx, *, role_input: str):
        role_input = role_input.strip()

        if role_input.lower() in ("none", "clear", "reset", "everyone"):
            db.set_member_role(ctx.guild.id, None)
            return await ctx.send(embed=discord.Embed(
                title="✅ Member Role Reset",
                description="The bot member permission has been reset. All `@everyone` users have standard bot access.",
                color=discord.Color.green(),
            ))

        role = None
        role_match = re.match(r'<@&(\d+)>', role_input)
        if role_match:
            role = ctx.guild.get_role(int(role_match.group(1)))
        elif role_input.isdigit():
            role = ctx.guild.get_role(int(role_input))
        else:
            role = discord.utils.get(ctx.guild.roles, name=role_input)

        if not role:
            return await ctx.send(f"❌ Could not find a role matching `{role_input}`. Try mentioning it.")
        if role.is_default():
            return await ctx.send(with_prefix("❌ You cannot set @everyone as a custom member role. Use `!setmemberrole none` instead.", live_prefix(self.bot)))

        db.set_member_role(ctx.guild.id, role.id)
        await ctx.send(embed=discord.Embed(
            title="✅ Member Role Mapped",
            description=f"Bot Member access is now restricted to users with the {role.mention} role. Others will have zero bot access.",
            color=discord.Color.green(),
        ))

    # --- Channel & Category Management ---
    @commands.command(
        name="addchannel", aliases=["createchannel", "newchannel"],
        description="Creates a channel. Type is optional and defaults to text.",
        extras={"usage": "addchannel [text|voice|forum|stage|announcement] name", "example": "addchannel voice Music"},
    )
    @has_tier(TIER_CONTROLLER)
    async def addchannel(self, ctx, *, spec: str):
        parts = spec.strip().split(maxsplit=1)
        if parts[0].lower() in CHANNEL_TYPES:
            if len(parts) < 2:
                return await ctx.send("❌ Give the new channel a name.")
            key, name = parts[0].lower(), parts[1]
        else:
            key, name = "text", spec.strip()
        kind = CHANNEL_TYPES[key]
        reason = f"Created by Controller {ctx.author}"
        try:
            if kind == "text":
                channel = await ctx.guild.create_text_channel(name=name, reason=reason)
            elif kind == "forum":
                channel = await ctx.guild.create_forum_channel(name=name, reason=reason)
            elif kind == "voice":
                channel = await ctx.guild.create_voice_channel(name=name, reason=reason)
            elif kind == "stage":
                channel = await ctx.guild.create_stage_channel(name=name, reason=reason)
            else:
                data = await ctx.guild._create_channel(
                    name, discord.ChannelType.news, reason=reason
                )
                channel = discord.TextChannel(
                    state=ctx.guild._state, guild=ctx.guild, data=data
                )
                ctx.guild._channels[channel.id] = channel

            await ctx.send(embed=discord.Embed(
                title="📁 Channel Created",
                description=f"Created **{key}** channel {channel.mention}.",
                color=discord.Color.green(),
            ))
        except discord.Forbidden:
            await ctx.send("❌ I lack permission to create channels in this server.")
        except discord.HTTPException as e:
            await ctx.send(f"❌ Failed to create channel: `{e}`")

    @commands.command(name="delchannel", aliases=["deletechannel"], description="Deletes an existing channel.")
    @has_tier(TIER_CONTROLLER)
    async def delchannel(self, ctx, channel: discord.abc.GuildChannel):
        try:
            channel_name = channel.name
            await channel.delete(reason=f"Deleted by Controller {ctx.author}")
            await ctx.send(embed=discord.Embed(
                title="🗑️ Channel Deleted", description=f"Deleted channel `#{channel_name}`.",
                color=discord.Color.orange(),
            ))
        except discord.Forbidden:
            await ctx.send("❌ I lack permission to delete that channel.")

    @commands.command(name="addcategory", description="Creates a new category channel.")
    @has_tier(TIER_CONTROLLER)
    async def addcategory(self, ctx, *, name: str):
        try:
            category = await ctx.guild.create_category(name=name, reason=f"Created by Controller {ctx.author}")
            await ctx.send(embed=discord.Embed(
                title="📁 Category Created", description=f"Created category channel **{category.name}**.",
                color=discord.Color.green(),
            ))
        except discord.Forbidden:
            await ctx.send("❌ I lack permission to create categories in this server.")

    @commands.command(name="delcategory", description="Deletes an existing category channel.")
    @has_tier(TIER_CONTROLLER)
    async def delcategory(self, ctx, category: discord.CategoryChannel):
        try:
            category_name = category.name
            await category.delete(reason=f"Deleted by Controller {ctx.author}")
            await ctx.send(embed=discord.Embed(
                title="🗑️ Category Deleted", description=f"Deleted category channel **{category_name}**.",
                color=discord.Color.orange(),
            ))
        except discord.Forbidden:
            await ctx.send("❌ I lack permission to delete that category.")

    # --- Role Management ---
    @commands.command(
        name="addrole", aliases=["createrole"],
        description="Creates a role. Color and permissions are optional.",
        extras={"usage": "addrole name [#color] [perms: kick, ban]", "example": "addrole Event Staff red"},
    )
    @has_tier(TIER_CONTROLLER)
    async def addrole(self, ctx, *, spec: str):
        color = discord.Color.default()
        permissions = discord.Permissions.none()
        spec = spec.strip()

        if "perms:" in spec.lower():
            idx = spec.lower().index("perms:")
            name_part = spec[:idx].strip()
            try:
                permissions = parse_permissions(spec[idx + 6:])
            except ValueError as e:
                return await ctx.send(f"❌ {e}")
        else:
            name_part = spec

        tokens = name_part.split()
        if len(tokens) >= 2 and looks_like_color(tokens[-1]):
            try:
                color = parse_color(tokens[-1])
            except ValueError as e:
                return await ctx.send(f"❌ {e}")
            name = " ".join(tokens[:-1])
        else:
            name = name_part

        if not name:
            return await ctx.send("❌ Give the role a name.")

        try:
            role = await ctx.guild.create_role(
                name=name, color=color, permissions=permissions, reason=f"Created by Controller {ctx.author}"
            )
            perms_summary = ", ".join(p.replace("_", " ").title() for p, v in permissions if v) or "None"
            await ctx.send(embed=discord.Embed(
                title="🎨 Role Created",
                description=f"Created role {role.mention} with permissions: **{perms_summary}**.",
                color=color,
            ))
        except discord.Forbidden:
            await ctx.send("❌ I lack permission to create roles.")

    @commands.command(name="delrole", description="Deletes an existing server role.")
    @has_tier(TIER_CONTROLLER)
    async def delrole(self, ctx, role: FriendlyRole):
        if role.is_default() or role.managed:
            return await ctx.send("❌ That role cannot be deleted.")
        if ctx.guild.me is None or role >= ctx.guild.me.top_role:
            return await ctx.send("❌ I cannot delete a role that is higher than or equal to my highest role.")
        if role >= ctx.author.top_role and ctx.author != ctx.guild.owner:
            return await ctx.send("❌ You cannot delete a role that is higher than or equal to your highest role.")

        try:
            role_name = role.name
            await role.delete(reason=f"Deleted by Controller {ctx.author}")
            await ctx.send(embed=discord.Embed(
                title="🗑️ Role Deleted", description=f"Deleted role `@{role_name}`.",
                color=discord.Color.orange(),
            ))
        except discord.Forbidden:
            await ctx.send("❌ I lack permission to delete that role.")

    @commands.command(
        name="assignrole", aliases=["give", "addtorole"], description="Assigns a role to a member.",
        extras={"usage": "give @user @Role", "example": "give alex Bot Mod"},
    )
    @has_tier(TIER_CONTROLLER)
    async def assignrole(self, ctx, *, spec: str):
        member, role = await split_member_role(ctx, spec)
        if role.is_default() or role.managed:
            return await ctx.send("❌ That role cannot be assigned.")
        if ctx.guild.me is None or role >= ctx.guild.me.top_role:
            return await ctx.send("❌ I cannot manage a role that is higher than or equal to my highest role.")
        if role >= ctx.author.top_role and ctx.author != ctx.guild.owner:
            return await ctx.send("❌ You cannot assign a role that is higher than or equal to your highest role.")

        try:
            await member.add_roles(role, reason=f"Assigned by Controller {ctx.author}")
            await ctx.send(embed=discord.Embed(
                title="👤 Role Assigned", description=f"Assigned role {role.mention} to {member.mention}.",
                color=discord.Color.green(),
            ))
        except discord.Forbidden:
            await ctx.send("❌ I lack permission to modify roles for that member.")
        except discord.HTTPException as e:
            await ctx.send(f"❌ Could not assign that role: `{e}`")

    @commands.command(
        name="removerole", aliases=["take", "striprole"], description="Removes a role from a member.",
        extras={"usage": "take @user @Role", "example": "take alex Bot Mod"},
    )
    @has_tier(TIER_CONTROLLER)
    async def removerole(self, ctx, *, spec: str):
        member, role = await split_member_role(ctx, spec)
        if role.is_default() or role.managed:
            return await ctx.send("❌ That role cannot be removed that way.")
        if ctx.guild.me is None or role >= ctx.guild.me.top_role:
            return await ctx.send("❌ I cannot manage a role that is higher than or equal to my highest role.")
        if role >= ctx.author.top_role and ctx.author != ctx.guild.owner:
            return await ctx.send("❌ You cannot remove a role that is higher than or equal to your highest role.")

        try:
            await member.remove_roles(role, reason=f"Removed by Controller {ctx.author}")
            await ctx.send(embed=discord.Embed(
                title="👤 Role Removed", description=f"Removed role {role.mention} from {member.mention}.",
                color=discord.Color.orange(),
            ))
        except discord.Forbidden:
            await ctx.send("❌ I lack permission to modify roles for that member.")
        except discord.HTTPException as e:
            await ctx.send(f"❌ Could not remove that role: `{e}`")

    # --- Scheduled Server Events ---
    @commands.command(
        name="createevent", aliases=["event"],
        description="Creates a server event. Example: Movie Night 2h Discord",
        extras={"usage": "createevent name 2h location [description]", "example": "createevent Movie Night 2h Discord Bring snacks"},
    )
    @has_tier(TIER_CONTROLLER)
    async def createevent(self, ctx, *, spec: str):
        words = spec.strip().split()
        name = None
        duration_delta = None
        leftover = ""
        for index in range(len(words)):
            try:
                duration_delta, leftover = parse_duration_from_start(" ".join(words[index:]))
            except ValueError:
                continue
            name = re.sub(r"\s+(in|at)$", "", " ".join(words[:index]).strip(), flags=re.IGNORECASE)
            if name:
                break
        if leftover.lower().startswith("at "):
            leftover = leftover[3:].strip()
        if leftover.lower().startswith("in "):
            leftover = leftover[3:].strip()
        if not name or duration_delta is None:
            return await ctx.send(
                with_prefix(
                    "❌ Try `!createevent Movie Night 2h Discord Bring snacks`.",
                    live_prefix(self.bot),
                )
            )

        rest_parts = leftover.split(maxsplit=1)
        if not rest_parts:
            return await ctx.send("❌ Add a location after the time, like `Discord` or a voice channel name.")
        location = rest_parts[0]
        description = rest_parts[1] if len(rest_parts) > 1 else None
        if len(name) > 100:
            return await ctx.send("❌ Event names can be at most 100 characters.")
        if description and len(description) > 1000:
            return await ctx.send("❌ Event descriptions can be at most 1000 characters.")
        if duration_delta.total_seconds() < 60:
            return await ctx.send("❌ Events must start at least 1 minute from now.")
        start_time = datetime.now(timezone.utc) + duration_delta
        end_time = start_time + timedelta(hours=2)

        voice_channel = None
        mention = re.fullmatch(r"<#(\d+)>", location)
        if mention:
            voice_channel = ctx.guild.get_channel(int(mention.group(1)))
        elif location.isdigit():
            voice_channel = ctx.guild.get_channel(int(location))
        else:
            voice_channel = discord.utils.get(ctx.guild.voice_channels, name=location)
            if not voice_channel:
                lowered = location.lower()
                matches = [ch for ch in ctx.guild.voice_channels if lowered in ch.name.lower()]
                if len(matches) == 1:
                    voice_channel = matches[0]
        if voice_channel and not isinstance(voice_channel, (discord.VoiceChannel, discord.StageChannel)):
            voice_channel = None

        try:
            if voice_channel:
                event = await ctx.guild.create_scheduled_event(
                    name=name,
                    description=description or "No description provided.",
                    start_time=start_time,
                    location=voice_channel,
                )
                loc_str = f"Voice Channel: {voice_channel.mention}"
            else:
                event = await ctx.guild.create_scheduled_event(
                    name=name,
                    description=description or "No description provided.",
                    start_time=start_time,
                    end_time=end_time,
                    location=location,
                )
                loc_str = f"External Location: `{location}`"

            embed = discord.Embed(
                title="📅 Scheduled Event Created", description=f"Created event **{event.name}** successfully.",
                color=discord.Color.green(),
            )
            embed.add_field(name="Location/Type", value=loc_str, inline=True)
            embed.add_field(name="Starts in", value=format_duration(duration_delta), inline=True)
            embed.add_field(name="Description", value=event.description, inline=False)
            await ctx.send(embed=embed)
        except discord.Forbidden:
            await ctx.send("❌ I lack permission to create scheduled events in this server.")
        except Exception as e:
            await ctx.send(f"❌ Failed to create event: `{str(e)}`")

    @commands.command(name="renamechannel", aliases=["rename"], description="Renames a channel.")
    @has_tier(TIER_CONTROLLER)
    async def renamechannel(self, ctx, channel: discord.abc.GuildChannel, *, name: str):
        old = channel.name
        try:
            await channel.edit(name=name, reason=f"Renamed by Controller {ctx.author}")
            await ctx.send(f"✅ Renamed `#{old}` to **{name}**.")
        except discord.Forbidden:
            await ctx.send("❌ I lack permission to rename that channel.")

    @commands.command(name="say", aliases=["announce"], description="Makes the bot say something in this channel.")
    @has_tier(TIER_CONTROLLER)
    async def say(self, ctx, *, text: str):
        try:
            await ctx.message.delete()
        except discord.Forbidden:
            pass
        await ctx.send(text[:2000])

    @commands.command(
        name="embed",
        description="Sends a simple embed. Use `|` to split title and body.",
        extras={"usage": "embed title | body", "example": "embed Rules | Be kind."},
    )
    @has_tier(TIER_CONTROLLER)
    async def embed(self, ctx, *, text: str):
        if "|" in text:
            title, _, body = text.partition("|")
            title, body = title.strip(), body.strip()
        else:
            title, body = None, text.strip()
        embed = discord.Embed(
            title=truncate(title, 256) if title else None,
            description=truncate(body, 3900) or "—",
            color=discord.Color.purple(),
        )
        await ctx.send(embed=embed)

    @commands.command(
        name="lockdown",
        description="Locks every text channel @everyone can currently speak in.",
    )
    @has_tier(TIER_ADMIN)
    async def lockdown(self, ctx):
        if db.get_lockdown_channels(ctx.guild.id):
            return await ctx.send("A lockdown is already active. Use `unlockdown` first.")
        locked = 0
        for channel in ctx.guild.text_channels:
            me = ctx.guild.me
            if me is None or not channel.permissions_for(me).manage_channels:
                continue
            everyone = channel.permissions_for(ctx.guild.default_role)
            if everyone.send_messages is False:
                continue
            try:
                await channel.set_permissions(
                    ctx.guild.default_role,
                    send_messages=False,
                    reason=f"Lockdown by {ctx.author}",
                )
                db.add_lockdown_channel(ctx.guild.id, channel.id)
                locked += 1
            except (discord.Forbidden, discord.HTTPException):
                continue
        await ctx.send(f"🔒 Locked **{locked}** channel(s). Use `unlockdown` to reverse it.")

    @commands.command(
        name="unlockdown",
        description="Unlocks channels that were locked by lockdown.",
    )
    @has_tier(TIER_ADMIN)
    async def unlockdown(self, ctx):
        ids = db.get_lockdown_channels(ctx.guild.id)
        if not ids:
            return await ctx.send("No lockdown is stored for this server.")
        unlocked = 0
        for channel_id in ids:
            channel = ctx.guild.get_channel(channel_id)
            if channel is None:
                continue
            try:
                overwrite = channel.overwrites_for(ctx.guild.default_role)
                overwrite.send_messages = None
                await channel.set_permissions(
                    ctx.guild.default_role,
                    overwrite=overwrite,
                    reason=f"Unlockdown by {ctx.author}",
                )
                unlocked += 1
            except (discord.Forbidden, discord.HTTPException):
                continue
        db.clear_lockdown(ctx.guild.id)
        await ctx.send(f"🔓 Unlocked **{unlocked}** channel(s).")

    @commands.command(
        name="createinvite",
        description="Creates an invite for this channel.",
        extras={"usage": "createinvite [1h]", "example": "createinvite 1d"},
    )
    @has_tier(TIER_ADMIN)
    async def createinvite(self, ctx, *, duration: str = "1d"):
        try:
            delta = parse_duration_from_start(duration)[0] if duration.strip().lower() not in {"0", "never", "perm", "permanent"} else None
        except ValueError as e:
            return await ctx.send(f"❌ {e}")
        max_age = int(delta.total_seconds()) if delta else 0
        if max_age > 604800:
            max_age = 604800
        try:
            invite = await ctx.channel.create_invite(
                max_age=max_age,
                max_uses=0,
                unique=True,
                reason=f"Created by {ctx.author}",
            )
            await ctx.send(f"🔗 Invite: {invite.url}")
        except discord.Forbidden:
            await ctx.send("❌ I need **Create Invite** in this channel.")
        except discord.HTTPException as e:
            await ctx.send(f"❌ Could not create an invite: `{e}`")

    @commands.command(name="invites", description="Lists this server's invites.")
    @has_tier(TIER_ADMIN)
    async def invites(self, ctx):
        try:
            invites = await ctx.guild.invites()
        except discord.Forbidden:
            return await ctx.send("❌ I need **Manage Server** to list invites.")
        if not invites:
            return await ctx.send("This server has no invites I can see.")
        lines = []
        for invite in sorted(invites, key=lambda i: i.uses or 0, reverse=True)[:15]:
            uses = invite.uses if invite.uses is not None else "?"
            max_uses = invite.max_uses or "∞"
            channel = invite.channel.mention if invite.channel else "?"
            lines.append(f"`{invite.code}` · {uses}/{max_uses} uses · {channel}")
        await ctx.send(embed=discord.Embed(
            title=f"Invites ({len(invites)})",
            description="\n".join(lines),
            color=discord.Color.blurple(),
        ))

    @commands.command(
        name="addemoji",
        description="Adds a custom emoji from another emoji or an image URL.",
        extras={"usage": "addemoji :emoji:  or  addemoji name url", "example": "addemoji blob https://i.imgur.com/x.png"},
    )
    @has_tier(TIER_ADMIN)
    async def addemoji(self, ctx, *, spec: str):
        spec = spec.strip()
        match = CUSTOM_EMOJI_RE.search(spec)
        name = None
        url = None
        if match:
            name = match.group(1)
            url = f"https://cdn.discordapp.com/emojis/{match.group(2)}.png"
        else:
            tokens = spec.split()
            if len(tokens) >= 2 and tokens[-1].startswith("http"):
                name = "_".join(tokens[:-1])[:32]
                url = tokens[-1]
            elif ctx.message.attachments:
                name = spec.replace(" ", "_")[:32]
                url = ctx.message.attachments[0].url
        if not name or not url:
            return await ctx.send("❌ Give a custom emoji, or a name plus an image URL / attachment.")
        name = re.sub(r"[^A-Za-z0-9_]", "", name)[:32]
        if len(name) < 2:
            return await ctx.send("❌ Emoji names need at least 2 letters or numbers.")
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                    if resp.status != 200:
                        return await ctx.send("❌ Could not download that image.")
                    image = await resp.read()
            if len(image) > 256_000:
                return await ctx.send("❌ That image is larger than Discord's 256 KB emoji limit.")
            emoji = await ctx.guild.create_custom_emoji(name=name, image=image, reason=f"Added by {ctx.author}")
            await ctx.send(f"✅ Added {emoji}.")
        except discord.Forbidden:
            await ctx.send("❌ I need **Manage Emojis** to add emojis.")
        except discord.HTTPException as e:
            await ctx.send(f"❌ Could not add that emoji: `{e}`")

    @commands.command(
        name="delemoji",
        description="Deletes a custom server emoji.",
        extras={"usage": "delemoji name", "example": "delemoji blob"},
    )
    @has_tier(TIER_ADMIN)
    async def delemoji(self, ctx, *, name: str):
        match = CUSTOM_EMOJI_RE.search(name)
        emoji = None
        if match:
            emoji = discord.utils.get(ctx.guild.emojis, id=int(match.group(2)))
        if emoji is None:
            emoji = discord.utils.get(ctx.guild.emojis, name=name.strip(": "))
        if emoji is None:
            return await ctx.send("❌ I couldn't find that custom emoji.")
        try:
            await emoji.delete(reason=f"Deleted by {ctx.author}")
            await ctx.send(f"🗑️ Deleted emoji `{emoji.name}`.")
        except discord.Forbidden:
            await ctx.send("❌ I need **Manage Emojis** to delete emojis.")
        except discord.HTTPException as e:
            await ctx.send(f"❌ Could not delete that emoji: `{e}`")

    @commands.command(
        name="autorole",
        description="Sets the role given to new members. Use `none` to disable.",
        extras={"usage": "autorole @Role", "example": "autorole Member"},
    )
    @has_tier(TIER_CONTROLLER)
    async def autorole(self, ctx, *, role: str = None):
        if role is None:
            role_id = db.get_autorole(ctx.guild.id)
            current = ctx.guild.get_role(role_id) if role_id else None
            return await ctx.send(
                f"Autorole is **{current.mention if current else 'off'}**."
            )
        if role.strip().lower() in {"none", "off", "disable", "reset"}:
            db.set_autorole(ctx.guild.id, None)
            return await ctx.send("Autorole disabled.")
        parsed = await FriendlyRole().convert(ctx, role)
        if parsed.managed or parsed.is_default():
            return await ctx.send("❌ That role cannot be used as an autorole.")
        db.set_autorole(ctx.guild.id, parsed.id)
        await ctx.send(f"✅ New members will get {parsed.mention}.")

    @commands.command(
        name="welcome",
        description="Sets the automatic welcome channel and message (no AI). Use `{user}` `{server}` `{count}`.",
        extras={"usage": "welcome #channel [message]", "example": "welcome #general Welcome {user}!"},
    )
    @has_tier(TIER_ADMIN)
    async def welcome(self, ctx, *, spec: str = None):
        if spec is None:
            channel_id = db.get_welcome_channel(ctx.guild.id)
            current = ctx.guild.get_channel(channel_id) if channel_id else None
            stored = db.get_welcome_message(ctx.guild.id) or DEFAULT_WELCOME
            return await ctx.send(
                f"Welcome is **{current.mention if current else 'off'}**.\nMessage: {truncate(stored, 200)}"
            )
        if spec.strip().lower() in {"none", "off", "disable", "reset"}:
            db.set_welcome_channel(ctx.guild.id, None)
            return await ctx.send("Welcome messages disabled.")
        tokens = spec.split(None, 1)
        try:
            channel = await commands.TextChannelConverter().convert(ctx, tokens[0])
        except commands.BadArgument:
            return await ctx.send("❌ Mention a channel, or use `welcome off`.")
        message = tokens[1].strip() if len(tokens) > 1 else None
        if message and message.lower() in {"none", "off", "disable"}:
            db.set_welcome_channel(ctx.guild.id, None)
            return await ctx.send("Welcome messages disabled.")
        db.set_welcome_channel(ctx.guild.id, channel.id)
        if message:
            db.set_welcome_message(ctx.guild.id, truncate(message, 500))
        await ctx.send(
            f"✅ Welcome messages will go to {channel.mention}. "
            f"Use `{{user}}`, `{{server}}`, and `{{count}}` in the text."
        )

    @commands.command(
        name="ignorechannel",
        description="Toggles automod ignore for a channel.",
        extras={"usage": "ignorechannel [#channel]", "example": "ignorechannel #memes"},
    )
    @has_tier(TIER_ADMIN)
    async def ignorechannel(self, ctx, channel: discord.TextChannel = None):
        channel = channel or ctx.channel
        if db.is_automod_ignored(ctx.guild.id, channel.id):
            db.unignore_automod_channel(ctx.guild.id, channel.id)
            return await ctx.send(f"Automod will filter {channel.mention} again.")
        db.ignore_automod_channel(ctx.guild.id, channel.id)
        ignored = db.get_ignored_channels(ctx.guild.id)
        await ctx.send(
            f"Automod will skip {channel.mention}. "
            f"Ignored channels: {len(ignored)}."
        )


DEFAULT_WELCOME = "Welcome {user} to {server}!"


def setup(bot):
    bot.add_cog(Administration(bot))
