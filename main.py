from pathlib import Path

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent
load_dotenv(ROOT_DIR / ".env")

import asyncio
import os
import sys
import re
import logging
import difflib
from datetime import datetime, timezone

def _assert_pycord() -> None:
    """Fail fast with a fix if discord.py was installed instead of py-cord (both install as `discord`)."""
    try:
        import discord as _d
    except ImportError:
        print("py-cord is not installed. Run: pip install -r requirements.txt", file=sys.stderr)
        sys.exit(1)
    if (getattr(_d, "__title__", "") or "").lower() != "pycord":
        print(
            "ZeroX needs py-cord, but a different `discord` package is installed. Fix: "
            "pip uninstall discord.py discord && pip install -r requirements.txt",
            file=sys.stderr,
        )
        sys.exit(1)


_assert_pycord()

import discord
from discord.ext import bridge, commands, tasks

from database import get_db
from utils.permissions import get_user_tier, TIER_MOD
from utils.helpers import command_usage, friendly_param, truncate

TOKEN = os.getenv("DISCORD_TOKEN", "").strip().strip('"').strip("'")
PREFIX = os.getenv("PREFIX", "!").strip() or "!"

logging.basicConfig(
    level=getattr(logging, os.getenv("LOG_LEVEL", "INFO").upper(), logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("zerox")
# Quiet noisy libraries (py-cord warns about voice libs ZeroX never uses)
logging.getLogger("aiohttp").setLevel(logging.WARNING)
logging.getLogger("discord.utils").setLevel(logging.ERROR)
logging.getLogger("discord.client").setLevel(logging.WARNING)

db = get_db()
START_TIME = datetime.now(timezone.utc)

intents = discord.Intents.default()
intents.message_content = True
intents.members = True

class ZeroXBot(bridge.Bot):
    async def close(self) -> None:
        # Let cogs close HTTP sessions / databases / background tasks before the gateway goes down
        for cog in list(self.cogs.values()):
            shutdown = getattr(cog, "shutdown", None)
            if shutdown is not None:
                try:
                    await shutdown()
                except Exception:
                    log.exception("shutdown of cog %s failed", type(cog).__name__)
        await super().close()


bot = ZeroXBot(
    command_prefix=commands.when_mentioned_or(PREFIX),
    intents=intents,
    help_command=None,
    case_insensitive=True,
    strip_after_prefix=True,
    max_messages=3000,  # message cache used by the AI cog's edit/delete logs
    chunk_guilds_at_startup=False,  # cogs.ai chunks members in the background
    # py-cord's auto-sync re-syncs a server's slash commands whenever someone uses a command it doesn't
    # know — and the AI-made custom commands are exactly that, so it DELETED them on first use. ZeroX syncs
    # its own global commands once in on_ready, and the AI cog manages the per-server custom ones.
    auto_sync_commands=False,
)
bot.prefix = PREFIX
bot.start_time = START_TIME
bot.commands_synced = False
bot.snipe_cache = {}
bot.editsnipe_cache = {}

COGS = [
    "cogs.moderation",
    "cogs.administration",
    "cogs.utility",
    "cogs.fun_games",
    "cogs.extras",
    "cogs.help",
    "cogs.ai",
    "cogs.arcade",
    "cogs.economy",
    "cogs.apps",
    "cogs.levels_admin",
    "cogs.applications",
    "cogs.community",
    "cogs.safety",
    "cogs.economy_plus",
    "cogs.engagement",
    "cogs.toolkit",
    "cogs.music",
    "cogs.ai_extras",
]


@bot.event
async def on_ready():
    log.info("=" * 42)
    log.info("ZeroX bot is online as %s (%s)", bot.user, bot.user.id)
    log.info("Pycord version: %s", discord.__version__)
    log.info("=" * 42)

    if not getattr(bot, "onboarding_started", False):
        bot.onboarding_started = True
        bot.onboarding_task = asyncio.create_task(onboard_existing_guilds(), name="zerox-onboard-existing")

    if not check_unmutes_loop.is_running():
        check_unmutes_loop.start()
    if not check_reminders_loop.is_running():
        check_reminders_loop.start()

    await bot.change_presence(
        activity=discord.Activity(
            type=discord.ActivityType.watching,
            name=f"{PREFIX}help • {PREFIX}ai for admins",
        )
    )

    if not bot.commands_synced:
        try:
            await bot.sync_commands()
            bot.commands_synced = True
            log.info("Application commands synced.")
        except discord.HTTPException as e:
            log.error("Failed to sync application commands: %s", e)


async def ensure_tier_roles(guild: discord.Guild) -> dict:
    """Creates (or reuses) Bot Mod/Admin/Controller, caches their ids and orders them correctly."""
    from utils.staff_roles import ensure_staff_roles

    return await ensure_staff_roles(guild, reason="ZeroX Onboarding: Auto-created bot permission role.")


TIER_ROLE_NAMES = ("Bot Mod", "Bot Admin", "Bot Controller")


async def onboard_guild(guild: discord.Guild, *, announce: bool = True) -> bool:
    """Creates ZeroX roles, a private #reports channel, and posts a welcome guide.

    Returns True once all three staff roles exist (the server is then marked onboarded)."""
    created_roles = await ensure_tier_roles(guild)
    ok = all(created_roles.get(n) for n in TIER_ROLE_NAMES)
    if ok:
        db.set_onboarded(guild.id)
    else:
        log.warning(
            "Could not create all staff roles in %s (%s) — give me Manage Roles; I'll retry on next start.",
            guild.name, guild.id,
        )

    reports_channel = discord.utils.get(guild.text_channels, name="reports")
    if not reports_channel:
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(read_messages=False, view_channel=False),
        }
        if guild.me:
            overwrites[guild.me] = discord.PermissionOverwrite(
                read_messages=True, send_messages=True, view_channel=True
            )
        for role in created_roles.values():
            overwrites[role] = discord.PermissionOverwrite(
                read_messages=True, send_messages=True, view_channel=True
            )
        try:
            reports_channel = await guild.create_text_channel(
                name="reports", overwrites=overwrites,
                reason="ZeroX Onboarding: Auto-created reports log channel.",
            )
        except discord.Forbidden:
            log.warning("Failed to create #reports channel in guild %s (Forbidden)", guild.id)

    if reports_channel:
        if not db.get_report_channel(guild.id):
            db.set_report_channel(guild.id, reports_channel.id)
        if not db.get_mod_log_channel(guild.id):
            db.set_mod_log_channel(guild.id, reports_channel.id)

    embed = discord.Embed(
        title="🦔 ZeroX Onboarding Completed!",
        description="Thank you for adding **ZeroX** to your server! The bot is ready to protect.",
        color=discord.Color.purple(),
    )
    embed.add_field(
        name="🛠️ Auto-Created Roles",
        value=(
            "Please assign these roles to your team:\n"
            "• **Bot Controller**: Full bot & server control.\n"
            "• **Bot Admin**: Banning, blocked words, channels, roles.\n"
            "• **Bot Mod**: Warnings, mutes, timeouts, slowmode."
        ),
        inline=False,
    )
    embed.add_field(
        name="🔒 Private Moderation Reports",
        value=(
            "A private `#reports` channel has been configured. Members can run "
            f"`{PREFIX}report @user reason` to file reports, which go straight to staff."
        ),
        inline=False,
    )
    embed.add_field(
        name="🤖 AI server manager",
        value=(
            f"The owner, Administrators and Bot Controllers can run `{PREFIX}ai <request>` or ping me, "
            f"e.g. `{PREFIX}ai check server stats`. Spend: `{PREFIX}aibudget`."
        ),
        inline=False,
    )
    embed.add_field(
        name="🚀 Quick Start",
        value=(
            f"• `{PREFIX}help` or `{PREFIX}help timeout` — browse or look up a command\n"
            f"• `{PREFIX}setmemberrole @Role` — restrict bot access to a specific role\n"
            f"• `{PREFIX}addblocked spamword` — filter unwanted words\n"
            f"• `{PREFIX}setreportchannel #channel` / `{PREFIX}setmodlog #channel` — change log destinations"
        ),
        inline=False,
    )
    embed.set_footer(text="ZeroX Bot • Free, all-in-one moderation & fun")

    me = guild.me
    target_channel = guild.system_channel
    if me is None or not target_channel or not target_channel.permissions_for(me).send_messages:
        target_channel = None
        if me:
            for channel in guild.text_channels:
                if channel.permissions_for(me).send_messages:
                    target_channel = channel
                    break

    if target_channel and announce:
        try:
            await target_channel.send(embed=embed)
        except discord.HTTPException:
            pass
    return ok


async def onboard_existing_guilds():
    """Servers the bot was already in before ZeroX (no join event ever fired) get set up on startup.
    Servers that already had all three staff roles are marked done quietly, without a welcome post."""
    for guild in list(bot.guilds):
        try:
            if db.is_onboarded(guild.id):
                from utils.staff_roles import order_staff_roles

                await order_staff_roles(guild)  # fix servers set up with the old, inverted order
                continue
            from utils.staff_roles import find_staff_role

            had_roles = all(find_staff_role(guild, n) for n in TIER_ROLE_NAMES)
            await onboard_guild(guild, announce=not had_roles)
            log.info("Onboarded existing guild %s (%s)", guild.name, guild.id)
        except Exception:
            log.exception("Onboarding failed for guild %s", guild.id)


@bot.event
async def on_guild_join(guild: discord.Guild):
    log.info("Joined guild: %s (%s)", guild.name, guild.id)
    await onboard_guild(guild)


@bot.event
async def on_guild_channel_create(channel: discord.abc.GuildChannel):
    """Re-applies the Muted role's mute overwrites to any newly created channel."""
    muted_role_id = db.get_muted_role(channel.guild.id)
    if not muted_role_id:
        return
    role = channel.guild.get_role(muted_role_id)
    if not role:
        return
    try:
        if isinstance(channel, discord.VoiceChannel):
            await channel.set_permissions(role, speak=False, send_messages=False)
        elif isinstance(channel, (discord.TextChannel, discord.ForumChannel, discord.StageChannel)):
            await channel.set_permissions(role, send_messages=False, add_reactions=False)
    except discord.Forbidden:
        pass


def _word_matches(content_lower: str, word: str, whole_word: bool) -> bool:
    if not whole_word:
        return word in content_lower
    return re.search(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])", content_lower) is not None


async def run_automod(message: discord.Message) -> bool:
    """Runs the blocked-word filter for a message. Returns True if it was handled (deleted)."""
    if db.is_automod_ignored(message.guild.id, message.channel.id):
        return False
    settings = db.get_automod_settings(message.guild.id)
    if not settings["enabled"]:
        return False

    blocked = db.get_blocked_words(message.guild.id)
    if not blocked:
        return False

    content_lower = message.content.lower()
    matched_word = next(
        (w for w in blocked if _word_matches(content_lower, w, settings["whole_word"])), None
    )
    if not matched_word:
        return False

    try:
        await message.delete()
    except (discord.Forbidden, discord.HTTPException):
        pass

    reason = f"Automated Filter: Message contained blocked word '{matched_word}'"
    warn_count = db.add_warning(
        guild_id=message.guild.id, user_id=message.author.id, reason=reason, moderator_id=bot.user.id
    )

    mod_log_id = db.get_mod_log_channel(message.guild.id)
    mod_log_channel = message.guild.get_channel(mod_log_id) if mod_log_id else None
    author = message.author

    try:
        if (
            warn_count == settings["timeout_threshold"]
            and isinstance(author, discord.Member)
        ):
            try:
                from datetime import timedelta
                await author.timeout(
                    datetime.now(timezone.utc) + timedelta(minutes=10),
                    reason="Auto-mod: warning threshold reached (blocked word).",
                )
                if mod_log_channel:
                    await mod_log_channel.send(embed=discord.Embed(
                        title="🚨 Auto-Mod Timeout",
                        description=f"{author.mention} was auto-timed out for 10 minutes ({warn_count} warnings).",
                        color=discord.Color.orange(),
                    ))
                await message.channel.send(
                    f"⚠️ {author.mention} has been auto-timed out for 10 minutes "
                    f"({warn_count} warnings reached: blocked word).",
                    delete_after=10,
                )
            except discord.Forbidden:
                log.warning("Auto-timeout failed: missing permissions in guild %s", message.guild.id)
        elif (
            warn_count >= settings["kick_threshold"]
            and isinstance(author, discord.Member)
        ):
            try:
                await author.kick(reason="Auto-mod: warning threshold reached (blocked word).")
                if mod_log_channel:
                    await mod_log_channel.send(embed=discord.Embed(
                        title="🚨 Auto-Mod Kick",
                        description=f"{author.mention} was auto-kicked ({warn_count} warnings).",
                        color=discord.Color.red(),
                    ))
                await message.channel.send(
                    f"🚨 {author.mention} has been auto-kicked "
                    f"({warn_count} warnings reached: blocked word).",
                    delete_after=10,
                )
            except discord.Forbidden:
                log.warning("Auto-kick failed: missing permissions in guild %s", message.guild.id)
        else:
            warn_embed = discord.Embed(
                title="⚠️ Message Deleted",
                description=(
                    f"{author.mention}, your message contained a blocked word and was deleted.\n"
                    f"**Warnings:** `{warn_count}/{settings['kick_threshold']}`"
                ),
                color=discord.Color.yellow(),
            )
            warn_msg = await message.channel.send(embed=warn_embed)
            await warn_msg.delete(delay=5)
    except discord.HTTPException:
        log.warning("Automod notify failed in guild %s", message.guild.id)

    return True


@bot.event
async def on_message_delete(message: discord.Message):
    author = message.author
    if message.guild is None or author is None or getattr(author, "bot", False):
        return
    bot.snipe_cache[message.channel.id] = {
        "content": message.content or "*no text*",
        "author": str(author),
        "author_id": author.id,
        "created_at": message.created_at,
        "attachment": message.attachments[0].url if message.attachments else None,
    }
    if len(bot.snipe_cache) > 250:
        oldest = next(iter(bot.snipe_cache))
        bot.snipe_cache.pop(oldest, None)


@bot.event
async def on_message_edit(before: discord.Message, after: discord.Message):
    author = before.author
    if before.guild is None or author is None or getattr(author, "bot", False):
        return
    if (before.content or "") == (after.content or ""):
        return
    bot.editsnipe_cache[before.channel.id] = {
        "before": before.content or "*no text*",
        "after": after.content or "*no text*",
        "author": str(author),
        "created_at": after.edited_at or datetime.now(timezone.utc),
    }
    if len(bot.editsnipe_cache) > 250:
        oldest = next(iter(bot.editsnipe_cache))
        bot.editsnipe_cache.pop(oldest, None)


def _is_afk_command(content: str) -> bool:
    lowered = content.lower()
    if lowered.startswith(PREFIX.lower() + "afk"):
        return True
    mention_forms = []
    if bot.user:
        mention_forms.extend((f"<@{bot.user.id}>", f"<@!{bot.user.id}>"))
    for mention in mention_forms:
        if lowered.startswith(mention.lower()):
            rest = content[len(mention):].lstrip().lower()
            return rest.startswith("afk")
    return False


@bot.event
async def on_member_join(member: discord.Member):
    if member.bot:
        return
    role_id = db.get_autorole(member.guild.id)
    if role_id:
        role = member.guild.get_role(role_id)
        if role:
            try:
                await member.add_roles(role, reason="ZeroX autorole")
            except (discord.Forbidden, discord.HTTPException):
                pass
    channel_id = db.get_welcome_channel(member.guild.id)
    if not channel_id:
        return
    channel = member.guild.get_channel(channel_id)
    if channel is None:
        return
    template = db.get_welcome_message(member.guild.id) or "Welcome {user} to {server}!"
    text = (
        template.replace("{user}", member.mention)
        .replace("{server}", member.guild.name)
        .replace("{count}", str(member.guild.member_count or 0))
    )
    cards = bot.get_cog("Engagement")
    card = await cards.welcome_file(member) if cards else None
    try:
        await channel.send(truncate(text, 2000), file=card) if card else await channel.send(truncate(text, 2000))
    except discord.HTTPException:
        pass


@bot.event
async def on_message(message: discord.Message):
    if message.author.bot or message.guild is None:
        return

    author_tier = get_user_tier(message.author)
    if author_tier < TIER_MOD:
        try:
            if await run_automod(message):
                return
        except Exception:
            log.exception("Automod failed for message %s", message.id)

    if not _is_afk_command(message.content):
        if db.get_afk(message.guild.id, message.author.id):
            db.clear_afk(message.guild.id, message.author.id)
            try:
                await message.channel.send(f"👋 Welcome back, {message.author.mention}. AFK removed.")
            except discord.HTTPException:
                pass

    afk_hits = []
    seen = set()
    for user in message.mentions:
        if user.id in seen or user.id == message.author.id:
            continue
        seen.add(user.id)
        row = db.get_afk(message.guild.id, user.id)
        if row:
            afk_hits.append(f"{user.mention} is AFK: {truncate(row[0], 120)}")
    if afk_hits:
        try:
            await message.channel.send("💤 " + " · ".join(afk_hits[:5]))
        except discord.HTTPException:
            pass

    await bot.process_commands(message)


@tasks.loop(seconds=10)
async def check_unmutes_loop():
    now_iso = datetime.now(timezone.utc).isoformat()
    expired = db.get_expired_mutes(now_iso)
    for guild_id, user_id in expired:
        try:
            guild = bot.get_guild(guild_id)
            if not guild:
                db.remove_mute(guild_id, user_id)
                continue

            member = guild.get_member(user_id)
            if not member:
                try:
                    member = await guild.fetch_member(user_id)
                except (discord.NotFound, discord.HTTPException):
                    member = None

            if member:
                muted_role_id = db.get_muted_role(guild_id)
                muted_role = guild.get_role(muted_role_id) if muted_role_id else None
                if not muted_role:
                    muted_role = discord.utils.get(guild.roles, name="Muted")
                if muted_role and muted_role in member.roles:
                    try:
                        await member.remove_roles(muted_role, reason="ZeroX Mute: duration expired.")
                        mod_log_id = db.get_mod_log_channel(guild_id)
                        mod_log_channel = guild.get_channel(mod_log_id) if mod_log_id else None
                        if mod_log_channel:
                            await mod_log_channel.send(embed=discord.Embed(
                                title="🔊 User Unmuted",
                                description=f"{member.mention} was automatically unmuted (duration expired).",
                                color=discord.Color.green(),
                            ))
                    except (discord.Forbidden, discord.HTTPException):
                        log.warning("Failed to remove Muted role from %s in %s", member, guild)
                        continue
            db.remove_mute(guild_id, user_id)
        except Exception:
            log.exception("Unmute loop failed for guild %s user %s", guild_id, user_id)


@check_unmutes_loop.before_loop
async def before_check_unmutes_loop():
    await bot.wait_until_ready()


@tasks.loop(seconds=10)
async def check_reminders_loop():
    now_iso = datetime.now(timezone.utc).isoformat()
    due = db.get_due_reminders(now_iso)
    for reminder_id, guild_id, channel_id, user_id, text in due:
        try:
            channel = bot.get_channel(channel_id)
            if channel:
                try:
                    await channel.send(f"⏰ <@{user_id}> reminder: {text}")
                except discord.HTTPException:
                    pass
            db.remove_reminder(reminder_id)
        except Exception:
            log.exception("Reminder loop failed for reminder %s", reminder_id)


@check_reminders_loop.before_loop
async def before_check_reminders_loop():
    await bot.wait_until_ready()


@bot.event
async def on_command_error(ctx, error):
    if getattr(ctx, "command", None) and getattr(ctx.command, "has_error_handler", lambda: False)():
        return

    if isinstance(error, commands.CommandInvokeError) and error.original:
        error = error.original

    quote_errors = tuple(
        getattr(commands, name)
        for name in ("UnexpectedQuoteError", "ExpectedClosingQuoteError", "InvalidEndOfQuoteError")
        if hasattr(commands, name)
    )
    if quote_errors and isinstance(error, quote_errors):
        error = commands.BadArgument("Check your quotes and try again.")

    if isinstance(error, commands.CommandNotFound):
        # "@ZeroX check server stats" from an owner / admin / Bot Controller is an AI request, not a typo.
        if str(ctx.prefix or "").startswith("<@") and isinstance(ctx.author, discord.Member):
            from zeroai.core.access import is_admin_or_owner

            if is_admin_or_owner(ctx.author):
                return
        attempted = ctx.invoked_with or ""
        names = []
        for command in bot.commands:
            names.append(command.name)
            names.extend(command.aliases)
        matches = difflib.get_close_matches(attempted, names, n=1, cutoff=0.55)
        suggestion = f" Did you mean `{PREFIX}{matches[0]}`?" if matches else ""
        await ctx.send(
            f"❓ Unknown command `{PREFIX}{attempted}`.{suggestion} Use `{PREFIX}help` to browse commands.",
            delete_after=12,
        )
        return

    embed = discord.Embed(title="❌ Command Error", color=discord.Color.red())
    usage = command_usage(ctx.command, PREFIX) if ctx.command else f"{PREFIX}help"

    if isinstance(error, commands.MissingPermissions):
        embed.description = f"You lack the Discord permissions to run this command: `{', '.join(error.missing_permissions)}`."
    elif isinstance(error, commands.BotMissingPermissions):
        embed.description = (
            "I am missing Discord permissions: "
            f"`{', '.join(error.missing_permissions)}`. Move my role up or re-invite me."
        )
    elif isinstance(error, commands.MissingRequiredArgument):
        embed.title = "❓ How to use this"
        embed.description = (
            f"Missing {friendly_param(error.param.name)}.\n\n"
            f"**Try:** `{usage}`\n"
            f"Or `{PREFIX}help {ctx.command.name}` for examples."
        )
    elif isinstance(error, (commands.MemberNotFound, commands.UserNotFound)):
        embed.description = (
            f"Couldn't find that person. Mention them, use their name, or paste their ID.\n"
            f"**Try:** `{usage}`"
        )
    elif isinstance(error, commands.RoleNotFound):
        embed.description = (
            f"Couldn't find that role. Mention it or type its name.\n"
            f"**Try:** `{usage}`"
        )
    elif isinstance(error, commands.ChannelNotFound):
        embed.description = (
            f"Couldn't find that channel. Mention it or type its name.\n"
            f"**Try:** `{usage}`"
        )
    elif isinstance(error, commands.BadArgument):
        embed.description = f"{error}\n\n**Try:** `{usage}`"
    elif isinstance(error, commands.CommandOnCooldown):
        embed.description = f"Slow down — try again in **{error.retry_after:.1f}s**."
    elif isinstance(error, commands.CheckFailure):
        embed.description = str(error)
    elif isinstance(error, commands.NoPrivateMessage):
        embed.description = "This command can only be used inside a Discord server."
    else:
        embed.description = "An unexpected error occurred. Staff have been notified."
        log.error(
            "Error in command '%s'",
            ctx.command,
            exc_info=(type(error), error, error.__traceback__),
        )

    try:
        await ctx.send(embed=embed)
    except discord.HTTPException:
        pass


@bot.event
async def on_application_command_error(ctx, error):
    embed = discord.Embed(title="❌ Command Error", color=discord.Color.red())

    if isinstance(error, discord.ApplicationCommandInvokeError):
        error = error.original

    if isinstance(error, commands.CheckFailure):
        embed.description = str(error)
    elif isinstance(error, commands.CommandOnCooldown):
        embed.description = f"This command is on cooldown. Please retry in {error.retry_after:.2f}s."
    else:
        embed.description = "An unexpected error occurred. Staff have been notified."
        log.error(
            "Application command error",
            exc_info=(type(error), error, error.__traceback__),
        )

    try:
        await ctx.respond(embed=embed, ephemeral=True)
    except Exception:
        pass


def main():
    if sys.version_info < (3, 10):
        log.error("ZeroX requires Python 3.10 or newer. You have %s.", sys.version.split()[0])
        sys.exit(1)

    if not TOKEN or TOKEN == "your_bot_token_here":
        log.error("No DISCORD_TOKEN set in .env. Copy .env.example to .env and add your bot token.")
        sys.exit(1)

    os.makedirs(os.path.join(os.path.dirname(os.path.abspath(__file__)), "cogs"), exist_ok=True)

    for cog in COGS:
        try:
            bot.load_extension(cog)
            log.info("Extension '%s' loaded successfully.", cog)
        except Exception:
            log.exception("Failed to load extension '%s'", cog)
            sys.exit(1)

    bot.run(TOKEN)


if __name__ == "__main__":
    main()
