"""Small AI helpers: translate and TL;DR (commands + right-click Apps). Same access as the AI itself:
server owner, Discord Administrators and Bot Controllers only. They use the server's AI budget."""

from __future__ import annotations

import discord
from discord.ext import commands

from utils.helpers import truncate
from zeroai.core.access import is_admin_or_owner

TRANSLATE_SYS = ("You are a translator. Translate the user's text into {lang}. Keep meaning, tone, emojis, mentions and formatting. "
                 "Reply with the translation only. If it's already in {lang}, reply with it unchanged.")
TLDR_SYS = ("You summarize Discord chat. Write a short TL;DR in {lang}: 3-6 bullet points with who said or decided what. "
            "No preamble. Never invent facts.")


class AIExtras(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    def _allowed(self, member: discord.abc.User | None) -> bool:
        return isinstance(member, discord.Member) and is_admin_or_owner(member)

    async def _complete(self, guild: discord.Guild, system: str, user: str, kind: str, max_tokens: int) -> str:
        ai = self.bot.get_cog("AI")
        client = await ai._ensure_openrouter() if ai else None
        if client is None:
            raise RuntimeError("the AI isn't configured (no OpenRouter key in .env)")
        text = await client.quick_complete(system=system, user=user, model=await client.model_for_guild(guild.id), guild_id=guild.id,
                                           max_tokens=max_tokens, kind=kind)
        if not text:
            raise RuntimeError("the AI didn't answer (budget reached or the provider failed) — try again")
        return text.strip()

    async def _history(self, channel: discord.abc.Messageable, limit: int) -> str:
        lines = []
        async for m in channel.history(limit=limit):
            if m.content and not m.author.bot:
                lines.append(f"{m.author.display_name}: {truncate(m.content, 400)}")
        return "\n".join(reversed(lines))

    @commands.command(name="translate", aliases=["translator"], description="AI translation (owner, Administrators and Bot Controllers).",
                      extras={"usage": "translate [language] text · or reply to a message", "example": "translate italian good morning"})
    @commands.guild_only()
    async def translate(self, ctx: commands.Context, *, text: str = "") -> None:
        if not self._allowed(ctx.author):
            await ctx.send("❌ The AI is only for the server owner, Administrators and Bot Controllers.")
            return
        lang, body = "English", text
        first, _, rest = text.partition(" ")
        if first.lower().rstrip(":") in LANG_WORDS:
            lang, body = LANG_WORDS[first.lower().rstrip(":")], rest
        ref = ctx.message.reference
        if not body.strip() and ref and ref.message_id:
            try:
                body = (ref.resolved or await ctx.channel.fetch_message(ref.message_id)).content
            except discord.HTTPException:
                body = ""
        if not body.strip():
            await ctx.send(f"❌ Give text (`{ctx.clean_prefix}translate italian hello`) or reply to a message.")
            return
        async with ctx.typing():
            try:
                out = await self._complete(ctx.guild, TRANSLATE_SYS.format(lang=lang), body[:3000], "translate", 900)
            except RuntimeError as exc:
                await ctx.send(f"❌ {exc}")
                return
        await ctx.send(f"🌐 **{lang}:** {truncate(out, 1900)}", allowed_mentions=discord.AllowedMentions.none())

    @commands.command(name="tldr", aliases=["summarize", "recap"], description="AI summary of the last messages here (owner, Administrators and Bot Controllers).",
                      extras={"usage": "tldr [messages 10-200]", "example": "tldr 100"})
    @commands.guild_only()
    async def tldr(self, ctx: commands.Context, count: int = 50) -> None:
        if not self._allowed(ctx.author):
            await ctx.send("❌ The AI is only for the server owner, Administrators and Bot Controllers.")
            return
        async with ctx.typing():
            chat = await self._history(ctx.channel, max(10, min(count, 200)) + 1)
            if not chat:
                await ctx.send("Nothing to summarize here.")
                return
            try:
                out = await self._complete(ctx.guild, TLDR_SYS.format(lang="English"), chat[-12000:], "tldr", 700)
            except RuntimeError as exc:
                await ctx.send(f"❌ {exc}")
                return
        await ctx.send(f"📝 **TL;DR** (last {count} messages)\n{truncate(out, 1900)}", allowed_mentions=discord.AllowedMentions.none())

    @discord.message_command(name="Translate (AI)")
    async def translate_menu(self, ctx: discord.ApplicationContext, message: discord.Message) -> None:
        if ctx.guild is None or not self._allowed(ctx.author):
            await ctx.respond("The AI is only for the server owner, Administrators and Bot Controllers.", ephemeral=True)
            return
        if not message.content:
            await ctx.respond("That message has no text.", ephemeral=True)
            return
        await ctx.defer(ephemeral=True)
        lang = {"it": "Italian", "es-ES": "Spanish", "fr": "French", "de": "German", "pt-BR": "Portuguese"}.get(str(ctx.locale), "English")
        try:
            out = await self._complete(ctx.guild, TRANSLATE_SYS.format(lang=lang), message.content[:3000], "translate", 900)
        except RuntimeError as exc:
            await ctx.followup.send(f"❌ {exc}", ephemeral=True)
            return
        await ctx.followup.send(f"🌐 **{lang}:** {truncate(out, 1900)}", ephemeral=True)

    @discord.message_command(name="TL;DR from here (AI)")
    async def tldr_menu(self, ctx: discord.ApplicationContext, message: discord.Message) -> None:
        if ctx.guild is None or not self._allowed(ctx.author):
            await ctx.respond("The AI is only for the server owner, Administrators and Bot Controllers.", ephemeral=True)
            return
        await ctx.defer(ephemeral=True)
        lines = [f"{message.author.display_name}: {truncate(message.content, 400)}"] if message.content else []
        async for m in message.channel.history(limit=150, after=message):
            if m.content and not m.author.bot:
                lines.append(f"{m.author.display_name}: {truncate(m.content, 400)}")
        if not lines:
            await ctx.followup.send("Nothing to summarize.", ephemeral=True)
            return
        try:
            out = await self._complete(ctx.guild, TLDR_SYS.format(lang="English"), "\n".join(lines)[-12000:], "tldr", 700)
        except RuntimeError as exc:
            await ctx.followup.send(f"❌ {exc}", ephemeral=True)
            return
        await ctx.followup.send(f"📝 **TL;DR** ({len(lines)} messages)\n{truncate(out, 1900)}", ephemeral=True)


LANG_WORDS = {w: name for name, words in {
    "English": ["en", "english", "inglese"], "Italian": ["it", "italian", "italiano"], "Spanish": ["es", "spanish", "español", "spagnolo"],
    "French": ["fr", "french", "français", "francese"], "German": ["de", "german", "deutsch", "tedesco"],
    "Portuguese": ["pt", "portuguese", "português", "portoghese"], "Russian": ["ru", "russian", "russo"], "Japanese": ["ja", "japanese", "giapponese"],
    "Chinese": ["zh", "chinese", "cinese"], "Korean": ["ko", "korean", "coreano"], "Arabic": ["ar", "arabic", "arabo"],
    "Turkish": ["tr", "turkish", "turco"], "Polish": ["pl", "polish", "polacco"], "Dutch": ["nl", "dutch", "olandese"],
    "Hindi": ["hi", "hindi"], "Ukrainian": ["uk", "ukrainian", "ucraino"],
}.items() for w in words}


def setup(bot: commands.Bot) -> None:
    bot.add_cog(AIExtras(bot))
