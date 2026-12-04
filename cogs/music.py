"""Music: internet radio (searched on radio-browser.info, an open station directory) and direct audio links.

No YouTube/Spotify: their terms forbid bots streaming from them. Needs FFmpeg on PATH (or FFMPEG_PATH in .env)
and PyNaCl (installed with py-cord[voice])."""

from __future__ import annotations

import asyncio
import os
import shutil
from urllib.parse import quote, urlparse

import aiohttp
import discord
from discord.ext import commands, tasks

from cogs.toolkit import safe_url
from utils.helpers import truncate
from utils.permissions import TIER_MEMBER, has_tier

BLOCKED = ("youtube.com", "youtu.be", "spotify.com", "soundcloud.com", "music.apple.com", "deezer.com", "tidal.com")
FFMPEG_BEFORE = "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5"


def ffmpeg_path() -> str | None:
    return os.getenv("FFMPEG_PATH") or shutil.which("ffmpeg")


class Music(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._now: dict[int, dict] = {}
        self._search: dict[int, list[dict]] = {}
        self._volume: dict[int, float] = {}
        self._alone: dict[int, int] = {}
        self.idle_loop.start()

    def cog_unload(self) -> None:
        self.idle_loop.cancel()

    async def shutdown(self) -> None:
        for vc in list(self.bot.voice_clients):
            try:
                await vc.disconnect(force=True)
            except Exception:  # noqa: BLE001
                pass

    async def _join(self, ctx: commands.Context) -> discord.VoiceClient | None:
        if ffmpeg_path() is None:
            await ctx.send("❌ Music needs **FFmpeg** installed on the bot's computer (or `FFMPEG_PATH` in .env).")
            return None
        voice = getattr(ctx.author, "voice", None)
        if voice is None or voice.channel is None:
            await ctx.send("❌ Join a voice channel first.")
            return None
        vc: discord.VoiceClient | None = ctx.guild.voice_client
        if vc and vc.channel != voice.channel:
            if vc.is_playing() and any(not m.bot for m in vc.channel.members):
                await ctx.send(f"❌ I'm already playing in {vc.channel.mention}. Join it, or ask them to `stop`.")
                return None
            await vc.move_to(voice.channel)
            return vc
        if vc is None:
            perms = voice.channel.permissions_for(ctx.guild.me)
            if not (perms.connect and perms.speak):
                await ctx.send("❌ I need Connect and Speak in that voice channel.")
                return None
            try:
                vc = await voice.channel.connect(timeout=15)
            except (discord.ClientException, asyncio.TimeoutError, RuntimeError) as exc:
                await ctx.send(f"❌ I couldn't join voice: {exc} (is PyNaCl installed?)")
                return None
        return vc

    async def _start(self, ctx: commands.Context, url: str, title: str, extra: str = "") -> None:
        vc = await self._join(ctx)
        if vc is None:
            return
        if vc.is_playing() or vc.is_paused():
            vc.stop()
        src = discord.PCMVolumeTransformer(discord.FFmpegPCMAudio(url, executable=ffmpeg_path(), before_options=FFMPEG_BEFORE, options="-vn"),
                                           volume=self._volume.get(ctx.guild.id, 0.5))
        vc.play(src)
        self._now[ctx.guild.id] = {"title": title, "url": url, "by": ctx.author.id}
        await ctx.send(f"🎶 Now playing **{truncate(title, 100)}** in {vc.channel.mention}{extra}")

    async def _stations(self, query: str) -> list[dict]:
        url = f"https://all.api.radio-browser.info/json/stations/search?name={quote(query)}&limit=8&hidebroken=true&order=clickcount&reverse=true"
        async with aiohttp.ClientSession(headers={"User-Agent": "ZeroX/1.0 (Discord bot)"}, timeout=aiohttp.ClientTimeout(total=12)) as s:
            async with s.get(url) as r:
                data = await r.json(content_type=None)
        if not data:  # nothing by name: try tags (genres like jazz, lofi, rock)
            async with aiohttp.ClientSession(headers={"User-Agent": "ZeroX/1.0 (Discord bot)"}, timeout=aiohttp.ClientTimeout(total=12)) as s:
                async with s.get(url.replace("?name=", "?tag=")) as r:
                    data = await r.json(content_type=None)
        return [d for d in data if d.get("url_resolved", "").startswith(("http://", "https://"))][:8]

    @commands.command(name="radios", aliases=["radiosearch", "stations"], description="Search internet radio stations.",
                      extras={"usage": "radios query", "example": "radios lofi"})
    @has_tier(TIER_MEMBER)
    async def radios(self, ctx: commands.Context, *, query: str) -> None:
        try:
            found = await self._stations(query)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            await ctx.send("❌ The radio directory isn't answering right now. Try again in a minute.")
            return
        if not found:
            await ctx.send("No stations found. Try a genre like `lofi`, `jazz`, `rock` or a station name.")
            return
        self._search[ctx.guild.id] = found
        lines = [f"`{i + 1}.` **{truncate(s['name'].strip(), 60)}** · {s.get('countrycode') or '🌐'} · {truncate(s.get('tags') or '', 40)}"
                 for i, s in enumerate(found)]
        await ctx.send(embed=discord.Embed(title=f"📻 Stations for “{truncate(query, 40)}”", description="\n".join(lines),
                                           colour=discord.Colour.teal()).set_footer(text=f"Play one: {ctx.clean_prefix}radio 2"))

    @commands.command(name="radio", description="Play an internet radio station in your voice channel.",
                      extras={"usage": "radio query|number", "example": "radio lofi"})
    @has_tier(TIER_MEMBER)
    async def radio(self, ctx: commands.Context, *, query: str) -> None:
        last = self._search.get(ctx.guild.id) or []
        if query.isdigit() and 1 <= int(query) <= len(last):
            station = last[int(query) - 1]
        else:
            try:
                found = await self._stations(query)
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
                await ctx.send("❌ The radio directory isn't answering right now.")
                return
            if not found:
                await ctx.send(f"No stations found. Search with `{ctx.clean_prefix}radios {query}`.")
                return
            station = found[0]
        await self._start(ctx, station["url_resolved"], station["name"].strip(), f" 📻 {station.get('countrycode') or ''}")

    @commands.command(name="play", aliases=["playurl"], description="Play a direct audio link (mp3/ogg/stream URL).",
                      extras={"usage": "play url", "example": "play https://example.com/song.mp3"})
    @has_tier(TIER_MEMBER)
    async def play(self, ctx: commands.Context, url: str) -> None:
        url = url.strip("<>")
        host = (urlparse(url).hostname or "").lower()
        if any(host == b or host.endswith("." + b) for b in BLOCKED):
            await ctx.send("❌ I can't stream from YouTube/Spotify/SoundCloud (their terms forbid it). Try `radio lofi` or a direct audio link.")
            return
        if not safe_url(url):
            await ctx.send("❌ Give a public http(s) link to an audio file or stream.")
            return
        await self._start(ctx, url, url.rsplit("/", 1)[-1] or host)

    def _same_channel(self, ctx: commands.Context) -> discord.VoiceClient | None:
        vc = ctx.guild.voice_client
        if vc is None:
            return None
        voice = getattr(ctx.author, "voice", None)
        return vc if voice and voice.channel == vc.channel else None

    @commands.command(name="stop", aliases=["leave", "disconnect"], description="Stops the music and leaves voice.")
    @has_tier(TIER_MEMBER)
    async def stop(self, ctx: commands.Context) -> None:
        vc = self._same_channel(ctx)
        if vc is None:
            await ctx.send("❌ I'm not playing in your voice channel.")
            return
        self._now.pop(ctx.guild.id, None)
        await vc.disconnect(force=True)
        await ctx.send("⏹️ Stopped.")

    @commands.command(name="volume", aliases=["vol"], description="Music volume, 0-150 %.", extras={"usage": "volume 0-150", "example": "volume 40"})
    @has_tier(TIER_MEMBER)
    async def volume(self, ctx: commands.Context, percent: int) -> None:
        vc = self._same_channel(ctx)
        if vc is None:
            await ctx.send("❌ I'm not playing in your voice channel.")
            return
        v = max(0, min(percent, 150)) / 100
        self._volume[ctx.guild.id] = v
        if isinstance(vc.source, discord.PCMVolumeTransformer):
            vc.source.volume = v
        await ctx.send(f"🔊 Volume {int(v * 100)}%.")

    @commands.command(name="np", aliases=["nowplaying"], description="What's playing now.")
    @has_tier(TIER_MEMBER)
    async def np(self, ctx: commands.Context) -> None:
        now = self._now.get(ctx.guild.id)
        vc = ctx.guild.voice_client
        if not now or vc is None or not vc.is_playing():
            await ctx.send("Nothing is playing.")
            return
        await ctx.send(f"🎶 **{truncate(now['title'], 100)}** in {vc.channel.mention} · started by <@{now['by']}> · volume "
                       f"{int(self._volume.get(ctx.guild.id, 0.5) * 100)}%", allowed_mentions=discord.AllowedMentions.none())

    @tasks.loop(seconds=60)
    async def idle_loop(self) -> None:
        for vc in list(self.bot.voice_clients):
            gid = vc.guild.id
            alone = not any(not m.bot for m in vc.channel.members)
            idle = not vc.is_playing()
            self._alone[gid] = self._alone.get(gid, 0) + 1 if (alone or idle) else 0
            if self._alone[gid] >= 2:  # 2 minutes alone or silent → leave
                self._alone.pop(gid, None)
                self._now.pop(gid, None)
                try:
                    await vc.disconnect(force=True)
                except Exception:  # noqa: BLE001
                    pass

    @idle_loop.before_loop
    async def _before(self) -> None:
        await self.bot.wait_until_ready()


def setup(bot: commands.Bot) -> None:
    bot.add_cog(Music(bot))
