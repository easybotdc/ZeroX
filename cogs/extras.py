import random
from datetime import datetime, timezone

import discord
from discord.ext import commands, tasks

from database import get_db
from utils.permissions import has_tier, get_user_tier, TIER_MEMBER, TIER_MOD, TIER_ADMIN
from utils.helpers import (
    parse_duration_from_start, format_duration, truncate, embed_text,
)
from utils.converters import FriendlyMember

db = get_db()

TAG_NAME_MAX = 32
DEFAULT_WELCOME = "Welcome {user} to {server}!"


async def pick_giveaway_winners(channel, message_id: int, prize: str, winner_count: int) -> str:
    try:
        message = await channel.fetch_message(message_id)
    except (discord.NotFound, discord.HTTPException):
        return f"Giveaway for **{truncate(prize, 80)}** ended, but I couldn't find the message."

    entrants = []
    for reaction in message.reactions:
        if str(reaction.emoji) == "🎉":
            try:
                entrants = [user async for user in reaction.users() if not user.bot]
            except discord.HTTPException:
                entrants = []
            break

    if not entrants:
        return f"🎉 Giveaway for **{truncate(prize, 80)}** ended with no valid entries."

    picked = random.sample(entrants, k=min(winner_count, len(entrants)))
    mentions = ", ".join(user.mention for user in picked)
    return f"🎉 Congratulations {mentions}! You won **{truncate(prize, 80)}**."


class Extras(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.check_giveaways.start()

    def cog_unload(self):
        self.check_giveaways.cancel()

    @tasks.loop(seconds=15)
    async def check_giveaways(self):
        now_iso = datetime.now(timezone.utc).isoformat()
        try:
            due = db.get_due_giveaways(now_iso)
        except Exception:
            return
        for giveaway_id, guild_id, channel_id, message_id, prize, winners in due:
            try:
                channel = self.bot.get_channel(channel_id)
                if channel is None:
                    try:
                        channel = await self.bot.fetch_channel(channel_id)
                    except discord.NotFound:
                        db.end_giveaway(giveaway_id)
                        continue
                    except discord.HTTPException:
                        continue
                text = await pick_giveaway_winners(channel, message_id, prize, winners)
                try:
                    await channel.send(text)
                except discord.HTTPException:
                    pass
                db.end_giveaway(giveaway_id)
            except Exception:
                continue

    @check_giveaways.before_loop
    async def before_check_giveaways(self):
        await self.bot.wait_until_ready()

    @commands.command(
        name="afk",
        description="Marks you as AFK until you talk again.",
        extras={"usage": "afk [message]", "example": "afk grabbing food"},
    )
    @has_tier(TIER_MEMBER)
    async def afk(self, ctx, *, message: str = "AFK"):
        text = truncate(message, 200)
        db.set_afk(ctx.guild.id, ctx.author.id, text, datetime.now(timezone.utc).isoformat())
        await ctx.send(f"💤 {ctx.author.mention} is now AFK: {text}")

    @commands.command(
        name="tag",
        description="Shows a saved server tag.",
        extras={"usage": "tag name", "example": "tag rules"},
    )
    @has_tier(TIER_MEMBER)
    async def tag(self, ctx, *, name: str):
        row = db.get_tag(ctx.guild.id, name)
        if not row:
            return await ctx.send(f"❌ No tag named `{truncate(name, 40)}`. Try `tags` to list them.")
        await ctx.send(truncate(row[0], 2000))

    @commands.command(
        name="tagcreate",
        description="Creates a server tag.",
        extras={"usage": "tagcreate name content", "example": "tagcreate rules Be kind."},
    )
    @has_tier(TIER_MEMBER)
    async def tagcreate(self, ctx, name: str, *, content: str):
        clean = name.strip().lower()
        if not clean or len(clean) > TAG_NAME_MAX or " " in clean:
            return await ctx.send("❌ Tag names must be one word, up to 32 characters.")
        if not db.set_tag(ctx.guild.id, clean, truncate(content, 1000), ctx.author.id):
            return await ctx.send(f"❌ A tag named `{clean}` already exists.")
        await ctx.send(f"🏷️ Created tag `{clean}`.")

    @commands.command(
        name="tagdelete",
        description="Deletes a server tag you own (staff can delete any).",
        extras={"usage": "tagdelete name", "example": "tagdelete rules"},
    )
    @has_tier(TIER_MEMBER)
    async def tagdelete(self, ctx, *, name: str):
        row = db.get_tag(ctx.guild.id, name)
        if not row:
            return await ctx.send("❌ That tag does not exist.")
        owner_id = row[1]
        if owner_id != ctx.author.id and get_user_tier(ctx.author) < TIER_MOD:
            return await ctx.send("❌ You can only delete tags you created.")
        db.delete_tag(ctx.guild.id, name)
        await ctx.send(f"🗑️ Deleted tag `{name.strip().lower()}`.")

    @commands.command(name="tags", description="Lists saved server tags.")
    @has_tier(TIER_MEMBER)
    async def tags(self, ctx):
        names = db.list_tags(ctx.guild.id)
        if not names:
            return await ctx.send("No tags yet. Create one with `tagcreate name content`.")
        listing = ", ".join(f"`{name}`" for name in names[:80])
        extra = f"\n…and {len(names) - 80} more." if len(names) > 80 else ""
        await ctx.send(f"**{len(names)} tags:** {listing}{extra}")

    @commands.command(
        name="note",
        description="Adds a staff note about a member.",
        extras={"usage": "note @user text", "example": "note alex warned in #general"},
    )
    @has_tier(TIER_MOD)
    async def note(self, ctx, member: FriendlyMember, *, text: str):
        note_id = db.add_note(ctx.guild.id, member.id, ctx.author.id, truncate(text, 500))
        await ctx.send(f"📝 Note `{note_id}` added for {member.mention}.")

    @commands.command(
        name="notes",
        description="Lists staff notes for a member.",
        extras={"usage": "notes @user", "example": "notes alex"},
    )
    @has_tier(TIER_MOD)
    async def notes(self, ctx, member: FriendlyMember):
        rows = db.get_notes(ctx.guild.id, member.id)
        if not rows:
            return await ctx.send(f"No notes for {member.mention}.")
        embed = discord.Embed(title=f"Notes for {member}", color=discord.Color.blurple())
        for note_id, author_id, text, created_at in rows[:10]:
            embed.add_field(
                name=f"#{note_id} · <t:{int(datetime.fromisoformat(str(created_at)).timestamp())}:d>"
                if _is_iso(created_at) else f"#{note_id}",
                value=f"{embed_text(text, 200)}\nby <@{author_id}>",
                inline=False,
            )
        if len(rows) > 10:
            embed.set_footer(text=f"Showing 10 of {len(rows)}")
        await ctx.send(embed=embed)

    @commands.command(
        name="delnote",
        description="Deletes a staff note by ID.",
        extras={"usage": "delnote 3", "example": "delnote 3"},
    )
    @has_tier(TIER_MOD)
    async def delnote(self, ctx, note_id: int):
        if not db.delete_note(ctx.guild.id, note_id):
            return await ctx.send("❌ That note was not found.")
        await ctx.send(f"🗑️ Deleted note `{note_id}`.")

    @commands.command(
        name="suggest",
        description="Submits a server suggestion.",
        extras={"usage": "suggest idea", "example": "suggest add a movie night"},
    )
    @has_tier(TIER_MEMBER)
    async def suggest(self, ctx, *, text: str):
        suggestion_id = db.add_suggestion(ctx.guild.id, ctx.author.id, truncate(text, 500))
        await ctx.send(f"💡 Suggestion `{suggestion_id}` submitted.")

    @commands.command(name="suggestions", description="Lists open server suggestions.")
    @has_tier(TIER_MOD)
    async def suggestions(self, ctx):
        rows = db.list_suggestions(ctx.guild.id, "open")
        if not rows:
            return await ctx.send("No open suggestions.")
        embed = discord.Embed(title="Open suggestions", color=discord.Color.gold())
        for suggestion_id, user_id, text, _status, _created in rows[:10]:
            embed.add_field(
                name=f"#{suggestion_id}",
                value=f"{embed_text(text, 200)}\nby <@{user_id}>",
                inline=False,
            )
        if len(rows) > 10:
            embed.set_footer(text=f"Showing 10 of {len(rows)}")
        await ctx.send(embed=embed)

    @commands.command(
        name="approvesuggest",
        description="Approves a suggestion.",
        extras={"usage": "approvesuggest 3", "example": "approvesuggest 3"},
    )
    @has_tier(TIER_ADMIN)
    async def approvesuggest(self, ctx, suggestion_id: int):
        if not db.set_suggestion_status(ctx.guild.id, suggestion_id, "approved"):
            return await ctx.send("❌ That suggestion was not found.")
        await ctx.send(f"✅ Approved suggestion `{suggestion_id}`.")

    @commands.command(
        name="denysuggest",
        description="Denies a suggestion.",
        extras={"usage": "denysuggest 3", "example": "denysuggest 3"},
    )
    @has_tier(TIER_ADMIN)
    async def denysuggest(self, ctx, suggestion_id: int):
        if not db.set_suggestion_status(ctx.guild.id, suggestion_id, "denied"):
            return await ctx.send("❌ That suggestion was not found.")
        await ctx.send(f"❌ Denied suggestion `{suggestion_id}`.")

    @commands.command(
        name="giveaway",
        description="Starts a reaction giveaway.",
        extras={"usage": "giveaway 1h [winners] prize", "example": "giveaway 1h 1 Nitro"},
    )
    @has_tier(TIER_ADMIN)
    async def giveaway(self, ctx, *, rest: str):
        try:
            delta, leftover = parse_duration_from_start(rest)
        except ValueError as e:
            return await ctx.send(f"❌ {e}")
        if not leftover:
            return await ctx.send("❌ What is the prize? Example: `giveaway 1h 1 Nitro`.")
        winner_count = 1
        tokens = leftover.split()
        if tokens[0].isdigit():
            winner_count = int(tokens[0])
            leftover = " ".join(tokens[1:]).strip()
        if winner_count < 1 or winner_count > 10:
            return await ctx.send("❌ Winners must be between 1 and 10.")
        if not leftover:
            return await ctx.send("❌ What is the prize?")
        seconds = int(delta.total_seconds())
        if seconds < 30:
            return await ctx.send("❌ Giveaways must last at least 30 seconds.")
        if seconds > 60 * 60 * 24 * 30:
            return await ctx.send("❌ Giveaways can last at most 30 days.")

        end_at = datetime.now(timezone.utc) + delta
        embed = discord.Embed(
            title="🎉 Giveaway",
            description=f"**{truncate(leftover, 200)}**\nReact with 🎉 to enter.",
            color=discord.Color.gold(),
            timestamp=end_at,
        )
        embed.add_field(name="Winners", value=str(winner_count))
        embed.add_field(name="Ends", value=f"<t:{int(end_at.timestamp())}:R>")
        embed.set_footer(text=f"Hosted by {ctx.author}")
        message = await ctx.send(embed=embed)
        try:
            await message.add_reaction("🎉")
        except discord.HTTPException:
            pass
        giveaway_id = db.add_giveaway(
            ctx.guild.id, ctx.channel.id, message.id, leftover, winner_count, end_at.isoformat()
        )
        await ctx.send(f"Giveaway `{giveaway_id}` started. Ends in **{format_duration(delta)}**.", delete_after=8)

    @commands.command(
        name="endgiveaway",
        description="Ends a giveaway early.",
        extras={"usage": "endgiveaway 3", "example": "endgiveaway 3"},
    )
    @has_tier(TIER_ADMIN)
    async def endgiveaway(self, ctx, giveaway_id: int):
        row = db.get_giveaway(giveaway_id)
        if not row or row[1] != ctx.guild.id:
            return await ctx.send("❌ That giveaway was not found here.")
        _gid, _guild_id, channel_id, message_id, prize, winners, ended = row
        if ended:
            return await ctx.send("That giveaway already ended. Use `reroll` to pick again.")
        channel = ctx.guild.get_channel(channel_id) or ctx.channel
        text = await pick_giveaway_winners(channel, message_id, prize, winners)
        db.end_giveaway(giveaway_id)
        await ctx.send(text)

    @commands.command(
        name="reroll",
        description="Picks new winners for an ended giveaway.",
        extras={"usage": "reroll 3", "example": "reroll 3"},
    )
    @has_tier(TIER_ADMIN)
    async def reroll(self, ctx, giveaway_id: int):
        row = db.get_giveaway(giveaway_id)
        if not row or row[1] != ctx.guild.id:
            return await ctx.send("❌ That giveaway was not found here.")
        _gid, _guild_id, channel_id, message_id, prize, winners, ended = row
        if not ended:
            return await ctx.send("That giveaway is still running. Use `endgiveaway` first.")
        channel = ctx.guild.get_channel(channel_id) or ctx.channel
        await ctx.send(await pick_giveaway_winners(channel, message_id, prize, winners))


def _is_iso(value) -> bool:
    try:
        datetime.fromisoformat(str(value))
        return True
    except (TypeError, ValueError):
        return False


def setup(bot):
    bot.add_cog(Extras(bot))
