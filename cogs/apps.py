"""Discord "Apps" menu commands: right-click a member or a message → Apps → ZeroX action. No AI."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import discord
from discord.ext import commands

from database import get_db
from utils import economy_db as eco
from utils.helpers import truncate
from utils.permissions import TIER_NAMES, TIER_NO_ACCESS, get_user_tier

db = get_db()


def _no_access(ctx: discord.ApplicationContext) -> bool:
    return ctx.guild is None or get_user_tier(ctx.author) == TIER_NO_ACCESS


class Apps(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    async def _deny(self, ctx: discord.ApplicationContext) -> bool:
        if _no_access(ctx):
            await ctx.respond("You can't use ZeroX here.", ephemeral=True)
            return True
        return False

    # ---------- right-click a member ----------

    @discord.user_command(name="User Info")
    async def user_info(self, ctx: discord.ApplicationContext, member: discord.Member) -> None:
        if await self._deny(ctx):
            return
        if not isinstance(member, discord.Member):
            await ctx.respond("That user isn't in this server.", ephemeral=True)
            return
        e = discord.Embed(title=member.display_name, colour=member.colour if member.colour.value else discord.Colour(0x8A5CFF))
        e.set_thumbnail(url=member.display_avatar.url)
        e.add_field(name="Username", value=str(member))
        e.add_field(name="ZeroX rank", value=TIER_NAMES.get(get_user_tier(member), "—"))
        e.add_field(name="Account created", value=discord.utils.format_dt(member.created_at, "R"))
        if member.joined_at:
            e.add_field(name="Joined", value=discord.utils.format_dt(member.joined_at, "R"))
        roles = [r.mention for r in sorted(member.roles, key=lambda r: r.position, reverse=True) if not r.is_default()]
        e.add_field(name=f"Roles ({len(roles)})", value=truncate(" ".join(roles) or "none", 1000), inline=False)
        acc = await asyncio.to_thread(eco.account, ctx.guild.id, member.id)
        e.add_field(name="Coins", value=f"🪙 {acc['wallet'] + acc['bank']:,}")
        e.set_footer(text=f"ID {member.id}")
        await ctx.respond(embed=e, ephemeral=True)

    @discord.user_command(name="Avatar")
    async def avatar(self, ctx: discord.ApplicationContext, member: discord.Member) -> None:
        if await self._deny(ctx):
            return
        e = discord.Embed(title=f"{member.display_name}'s avatar", colour=discord.Colour(0x8A5CFF))
        e.set_image(url=member.display_avatar.with_size(1024).url)
        await ctx.respond(embed=e, ephemeral=True)

    @discord.user_command(name="Balance")
    async def balance(self, ctx: discord.ApplicationContext, member: discord.Member) -> None:
        if await self._deny(ctx):
            return
        acc = await asyncio.to_thread(eco.account, ctx.guild.id, member.id)
        await ctx.respond(
            f"🪙 **{member.display_name}** — wallet {acc['wallet']:,} · bank {acc['bank']:,} · total {acc['wallet'] + acc['bank']:,}",
            ephemeral=True,
        )

    # ---------- right-click a message ----------

    @discord.message_command(name="Report Message")
    async def report_message(self, ctx: discord.ApplicationContext, message: discord.Message) -> None:
        if await self._deny(ctx):
            return
        if message.author.id == ctx.author.id:
            await ctx.respond("You can't report your own message.", ephemeral=True)
            return
        reason = f"Reported message in #{getattr(message.channel, 'name', '?')}: {truncate(message.content or '(no text)', 300)}"
        report_id = await asyncio.to_thread(db.add_report, ctx.guild.id, ctx.author.id, message.author.id, reason)
        channel_id = db.get_report_channel(ctx.guild.id)
        channel = ctx.guild.get_channel(channel_id) if channel_id else None
        if channel is not None:
            e = discord.Embed(title=f"🚩 Report #{report_id}", description=truncate(message.content or "(no text)", 1500),
                              colour=discord.Colour.red(), timestamp=datetime.now(timezone.utc))
            e.add_field(name="Author", value=f"{message.author.mention} ({message.author.id})")
            e.add_field(name="Reported by", value=ctx.author.mention)
            e.add_field(name="Message", value=f"[Jump to message]({message.jump_url})", inline=False)
            if message.attachments:
                e.add_field(name="Attachments", value="\n".join(a.url for a in message.attachments[:3]), inline=False)
            try:
                await channel.send(embed=e, allowed_mentions=discord.AllowedMentions.none())
            except discord.HTTPException:
                pass
        note = "" if channel is not None else " (no report channel is set, so staff will see it with `!reports`)"
        await ctx.respond(f"✅ Reported to staff as report #{report_id}{note}. Thanks!", ephemeral=True)

    @discord.message_command(name="Bookmark")
    async def bookmark(self, ctx: discord.ApplicationContext, message: discord.Message) -> None:
        if await self._deny(ctx):
            return
        e = discord.Embed(description=truncate(message.content or "(no text)", 3000), colour=discord.Colour(0x3498DB),
                          timestamp=message.created_at)
        e.set_author(name=message.author.display_name, icon_url=message.author.display_avatar.url)
        e.add_field(name="Source", value=f"[Jump to message]({message.jump_url}) in {ctx.guild.name}")
        if message.attachments:
            e.add_field(name="Attachments", value="\n".join(a.url for a in message.attachments[:3]), inline=False)
        try:
            await ctx.author.send("🔖 Bookmarked:", embed=e)
        except discord.HTTPException:
            await ctx.respond("I couldn't DM you — turn on DMs from server members, then try again.", ephemeral=True)
            return
        await ctx.respond("🔖 Saved to your DMs.", ephemeral=True)

    @discord.message_command(name="Quote")
    async def quote(self, ctx: discord.ApplicationContext, message: discord.Message) -> None:
        if await self._deny(ctx):
            return
        if not (message.content or message.attachments):
            await ctx.respond("That message has nothing to quote.", ephemeral=True)
            return
        e = discord.Embed(description=f"“{truncate(message.content or '', 1800)}”", colour=discord.Colour(0x8A5CFF),
                          timestamp=message.created_at)
        e.set_author(name=message.author.display_name, icon_url=message.author.display_avatar.url)
        e.add_field(name="\u200b", value=f"[Original message]({message.jump_url})")
        if message.attachments and (message.attachments[0].content_type or "").startswith("image"):
            e.set_image(url=message.attachments[0].url)
        e.set_footer(text=f"Quoted by {ctx.author.display_name}")
        await ctx.respond(embed=e, allowed_mentions=discord.AllowedMentions.none())


def setup(bot: commands.Bot) -> None:
    bot.add_cog(Apps(bot))
