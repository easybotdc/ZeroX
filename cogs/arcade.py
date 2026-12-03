"""Arcade + Lookup: mini-games (typerace, scramble, reaction, blackjack, fight, truth/dare/nhie)
and lookups (weather, define, wiki, pokemon, qr, upsidedown, countdown). Everyone (Bot Member+) can use these."""

from __future__ import annotations

import asyncio
import random
import time
from urllib.parse import quote

import aiohttp
import discord
from discord.ext import commands

from utils.converters import FriendlyMember
from utils.helpers import truncate
from utils.permissions import TIER_MEMBER, has_tier

_UA = {"User-Agent": "ZeroXDiscordBot/1.0 (self-hosted)"}
_ZW = "\u200b"

SENTENCES = [
    "The quick brown fox jumps over the lazy dog.",
    "Pack my box with five dozen liquor jugs.",
    "Typing fast is cool but typing right is cooler.",
    "Every great server starts with a single channel.",
    "Discord bots never sleep, they just wait for commands.",
    "A smooth sea never made a skilled sailor.",
    "Practice makes progress, not perfection.",
    "Bright neon lights glow above the quiet city streets.",
    "Zero to hero takes one keystroke at a time.",
    "Coffee first, then we conquer the leaderboard.",
]
WORDS = [
    "galaxy", "keyboard", "dragon", "pyramid", "volcano", "penguin", "rainbow", "lantern", "thunder",
    "puzzle", "rocket", "jungle", "diamond", "wizard", "castle", "phoenix", "harbor", "glacier",
    "cactus", "meteor", "compass", "orbit", "falcon", "marble", "sunset", "whisper", "pixel", "zombie",
]
TRUTHS = [
    "What's the most embarrassing thing you've searched online?",
    "What's a hobby you secretly want to try?",
    "What's the weirdest food combo you actually like?",
    "Who in this server would survive a zombie apocalypse the longest?",
    "What's the last lie you told?",
    "What's your most-used emoji and why?",
    "What's a song you'd never admit you love?",
    "What's the longest you've gone without sleep?",
    "What's your worst habit?",
    "What's the funniest thing that happened to you this year?",
    "If you could swap lives with someone here for a day, who?",
    "What's a talent nobody here knows you have?",
]
DARES = [
    "Change your nickname to something the next person picks for 1 hour.",
    "Send a compliment to the last person who messaged.",
    "Type your next message with your elbows.",
    "Use only emojis for your next 3 messages.",
    "Share the 5th photo in your gallery (if it's safe!).",
    "Write a two-line poem about this server.",
    "Speak like a pirate for the next 10 minutes.",
    "Set your status to something embarrassing for 30 minutes.",
    "Describe your day using only movie titles.",
    "Do your best impression of a server moderator.",
    "Tell a joke — if nobody laughs, tell another.",
    "Rate everyone in voice chat out of 10 (nicely).",
]
NHIE = [
    "Never have I ever fallen asleep in a call.",
    "Never have I ever rage-quit a game.",
    "Never have I ever pretended to be busy to skip plans.",
    "Never have I ever sent a message to the wrong chat.",
    "Never have I ever stayed up all night gaming.",
    "Never have I ever laughed at my own joke before finishing it.",
    "Never have I ever forgotten someone's name right after hearing it.",
    "Never have I ever eaten food that fell on the floor.",
    "Never have I ever broken something and hidden it.",
    "Never have I ever talked to my pet like a person.",
    "Never have I ever read the last page of a book first.",
    "Never have I ever cried at a movie.",
]
ATTACKS = [
    "{a} throws a mean right hook at {b}",
    "{a} hits {b} with a flying keyboard",
    "{a} uses Ban Hammer on {b}",
    "{a} drop-kicks {b} into the spam channel",
    "{a} pings {b} 47 times",
    "{a} slaps {b} with a giant fish",
    "{a} casts Lag Storm on {b}",
    "{a} body-slams {b}",
]

_FLIP = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.,!?'\"()[]{}<>_&",
    "ɐqɔpǝɟƃɥᴉɾʞlɯuodbɹsʇnʌʍxʎz∀ꓭƆꓷƎℲ⅁HIſꓘ˥WNOԀΌꓤS⊥∩ΛMX⅄Z0ƖᄅƐㄣϛ9ㄥ86˙'¡¿,„)(][}{><‾⅋",
)


def _card_value(hand: list[str]) -> int:
    total, aces = 0, 0
    for c in hand:
        r = c[:-1]
        if r == "A":
            aces += 1
            total += 11
        elif r in ("K", "Q", "J"):
            total += 10
        else:
            total += int(r)
    while total > 21 and aces:
        total -= 10
        aces -= 1
    return total


def _new_deck() -> list[str]:
    deck = [f"{r}{s}" for s in "♠♥♦♣" for r in ["A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K"]]
    random.shuffle(deck)
    return deck


class BlackjackView(discord.ui.View):
    def __init__(self, player: discord.abc.User):
        super().__init__(timeout=90)
        self.player = player
        self.deck = _new_deck()
        self.hand = [self.deck.pop(), self.deck.pop()]
        self.dealer = [self.deck.pop(), self.deck.pop()]
        self.message: discord.Message | None = None

    def embed(self, *, reveal: bool = False, result: str = "") -> discord.Embed:
        dealer = " ".join(self.dealer) if reveal else f"{self.dealer[0]} 🂠"
        dv = _card_value(self.dealer) if reveal else "?"
        e = discord.Embed(title="🃏 Blackjack", colour=discord.Colour(0x2ECC71 if "win" in result else 0x8A5CFF))
        e.add_field(name=f"Your hand ({_card_value(self.hand)})", value=" ".join(self.hand), inline=False)
        e.add_field(name=f"Dealer ({dv})", value=dealer, inline=False)
        if result:
            e.description = f"**{result}**"
        e.set_footer(text=f"Player: {self.player.display_name}")
        return e

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.player.id:
            await interaction.response.send_message("Start your own game with `!blackjack` 🙂", ephemeral=True)
            return False
        return True

    async def _finish(self, interaction: discord.Interaction, result: str) -> None:
        for item in self.children:
            item.disabled = True
        self.stop()
        await interaction.response.edit_message(embed=self.embed(reveal=True, result=result), view=self)

    @discord.ui.button(label="Hit", style=discord.ButtonStyle.primary, emoji="➕")
    async def hit(self, button: discord.ui.Button, interaction: discord.Interaction) -> None:
        self.hand.append(self.deck.pop())
        v = _card_value(self.hand)
        if v > 21:
            await self._finish(interaction, "Bust! Dealer wins.")
        elif v == 21:
            await self._dealer_play(interaction)
        else:
            await interaction.response.edit_message(embed=self.embed(), view=self)

    @discord.ui.button(label="Stand", style=discord.ButtonStyle.secondary, emoji="✋")
    async def stand(self, button: discord.ui.Button, interaction: discord.Interaction) -> None:
        await self._dealer_play(interaction)

    async def _dealer_play(self, interaction: discord.Interaction) -> None:
        while _card_value(self.dealer) < 17:
            self.dealer.append(self.deck.pop())
        p, d = _card_value(self.hand), _card_value(self.dealer)
        if d > 21 or p > d:
            res = "You win! 🎉"
        elif p == d:
            res = "Push — it's a tie."
        else:
            res = "Dealer wins."
        await self._finish(interaction, res)

    async def on_timeout(self) -> None:
        for item in self.children:
            item.disabled = True
        if self.message:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass


class ReactionView(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=15)
        self.started = 0.0
        self.winner: discord.abc.User | None = None
        self.elapsed = 0.0

    @discord.ui.button(label="CLICK!", style=discord.ButtonStyle.success, emoji="⚡")
    async def click(self, button: discord.ui.Button, interaction: discord.Interaction) -> None:
        if self.winner is not None:
            await interaction.response.send_message("Too slow — someone beat you!", ephemeral=True)
            return
        self.elapsed = time.perf_counter() - self.started
        self.winner = interaction.user
        button.disabled = True
        self.stop()
        await interaction.response.edit_message(
            content=f"⚡ **{interaction.user.display_name}** wins in **{self.elapsed * 1000:.0f} ms**!", view=self
        )


WORDLE_WORDS = [
    "apple", "beach", "brain", "bread", "chair", "chess", "cloud", "crane", "dance", "dream", "eagle", "earth",
    "flame", "fruit", "ghost", "giant", "grape", "heart", "honey", "house", "juice", "knife", "laser", "lemon",
    "light", "magic", "mango", "music", "night", "ocean", "panda", "piano", "pilot", "pixel", "plant", "pizza",
    "queen", "radio", "river", "robot", "rhyme", "salad", "shark", "sheep", "skate", "smile", "snake", "space",
    "spoon", "storm", "sugar", "table", "tiger", "toast", "tower", "train", "water", "whale", "world", "zebra",
    "crown", "flute", "glove", "horse", "ninja", "candy", "coral", "frost", "lunar", "orbit", "quest", "sword",
]


def wordle_score(guess: str, answer: str) -> str:
    """🟩 right letter right spot, 🟨 in the word elsewhere, ⬛ not in the word (handles repeated letters)."""
    result = ["⬛"] * 5
    left: dict[str, int] = {}
    for i, (g, a) in enumerate(zip(guess, answer)):
        if g == a:
            result[i] = "🟩"
        else:
            left[a] = left.get(a, 0) + 1
    for i, g in enumerate(guess):
        if result[i] != "🟩" and left.get(g, 0) > 0:
            result[i] = "🟨"
            left[g] -= 1
    return "".join(result)


class HigherLowerView(discord.ui.View):
    def __init__(self, player: discord.abc.User):
        super().__init__(timeout=60)
        self.player = player
        self.current = random.randint(1, 100)
        self.streak = 0
        self.message: discord.Message | None = None

    def text(self, note: str = "") -> str:
        return (f"{note}\n" if note else "") + f"🔢 The number is **{self.current}**. Is the next one higher or lower? (1–100)\nStreak: **{self.streak}**"

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.player.id:
            await interaction.response.send_message("Start your own game with `!higherlower` 🙂", ephemeral=True)
            return False
        return True

    async def _guess(self, interaction: discord.Interaction, higher: bool) -> None:
        nxt = random.randint(1, 100)
        while nxt == self.current:
            nxt = random.randint(1, 100)
        right = (nxt > self.current) == higher
        if right:
            self.streak += 1
            self.current = nxt
            await interaction.response.edit_message(content=self.text(f"✅ It was **{nxt}**!"), view=self)
            return
        for item in self.children:
            item.disabled = True
        self.stop()
        await interaction.response.edit_message(
            content=f"❌ It was **{nxt}**. Game over with a streak of **{self.streak}**.", view=self
        )

    @discord.ui.button(label="Higher", style=discord.ButtonStyle.success, emoji="⬆️")
    async def higher(self, button: discord.ui.Button, interaction: discord.Interaction) -> None:
        await self._guess(interaction, True)

    @discord.ui.button(label="Lower", style=discord.ButtonStyle.danger, emoji="⬇️")
    async def lower(self, button: discord.ui.Button, interaction: discord.Interaction) -> None:
        await self._guess(interaction, False)

    async def on_timeout(self) -> None:
        for item in self.children:
            item.disabled = True
        if self.message:
            try:
                await self.message.edit(content=f"⏰ Time's up! Final streak: **{self.streak}**.", view=self)
            except discord.HTTPException:
                pass


class Arcade(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._session: aiohttp.ClientSession | None = None
        self._busy: set[int] = set()  # channels with a running chat game

    async def shutdown(self) -> None:
        """Close the HTTP session (called from ZeroXBot.close on exit)."""
        if self._session and not self._session.closed:
            await self._session.close()

    async def _get_json(self, url: str):
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10), headers=_UA)
        async with self._session.get(url) as r:
            if r.status != 200:
                return None
            return await r.json(content_type=None)

    def _claim(self, channel_id: int) -> bool:
        if channel_id in self._busy:
            return False
        self._busy.add(channel_id)
        return True

    # ---------------- Lookup ----------------

    @commands.command(name="weather", description="Current weather for a city.")
    @has_tier(TIER_MEMBER)
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def weather(self, ctx: commands.Context, *, city: str) -> None:
        async with ctx.typing():
            try:
                data = await self._get_json(f"https://wttr.in/{quote(city)}?format=j1")
            except Exception:
                data = None
        if not data or not data.get("current_condition"):
            await ctx.send(f"❌ Couldn't find weather for **{truncate(city, 60)}**.")
            return
        cur = data["current_condition"][0]
        area = (data.get("nearest_area") or [{}])[0]
        place = ", ".join(
            x[0]["value"] for x in (area.get("areaName"), area.get("country")) if x and x[0].get("value")
        ) or city
        desc = (cur.get("weatherDesc") or [{"value": ""}])[0]["value"]
        e = discord.Embed(title=f"🌤️ Weather in {place}", description=desc, colour=discord.Colour(0x3498DB))
        e.add_field(name="🌡️ Temp", value=f"{cur.get('temp_C')}°C / {cur.get('temp_F')}°F")
        e.add_field(name="🤔 Feels like", value=f"{cur.get('FeelsLikeC')}°C")
        e.add_field(name="💧 Humidity", value=f"{cur.get('humidity')}%")
        e.add_field(name="💨 Wind", value=f"{cur.get('windspeedKmph')} km/h {cur.get('winddir16Point', '')}")
        e.set_footer(text="Data: wttr.in")
        await ctx.send(embed=e)

    @commands.command(name="define", aliases=["dictionary"], description="Dictionary definition of an English word.")
    @has_tier(TIER_MEMBER)
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def define(self, ctx: commands.Context, *, word: str) -> None:
        async with ctx.typing():
            try:
                data = await self._get_json(f"https://api.dictionaryapi.dev/api/v2/entries/en/{quote(word.strip())}")
            except Exception:
                data = None
        if not isinstance(data, list) or not data:
            await ctx.send(f"❌ No definition found for **{truncate(word, 60)}**.")
            return
        entry = data[0]
        e = discord.Embed(title=f"📖 {entry.get('word', word)}", colour=discord.Colour(0x9B59B6))
        phon = entry.get("phonetic")
        if phon:
            e.description = phon
        for meaning in (entry.get("meanings") or [])[:3]:
            d = (meaning.get("definitions") or [{}])[0]
            text = d.get("definition") or "—"
            if d.get("example"):
                text += f"\n*“{d['example']}”*"
            e.add_field(name=meaning.get("partOfSpeech", "meaning"), value=truncate(text, 1000), inline=False)
        await ctx.send(embed=e)

    @commands.command(name="wiki", aliases=["wikipedia"], description="Wikipedia summary of a topic.")
    @has_tier(TIER_MEMBER)
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def wiki(self, ctx: commands.Context, *, topic: str) -> None:
        async with ctx.typing():
            data = None
            try:
                found = await self._get_json(
                    f"https://en.wikipedia.org/w/api.php?action=opensearch&limit=1&format=json&search={quote(topic)}"
                )
                title = found[1][0] if found and len(found) > 1 and found[1] else topic
                data = await self._get_json(
                    f"https://en.wikipedia.org/api/rest_v1/page/summary/{quote(title.replace(' ', '_'))}"
                )
            except Exception:
                data = None
        if not data or not data.get("extract"):
            await ctx.send(f"❌ Nothing on Wikipedia for **{truncate(topic, 60)}**.")
            return
        e = discord.Embed(
            title=f"📚 {data.get('title', topic)}",
            url=((data.get("content_urls") or {}).get("desktop") or {}).get("page"),
            description=truncate(data["extract"], 1200),
            colour=discord.Colour(0xECF0F1),
        )
        thumb = (data.get("thumbnail") or {}).get("source")
        if thumb:
            e.set_thumbnail(url=thumb)
        e.set_footer(text="Wikipedia")
        await ctx.send(embed=e)

    @commands.command(name="pokemon", aliases=["pokedex"], description="Pokédex entry for a Pokémon.")
    @has_tier(TIER_MEMBER)
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def pokemon(self, ctx: commands.Context, *, name: str) -> None:
        async with ctx.typing():
            try:
                data = await self._get_json(f"https://pokeapi.co/api/v2/pokemon/{quote(name.strip().lower().replace(' ', '-'))}")
            except Exception:
                data = None
        if not data:
            await ctx.send(f"❌ No Pokémon called **{truncate(name, 40)}**.")
            return
        types = " / ".join(t["type"]["name"].title() for t in data.get("types", []))
        e = discord.Embed(
            title=f"#{data['id']} {data['name'].replace('-', ' ').title()}", description=types, colour=discord.Colour(0xE74C3C)
        )
        art = (((data.get("sprites") or {}).get("other") or {}).get("official-artwork") or {}).get("front_default")
        if art:
            e.set_thumbnail(url=art)
        e.add_field(name="Height", value=f"{data.get('height', 0) / 10:.1f} m")
        e.add_field(name="Weight", value=f"{data.get('weight', 0) / 10:.1f} kg")
        stats = "\n".join(
            f"`{s['stat']['name'].replace('special-', 'sp.')[:10]:<10}` {'█' * (s['base_stat'] // 15)} {s['base_stat']}"
            for s in data.get("stats", [])
        )
        if stats:
            e.add_field(name="Base stats", value=stats, inline=False)
        await ctx.send(embed=e)

    @commands.command(name="qr", description="Turn text or a link into a QR code.")
    @has_tier(TIER_MEMBER)
    async def qr(self, ctx: commands.Context, *, text: str) -> None:
        e = discord.Embed(title="🔳 QR code", description=truncate(text, 200), colour=discord.Colour(0x2D2D2D))
        e.set_image(url=f"https://api.qrserver.com/v1/create-qr-code/?size=400x400&margin=10&data={quote(text[:900])}")
        await ctx.send(embed=e)

    @commands.command(name="upsidedown", aliases=["fliptext"], description="Writes your text upside down.")
    @has_tier(TIER_MEMBER)
    async def upsidedown(self, ctx: commands.Context, *, text: str) -> None:
        await ctx.send(truncate(text.translate(_FLIP)[::-1], 1900), allowed_mentions=discord.AllowedMentions.none())

    @commands.command(name="countdown", description="Live countdown from up to 30 seconds.")
    @has_tier(TIER_MEMBER)
    @commands.cooldown(1, 30, commands.BucketType.channel)
    async def countdown(self, ctx: commands.Context, seconds: int = 10) -> None:
        seconds = max(1, min(seconds, 30))
        msg = await ctx.send(f"⏳ **{seconds}**")
        for left in range(seconds - 1, 0, -1):
            await asyncio.sleep(1)
            try:
                await msg.edit(content=f"⏳ **{left}**")
            except discord.HTTPException:
                return
        await asyncio.sleep(1)
        await msg.edit(content="🚀 **GO!**")

    # ---------------- Arcade ----------------

    @commands.command(name="typerace", aliases=["tr"], description="Typing race: first to type the sentence wins.")
    @has_tier(TIER_MEMBER)
    async def typerace(self, ctx: commands.Context) -> None:
        if not self._claim(ctx.channel.id):
            await ctx.send("A game is already running here.")
            return
        try:
            sentence = random.choice(SENTENCES)
            shown = _ZW.join(sentence)  # anti copy-paste
            await ctx.send(f"⌨️ **Type race!** First to type this exactly wins:\n> {shown}")
            start = time.perf_counter()

            def ok(m: discord.Message) -> bool:
                return (
                    m.channel.id == ctx.channel.id
                    and not m.author.bot
                    and _ZW not in m.content
                    and m.content.strip() == sentence
                )

            try:
                win = await self.bot.wait_for("message", check=ok, timeout=60)
            except asyncio.TimeoutError:
                await ctx.send(f"⏰ Time's up! The sentence was: `{sentence}`")
                return
            secs = time.perf_counter() - start
            wpm = (len(sentence) / 5) / (secs / 60)
            await ctx.send(f"🏆 **{win.author.display_name}** wins in **{secs:.2f}s** — **{wpm:.0f} WPM**!")
        finally:
            self._busy.discard(ctx.channel.id)

    @commands.command(name="scramble", description="Unscramble the word before time runs out.")
    @has_tier(TIER_MEMBER)
    async def scramble(self, ctx: commands.Context) -> None:
        if not self._claim(ctx.channel.id):
            await ctx.send("A game is already running here.")
            return
        try:
            word = random.choice(WORDS)
            letters = list(word)
            while "".join(letters) == word:
                random.shuffle(letters)
            await ctx.send(f"🔀 Unscramble: **`{' '.join(letters).upper()}`** (30s)")
            try:
                win = await self.bot.wait_for(
                    "message",
                    check=lambda m: m.channel.id == ctx.channel.id and not m.author.bot and m.content.strip().lower() == word,
                    timeout=30,
                )
            except asyncio.TimeoutError:
                await ctx.send(f"⏰ Nobody got it — it was **{word}**.")
                return
            await ctx.send(f"✅ **{win.author.display_name}** got it: **{word}**!")
        finally:
            self._busy.discard(ctx.channel.id)

    @commands.command(name="reaction", aliases=["reflex"], description="Reaction test: click the button the moment it appears.")
    @has_tier(TIER_MEMBER)
    async def reaction(self, ctx: commands.Context) -> None:
        if not self._claim(ctx.channel.id):
            await ctx.send("A game is already running here.")
            return
        try:
            msg = await ctx.send("🟥 Get ready… click the button as soon as it appears!")
            await asyncio.sleep(random.uniform(2.0, 6.0))
            view = ReactionView()
            view.started = time.perf_counter()
            await msg.edit(content="🟩 **NOW!**", view=view)
            await view.wait()
            if view.winner is None:
                await msg.edit(content="⏰ Nobody clicked in time.", view=None)
        finally:
            self._busy.discard(ctx.channel.id)

    @commands.command(name="blackjack", aliases=["bj", "21"], description="Play blackjack against the dealer.")
    @has_tier(TIER_MEMBER)
    async def blackjack(self, ctx: commands.Context) -> None:
        view = BlackjackView(ctx.author)
        if _card_value(view.hand) == 21:
            push = _card_value(view.dealer) == 21
            result = "Both have blackjack — push." if push else "Blackjack! You win! 🎉"
            await ctx.send(embed=view.embed(reveal=True, result=result))
            return
        view.message = await ctx.send(embed=view.embed(), view=view)

    @commands.command(name="fight", aliases=["battle"], description="Battle another member (just for fun).")
    @has_tier(TIER_MEMBER)
    @commands.cooldown(1, 15, commands.BucketType.channel)
    async def fight(self, ctx: commands.Context, opponent: FriendlyMember) -> None:
        if opponent.id == ctx.author.id:
            await ctx.send("You can't fight yourself… or can you? 🤔 Pick someone else.")
            return
        a, b = ctx.author, opponent
        hp = {a.id: 100, b.id: 100}
        log: list[str] = []
        msg = await ctx.send(f"⚔️ **{a.display_name}** vs **{b.display_name}**!")
        attacker, defender = (a, b) if random.random() < 0.5 else (b, a)
        for _ in range(12):
            dmg = random.randint(8, 28)
            crit = random.random() < 0.15
            if crit:
                dmg = int(dmg * 1.8)
            hp[defender.id] = max(0, hp[defender.id] - dmg)
            line = random.choice(ATTACKS).format(a=f"**{attacker.display_name}**", b=f"**{defender.display_name}**")
            log.append(f"{line} for **{dmg}**{' 💥 CRIT' if crit else ''}")
            board = f"❤️ {a.display_name}: {hp[a.id]} · {b.display_name}: {hp[b.id]}"
            await asyncio.sleep(1.3)
            try:
                await msg.edit(content=f"⚔️ **{a.display_name}** vs **{b.display_name}**\n" + "\n".join(log[-4:]) + f"\n{board}")
            except discord.HTTPException:
                return
            if hp[defender.id] == 0:
                await ctx.send(f"🏆 **{attacker.display_name}** wins the fight!")
                return
            attacker, defender = defender, attacker
        leader = a if hp[a.id] > hp[b.id] else b
        await ctx.send(f"⏱️ Time! **{leader.display_name}** wins on points." if hp[a.id] != hp[b.id] else "🤝 It's a draw!")

    @commands.command(name="truth", description="A random truth question.")
    @has_tier(TIER_MEMBER)
    async def truth(self, ctx: commands.Context) -> None:
        await ctx.send(f"🫣 **Truth:** {random.choice(TRUTHS)}")

    @commands.command(name="dare", description="A random (safe) dare.")
    @has_tier(TIER_MEMBER)
    async def dare(self, ctx: commands.Context) -> None:
        await ctx.send(f"😈 **Dare:** {random.choice(DARES)}")

    @commands.command(name="nhie", aliases=["neverhaveiever"], description="Never have I ever…")
    @has_tier(TIER_MEMBER)
    async def nhie(self, ctx: commands.Context) -> None:
        msg = await ctx.send(f"🙋 {random.choice(NHIE)}\nReact ✅ if you have, ❌ if you haven't!")
        for em in ("✅", "❌"):
            try:
                await msg.add_reaction(em)
            except discord.HTTPException:
                pass


    # ---------------- Levels (XP from the AI-side leveling system) ----------------

    async def _xp_db(self, guild_id: int):
        ai = self.bot.get_cog("AI")
        if ai is not None:
            ai._ensure_db()
        from zeroai.bot import features
        from zeroai.storage.db import db

        cfg = await db.a_get_json_setting(guild_id, features.LEVELING_KEY, {}) or {}
        return db, bool(cfg.get("enabled"))

    @commands.command(name="level", aliases=["lvl", "xp"], description="Shows your (or someone's) level and XP.")
    @has_tier(TIER_MEMBER)
    async def level(self, ctx: commands.Context, member: FriendlyMember = None) -> None:
        from zeroai.tools.community.leveling import level_from_xp, total_xp_for, xp_for_next

        db, enabled = await self._xp_db(ctx.guild.id)
        if not enabled:
            await ctx.send(f"Levels aren't turned on here yet. An admin can enable them with `{ctx.prefix}ai set up leveling`.")
            return
        target = member or ctx.author
        row = await db.a_get_xp(ctx.guild.id, target.id)
        xp = int(row["xp"]) if row else 0
        lvl = level_from_xp(xp)
        into, need = xp - total_xp_for(lvl), xp_for_next(lvl)
        filled = int(12 * into / need) if need else 12
        e = discord.Embed(title=f"⭐ {target.display_name}", colour=discord.Colour(0xF1C40F))
        e.set_thumbnail(url=target.display_avatar.url)
        e.add_field(name="Level", value=f"**{lvl}**")
        e.add_field(name="XP", value=f"{xp:,}")
        if row and row.get("rank"):
            e.add_field(name="Rank", value=f"#{row['rank']}")
        e.add_field(name=f"Progress to level {lvl + 1}", value=f"`{'█' * filled}{'░' * (12 - filled)}` {into:,}/{need:,}", inline=False)
        await ctx.send(embed=e)

    @commands.command(name="levels", aliases=["xptop", "lb"], description="Top members by level and XP.")
    @has_tier(TIER_MEMBER)
    async def levels(self, ctx: commands.Context) -> None:
        from zeroai.tools.community.leveling import level_from_xp

        db, enabled = await self._xp_db(ctx.guild.id)
        if not enabled:
            await ctx.send(f"Levels aren't turned on here yet. An admin can enable them with `{ctx.prefix}ai set up leveling`.")
            return
        rows = await db.a_xp_leaderboard(ctx.guild.id, limit=10)
        if not rows:
            await ctx.send("Nobody has XP yet — start chatting!")
            return
        medals = {1: "🥇", 2: "🥈", 3: "🥉"}
        lines = []
        for i, r in enumerate(rows, 1):
            m = ctx.guild.get_member(int(r["user_id"]))
            name = m.display_name if m else f"user {r['user_id']}"
            lines.append(f"{medals.get(i, f'**{i}.**')} {truncate(name, 32)} — level {level_from_xp(int(r['xp']))} ({int(r['xp']):,} XP)")
        e = discord.Embed(title=f"🏆 {ctx.guild.name} leaderboard", description="\n".join(lines), colour=discord.Colour(0xF1C40F))
        await ctx.send(embed=e, allowed_mentions=discord.AllowedMentions.none())

    # ---------------- More games & lookups ----------------

    @commands.command(name="wordle", description="Guess the 5-letter word in 6 tries.")
    @has_tier(TIER_MEMBER)
    async def wordle(self, ctx: commands.Context) -> None:
        if not self._claim(ctx.channel.id):
            await ctx.send("A game is already running here.")
            return
        try:
            answer = random.choice(WORDLE_WORDS)
            board: list[str] = []
            await ctx.send(f"🟩 **Wordle!** {ctx.author.mention}, guess the 5-letter word — type your guesses here (6 tries, 5 min).")
            for attempt in range(6):
                try:
                    msg = await self.bot.wait_for(
                        "message",
                        check=lambda m: m.channel.id == ctx.channel.id and m.author.id == ctx.author.id
                        and len(m.content.strip()) == 5 and m.content.strip().isalpha(),
                        timeout=300,
                    )
                except asyncio.TimeoutError:
                    await ctx.send(f"⏰ Out of time! The word was **{answer}**.")
                    return
                guess = msg.content.strip().lower()
                board.append(f"{wordle_score(guess, answer)}  `{guess.upper()}`")
                if guess == answer:
                    await ctx.send("\n".join(board) + f"\n🎉 Got it in **{attempt + 1}/6**!")
                    return
                await ctx.send("\n".join(board) + f"\n{5 - attempt} tries left.")
            await ctx.send(f"💀 Out of tries! The word was **{answer}**.")
        finally:
            self._busy.discard(ctx.channel.id)

    @commands.command(name="higherlower", aliases=["hl"], description="Higher or lower? Build the longest streak.")
    @has_tier(TIER_MEMBER)
    async def higherlower(self, ctx: commands.Context) -> None:
        view = HigherLowerView(ctx.author)
        view.message = await ctx.send(view.text(), view=view)


    @commands.command(name="mathrace", aliases=["mr"], description="Math race: first to solve the sum wins.")
    @has_tier(TIER_MEMBER)
    async def mathrace(self, ctx: commands.Context) -> None:
        if not self._claim(ctx.channel.id):
            await ctx.send("A game is already running here.")
            return
        try:
            op = random.choice(["+", "-", "×"])
            if op == "×":
                a, b = random.randint(3, 15), random.randint(3, 15)
                answer = a * b
            else:
                a, b = random.randint(12, 120), random.randint(5, 99)
                if op == "-" and b > a:
                    a, b = b, a
                answer = a + b if op == "+" else a - b
            await ctx.send(f"🧮 **Math race!** First to answer wins: **{a} {op} {b} = ?** (20s)")
            start = time.perf_counter()
            try:
                win = await self.bot.wait_for(
                    "message",
                    check=lambda m: m.channel.id == ctx.channel.id and not m.author.bot and m.content.strip() == str(answer),
                    timeout=20,
                )
            except asyncio.TimeoutError:
                await ctx.send(f"⏰ Time's up! It was **{answer}**.")
                return
            await ctx.send(f"🏆 **{win.author.display_name}** got it in **{time.perf_counter() - start:.2f}s**: {answer}")
        finally:
            self._busy.discard(ctx.channel.id)

    @commands.command(name="github", aliases=["gh"], description="GitHub profile or repo info: user or user/repo.")
    @has_tier(TIER_MEMBER)
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def github(self, ctx: commands.Context, *, target: str) -> None:
        target = target.strip().strip("/").removeprefix("https://github.com/")
        is_repo = "/" in target
        async with ctx.typing():
            try:
                data = await self._get_json(f"https://api.github.com/{'repos' if is_repo else 'users'}/{quote(target, safe='/')}")
            except Exception:
                data = None
        if not data or data.get("message") == "Not Found":
            await ctx.send(f"❌ Couldn't find **{truncate(target, 60)}** on GitHub.")
            return
        if is_repo:
            e = discord.Embed(title=f"📦 {data['full_name']}", url=data.get("html_url"),
                              description=truncate(data.get("description") or "No description.", 300), colour=discord.Colour(0x24292E))
            e.add_field(name="⭐ Stars", value=f"{data.get('stargazers_count', 0):,}")
            e.add_field(name="🍴 Forks", value=f"{data.get('forks_count', 0):,}")
            e.add_field(name="🐛 Open issues", value=f"{data.get('open_issues_count', 0):,}")
            if data.get("language"):
                e.add_field(name="Language", value=data["language"])
            if (data.get("license") or {}).get("spdx_id"):
                e.add_field(name="License", value=data["license"]["spdx_id"])
            if (data.get("owner") or {}).get("avatar_url"):
                e.set_thumbnail(url=data["owner"]["avatar_url"])
        else:
            e = discord.Embed(title=f"🐙 {data.get('name') or data['login']}", url=data.get("html_url"),
                              description=truncate(data.get("bio") or "", 300) or None, colour=discord.Colour(0x24292E))
            e.add_field(name="Public repos", value=f"{data.get('public_repos', 0):,}")
            e.add_field(name="Followers", value=f"{data.get('followers', 0):,}")
            e.add_field(name="Following", value=f"{data.get('following', 0):,}")
            if data.get("avatar_url"):
                e.set_thumbnail(url=data["avatar_url"])
        await ctx.send(embed=e)


def setup(bot: commands.Bot) -> None:
    bot.add_cog(Arcade(bot))
