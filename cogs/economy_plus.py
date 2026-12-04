"""Economy+: fishing, hunting, crime, group heists, casino games, a daily lottery, daily quests,
usable items, member-to-member trading and pets. Builds on the coins in cogs/economy.py. No AI involved."""

from __future__ import annotations

import asyncio
import json
import random
import time
from collections import Counter

import discord
from discord.ext import commands, tasks

from cogs.economy import fmt, human_time, parse_amount
from utils import economy_db as eco
from utils import feature_db as fdb
from utils.converters import FriendlyMember
from utils.permissions import TIER_ADMIN, TIER_MEMBER, has_tier

MAX_BET = 250_000
TICKET_PRICE, MAX_TICKETS = 100, 100
ITEMS: dict[str, tuple[int, str]] = {
    "fishing rod": (250, "Needed for `fish`. Has a small chance to break."),
    "bow": (350, "Needed for `hunt`. Has a small chance to break."),
    "padlock": (400, "Blocks the next robbery against you (lasts 24h)."),
    "lucky clover": (750, "Better luck on casino games for 1 hour."),
    "energy drink": (300, "Resets your `work` cooldown."),
    "mystery box": (500, "Opens into 50–1,500 coins."),
    "xp potion": (1000, "+500 XP in the level system."),
    "pet food": (60, "Feeds your pet (`pet feed`)."),
}
FISH = [("👢 an old boot", 0, 5, 12), ("🐟 a cod", 30, 70, 30), ("🐠 a tropical fish", 60, 120, 22), ("🐡 a pufferfish", 90, 160, 14),
        ("🦑 a squid", 140, 260, 10), ("🦈 a shark", 300, 600, 5), ("👑 a sunken crown", 800, 1500, 1)]
HUNT = [("🍃 nothing but leaves", 0, 0, 12), ("🐇 a rabbit", 40, 90, 30), ("🦆 a duck", 60, 120, 22), ("🦌 a deer", 120, 240, 16),
        ("🐗 a boar", 180, 320, 12), ("🐻 a bear", 350, 700, 6), ("🐉 a baby dragon", 900, 1800, 1)]
CRIMES = ["hacked a vending machine", "sold fake Nitro codes", "robbed a candy store", "pickpocketed a tourist",
          "ran an illegal lemonade stand", "smuggled cheese across the border", "counterfeited trading cards"]
PETS = {"dog": ("🐶", 1000), "cat": ("🐱", 1000), "fox": ("🦊", 1500), "hamster": ("🐹", 600), "dragon": ("🐉", 5000)}
QUEST_POOL = {
    "work": ("Work {n} times", 2, 4), "fish": ("Go fishing {n} times", 3, 5), "hunt": ("Go hunting {n} times", 3, 5),
    "crime": ("Commit {n} crimes", 1, 2), "casino": ("Play {n} casino games", 3, 5), "messages": ("Send {n} messages", 20, 50),
    "daily": ("Claim your daily", 1, 1), "pay": ("Pay someone coins", 1, 1),
}
QUEST_BONUS = 500
RED = {1, 3, 5, 7, 9, 12, 14, 16, 18, 19, 21, 23, 25, 27, 30, 32, 34, 36}
SLOTS = ["🍒", "🍋", "🍇", "🔔", "⭐", "7️⃣"]


def _run(fn, *a, **k):
    return asyncio.to_thread(fn, *a, **k)


def find_item(name: str) -> str | None:
    n = name.strip().lower()
    if n in ITEMS:
        return n
    hits = [k for k in ITEMS if k.startswith(n) or n in k]
    return hits[0] if len(hits) == 1 else None


def cooldown(guild_id: int, user_id: int, name: str, seconds: float) -> float:
    """Start a cooldown; returns seconds left if it's still running (0 = started now)."""
    now = time.time()
    with fdb.tx() as conn:
        r = conn.execute("SELECT until FROM zx_effects WHERE guild_id = ? AND user_id = ? AND effect = ?", (guild_id, user_id, f"cd:{name}")).fetchone()
        if r and r["until"] > now:
            return r["until"] - now
        conn.execute("INSERT OR REPLACE INTO zx_effects (guild_id, user_id, effect, until) VALUES (?, ?, ?, ?)",
                     (guild_id, user_id, f"cd:{name}", now + seconds))
    return 0.0


def pet_bonus(guild_id: int, user_id: int) -> float:
    pet = fdb.one("SELECT level, fed_at FROM zx_pets WHERE guild_id = ? AND user_id = ?", (guild_id, user_id))
    if not pet or time.time() - pet["fed_at"] > 48 * 3600:
        return 1.0
    return 1.0 + min(0.30, 0.02 * int(pet["level"]))


def _weighted(table):
    return random.choices(table, weights=[t[3] for t in table])[0]


def resolve_casino(game: str, pick: str, roll: random.Random | None = None) -> tuple[float, str]:
    """Returns (payout multiplier incl. stake, result text). 0 = lost the bet."""
    r = roll or random
    if game == "coinflip":
        side = r.choice(["heads", "tails"])
        return (2.0 if pick[:1] == side[:1] else 0.0), f"🪙 It landed on **{side}**."
    if game == "dice":
        face = r.randint(1, 6)
        return (5.0 if pick == str(face) else 0.0), f"🎲 Rolled a **{face}**."
    if game == "roulette":
        n = r.randint(0, 36)
        colour = "green" if n == 0 else "red" if n in RED else "black"
        win = {"red": colour == "red", "black": colour == "black", "green": n == 0,
               "even": n and n % 2 == 0, "odd": n % 2 == 1}.get(pick, pick.isdigit() and int(pick) == n)
        mult = 36.0 if pick.isdigit() else 14.0 if pick == "green" else 2.0
        return (mult if win else 0.0), f"🎡 The ball landed on **{n} {colour}**."
    reels = [r.choice(SLOTS) for _ in range(3)]
    c = Counter(reels).most_common(1)[0][1]
    mult = 10.0 if reels == ["7️⃣"] * 3 else 5.0 if c == 3 else 1.5 if c == 2 else 0.0
    return mult, f"🎰 | {' '.join(reels)} |"


class TradeView(discord.ui.View):
    def __init__(self, cog: "EconomyPlus", seller: discord.Member, buyer: discord.Member, item: str, qty: int, price: int) -> None:
        super().__init__(timeout=120)
        self.cog, self.seller, self.buyer, self.item, self.qty, self.price = cog, seller, buyer, item, qty, price

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.buyer.id:
            await interaction.response.send_message("Only the buyer can answer this trade.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Accept", style=discord.ButtonStyle.success, emoji="🤝")
    async def accept(self, button: discord.ui.Button, interaction: discord.Interaction) -> None:
        g = interaction.guild.id

        def do() -> None:
            with fdb.tx() as conn:
                fdb.give_item(conn, g, self.seller.id, self.item, -self.qty)
                fdb.move(conn, g, self.buyer.id, -self.price)
                fdb.move(conn, g, self.seller.id, self.price)
                fdb.give_item(conn, g, self.buyer.id, self.item, self.qty)

        try:
            await _run(do)
            text = f"🤝 Trade done: {self.buyer.mention} bought **{self.qty}× {self.item}** from {self.seller.mention} for {fmt(self.price)}."
        except eco.EconomyError as e:
            text = f"❌ Trade failed: {e}."
        self.stop()
        await interaction.response.edit_message(content=text, view=None)

    @discord.ui.button(label="Decline", style=discord.ButtonStyle.danger)
    async def decline(self, button: discord.ui.Button, interaction: discord.Interaction) -> None:
        self.stop()
        await interaction.response.edit_message(content="❌ Trade declined.", view=None)


class HeistView(discord.ui.View):
    def __init__(self, leader: discord.Member) -> None:
        super().__init__(timeout=45)
        self.crew: list[discord.Member] = [leader]

    @discord.ui.button(label="Join heist", style=discord.ButtonStyle.danger, emoji="💰")
    async def join(self, button: discord.ui.Button, interaction: discord.Interaction) -> None:
        if any(m.id == interaction.user.id for m in self.crew):
            await interaction.response.send_message("You're already in the crew.", ephemeral=True)
            return
        if len(self.crew) >= 8:
            await interaction.response.send_message("The crew is full (8).", ephemeral=True)
            return
        self.crew.append(interaction.user)
        await interaction.response.send_message(f"🕶️ {interaction.user.mention} joined the heist ({len(self.crew)} in the crew).")


class EconomyPlus(commands.Cog, name="EconomyPlus"):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._msg_buf: Counter = Counter()
        self._msg_channel: dict[tuple[int, int], int] = {}
        self.ticker.start()

    def cog_unload(self) -> None:
        self.ticker.cancel()

    async def _wait(self, ctx: commands.Context, name: str, seconds: float, verb: str) -> bool:
        left = await _run(cooldown, ctx.guild.id, ctx.author.id, name, seconds)
        if left:
            await ctx.send(f"⏳ You can {verb} again in **{human_time(left)}**.")
            return False
        return True

    # ---------- earning ----------

    async def _gather(self, ctx: commands.Context, kind: str, tool: str, table, verb: str, emoji: str) -> None:
        g, u = ctx.guild.id, ctx.author.id
        have = await _run(lambda: fdb.items(g, u).get(tool, 0))
        if not have:
            await ctx.send(f"{emoji} You need a **{tool}** first: `{ctx.clean_prefix}buyitem {tool}` ({fmt(ITEMS[tool][0])}).")
            return
        if not await self._wait(ctx, kind, 180, verb):
            return
        label, lo, hi, _ = _weighted(table)
        gain = int(random.randint(lo, hi) * await _run(pet_bonus, g, u))
        broke = random.random() < 0.04

        def do() -> int:
            with fdb.tx() as conn:
                if broke:
                    fdb.give_item(conn, g, u, tool, -1)
                return fdb.move(conn, g, u, gain)

        wallet = await _run(do)
        extra = f"\n💥 Your **{tool}** broke!" if broke else ""
        await ctx.send(f"{emoji} You {verb} and got {label} worth {fmt(gain)}. Wallet: {fmt(wallet)}{extra}")
        self.bot.dispatch("zx_progress", ctx, kind)

    @commands.command(name="fish", description="Go fishing for coins (needs a fishing rod).")
    @has_tier(TIER_MEMBER)
    async def fish(self, ctx: commands.Context) -> None:
        await self._gather(ctx, "fish", "fishing rod", FISH, "went fishing", "🎣")

    @commands.command(name="hunt", description="Go hunting for coins (needs a bow).")
    @has_tier(TIER_MEMBER)
    async def hunt(self, ctx: commands.Context) -> None:
        await self._gather(ctx, "hunt", "bow", HUNT, "went hunting", "🏹")

    @commands.command(name="crime", description="Commit a crime: big payout or a fine (every 30 min).")
    @has_tier(TIER_MEMBER)
    async def crime(self, ctx: commands.Context) -> None:
        g, u = ctx.guild.id, ctx.author.id
        if not await self._wait(ctx, "crime", 1800, "commit a crime"):
            return
        if random.random() < 0.55:
            gain = int(random.randint(150, 600) * await _run(pet_bonus, g, u))
            wallet = await _run(fdb.pay, g, u, gain)
            await ctx.send(f"🦹 You {random.choice(CRIMES)} and made {fmt(gain)}. Wallet: {fmt(wallet)}")
        else:
            def fine() -> tuple[int, int]:
                with fdb.tx() as conn:
                    f = min(random.randint(100, 400), fdb.wallet(conn, g, u))
                    return f, fdb.move(conn, g, u, -f)

            f, wallet = await _run(fine)
            await ctx.send(f"🚔 You tried to {random.choice(CRIMES).split(' ', 1)[1]} but got caught. Fine: {fmt(f)}. Wallet: {fmt(wallet)}")
        self.bot.dispatch("zx_progress", ctx, "crime")

    @commands.command(name="heist", description="Rob someone's wallet with a crew (45 s to join).",
                      extras={"usage": "heist @user", "example": "heist alex"})
    @has_tier(TIER_MEMBER)
    async def heist(self, ctx: commands.Context, target: FriendlyMember) -> None:
        g = ctx.guild.id
        if target.bot or target.id == ctx.author.id:
            await ctx.send("❌ Pick another member to rob.")
            return
        acc = await _run(eco.account, g, target.id)
        if acc["wallet"] < 1000:
            await ctx.send("❌ They need at least 1,000 coins in their wallet to be worth a heist.")
            return
        if not await self._wait(ctx, "heist", 7200, "plan a heist"):
            return
        view = HeistView(ctx.author)
        await ctx.send(f"💰 {ctx.author.mention} is planning a heist on **{target.display_name}**! Press **Join heist** in the next 45 s. "
                       "Each member needs 200 coins; more crew = better odds.", view=view)
        await view.wait()
        crew = []
        for m in view.crew:
            if (await _run(eco.account, g, m.id))["wallet"] >= 200:
                crew.append(m)
        if len(crew) < 2:
            await ctx.send("😶 Not enough crew with 200+ coins showed up. The heist is off.")
            return
        chance = min(0.75, 0.30 + 0.08 * len(crew))
        locked = await _run(fdb.consume_effect, g, target.id, "padlock")
        if random.random() < chance:
            def steal() -> int:
                with fdb.tx() as conn:
                    loot = int(fdb.wallet(conn, g, target.id) * random.uniform(0.20, 0.35) * (0.5 if locked else 1))
                    share = loot // len(crew)
                    fdb.move(conn, g, target.id, -share * len(crew))
                    for m in crew:
                        fdb.move(conn, g, m.id, share)
                    return share

            share = await _run(steal)
            lock = " Their padlock cut the loot in half." if locked else ""
            await ctx.send(f"🏦 The heist worked! Each of the {len(crew)} crew members got {fmt(share)}.{lock}")
        else:
            def fines() -> int:
                with fdb.tx() as conn:
                    total = 0
                    for m in crew:
                        f = min(200, fdb.wallet(conn, g, m.id))
                        fdb.move(conn, g, m.id, -f)
                        total += f
                    fdb.move(conn, g, target.id, total)
                    return total

            total = await _run(fines)
            await ctx.send(f"🚨 The heist failed! The crew paid {fmt(total)} in fines to {target.mention}.",
                           allowed_mentions=discord.AllowedMentions(users=[target]))

    # ---------- casino ----------

    @commands.group(name="casino", invoke_without_command=True, description="Casino games with bets.",
                    extras={"usage": "casino coinflip|dice|roulette|slots ...", "example": "casino roulette red 500"})
    @has_tier(TIER_MEMBER)
    async def casino(self, ctx: commands.Context) -> None:
        p = ctx.clean_prefix
        await ctx.send(f"🎰 **Casino** (max bet {MAX_BET:,})\n`{p}casino coinflip heads 100` – ×2\n`{p}casino dice 4 100` – guess the die, ×5\n"
                       f"`{p}casino roulette red|black|odd|even 100` – ×2 · `green` ×14 · a number 0-36 ×36\n"
                       f"`{p}casino slots 100` – pair ×1.5, three of a kind ×5, 7️⃣7️⃣7️⃣ ×10")

    async def _play(self, ctx: commands.Context, game: str, pick: str, amount: str) -> None:
        g, u = ctx.guild.id, ctx.author.id
        try:
            bet = parse_amount(amount)
            if bet is None:
                bet = min(MAX_BET, (await _run(eco.account, g, u))["wallet"])
        except ValueError:
            await ctx.send("❌ Bet a number, like `100`, `2.5k` or `all`.")
            return
        if not 1 <= bet <= MAX_BET:
            await ctx.send(f"❌ Bets go from 1 to {MAX_BET:,}.")
            return
        lucky = await _run(fdb.has_effect, g, u, "lucky clover")
        mult, text = resolve_casino(game, pick)
        if mult == 0 and lucky and random.random() < 0.12:
            mult, text = resolve_casino(game, pick)  # the clover gives one secret re-roll
        try:
            def settle() -> int:
                with fdb.tx() as conn:
                    fdb.move(conn, g, u, -bet)
                    return fdb.move(conn, g, u, int(bet * mult))

            wallet = await _run(settle)
        except eco.EconomyError:
            await ctx.send("❌ You don't have that many coins in your wallet.")
            return
        res = f"🎉 You won {fmt(int(bet * mult) - bet)}!" if mult > 1 else "😐 You got your bet back." if mult == 1 else f"💸 You lost {fmt(bet)}."
        await ctx.send(f"{text}\n{res} Wallet: {fmt(wallet)}")
        self.bot.dispatch("zx_progress", ctx, "casino")

    @casino.command(name="coinflip", aliases=["cf", "flip"])
    async def c_coinflip(self, ctx: commands.Context, side: str, amount: str) -> None:
        side = side.lower()
        if side not in {"heads", "tails", "h", "t"}:
            await ctx.send("❌ Pick `heads` or `tails`.")
            return
        await self._play(ctx, "coinflip", side, amount)

    @casino.command(name="dice")
    async def c_dice(self, ctx: commands.Context, face: str, amount: str) -> None:
        if face not in {"1", "2", "3", "4", "5", "6"}:
            await ctx.send("❌ Guess a face from 1 to 6.")
            return
        await self._play(ctx, "dice", face, amount)

    @casino.command(name="roulette")
    async def c_roulette(self, ctx: commands.Context, pick: str, amount: str) -> None:
        pick = pick.lower()
        if pick not in {"red", "black", "green", "even", "odd"} and not (pick.isdigit() and 0 <= int(pick) <= 36):
            await ctx.send("❌ Bet on red, black, green, odd, even or a number 0-36.")
            return
        await self._play(ctx, "roulette", pick, amount)

    @casino.command(name="slots")
    async def c_slots(self, ctx: commands.Context, amount: str) -> None:
        await self._play(ctx, "slots", "", amount)

    # ---------- lottery ----------

    @commands.group(name="lottery", aliases=["lotto"], invoke_without_command=True, description="Daily lottery: buy tickets, one winner takes the pot.",
                    extras={"usage": "lottery · lottery buy [n]", "example": "lottery buy 5"})
    @has_tier(TIER_MEMBER)
    async def lottery(self, ctx: commands.Context) -> None:
        g = ctx.guild.id
        rows = await _run(fdb.q, "SELECT user_id, tickets FROM zx_lottery WHERE guild_id = ?", (g,))
        cfg = await _run(fdb.kv_get, g, "lottery", {}) or {}
        total = sum(r["tickets"] for r in rows)
        mine = next((r["tickets"] for r in rows if r["user_id"] == ctx.author.id), 0)
        nxt = f"<t:{int(cfg['next'])}:R>" if cfg.get("next") else "24h after the first ticket"
        await ctx.send(f"🎟️ **Lottery** — pot {fmt(total * TICKET_PRICE)} · {total} tickets from {len(rows)} players · draw {nxt}\n"
                       f"You have **{mine}** tickets. Buy: `{ctx.clean_prefix}lottery buy 5` ({TICKET_PRICE} coins each, max {MAX_TICKETS}).")

    @lottery.command(name="buy")
    async def lottery_buy(self, ctx: commands.Context, count: int = 1) -> None:
        g, u = ctx.guild.id, ctx.author.id
        if not 1 <= count <= MAX_TICKETS:
            await ctx.send(f"❌ Buy 1 to {MAX_TICKETS} tickets.")
            return

        def buy() -> int:
            with fdb.tx() as conn:
                r = conn.execute("SELECT tickets FROM zx_lottery WHERE guild_id = ? AND user_id = ?", (g, u)).fetchone()
                have = r["tickets"] if r else 0
                if have + count > MAX_TICKETS:
                    raise eco.EconomyError(f"you can hold at most {MAX_TICKETS} tickets per draw (you have {have})")
                fdb.move(conn, g, u, -count * TICKET_PRICE)
                conn.execute("INSERT INTO zx_lottery (guild_id, user_id, tickets) VALUES (?, ?, ?) ON CONFLICT(guild_id, user_id) "
                             "DO UPDATE SET tickets = tickets + excluded.tickets", (g, u, count))
                return have + count

        try:
            have = await _run(buy)
        except eco.EconomyError as e:
            await ctx.send(f"❌ {str(e).capitalize()}.")
            return
        cfg = await _run(fdb.kv_get, g, "lottery", {}) or {}
        cfg.setdefault("next", time.time() + 86400)
        cfg["channel"] = ctx.channel.id
        await _run(fdb.kv_set, g, "lottery", cfg)
        await ctx.send(f"🎟️ Bought {count} ticket(s). You now have **{have}**. Draw <t:{int(cfg['next'])}:R>.")

    @lottery.command(name="draw")
    @has_tier(TIER_ADMIN)
    async def lottery_draw(self, ctx: commands.Context) -> None:
        if not await self._draw(ctx.guild.id, ctx.channel):
            await ctx.send("Nobody has bought tickets yet.")

    async def _draw(self, guild_id: int, channel: discord.abc.Messageable | None) -> bool:
        def draw() -> tuple[int, int] | None:
            with fdb.tx() as conn:
                rows = conn.execute("SELECT user_id, tickets FROM zx_lottery WHERE guild_id = ? AND tickets > 0", (guild_id,)).fetchall()
                if not rows:
                    return None
                winner = random.choices([r["user_id"] for r in rows], weights=[r["tickets"] for r in rows])[0]
                pot = sum(r["tickets"] for r in rows) * TICKET_PRICE
                fdb.move(conn, guild_id, winner, pot)
                conn.execute("DELETE FROM zx_lottery WHERE guild_id = ?", (guild_id,))
                return winner, pot

        res = await _run(draw)
        cfg = await _run(fdb.kv_get, guild_id, "lottery", {}) or {}
        cfg.pop("next", None)
        await _run(fdb.kv_set, guild_id, "lottery", cfg)
        if res and channel is not None:
            try:
                await channel.send(f"🎉 <@{res[0]}> won the lottery pot of {fmt(res[1])}!")
            except discord.HTTPException:
                pass
        return res is not None

    # ---------- quests ----------

    def _quests_today(self, g: int, u: int) -> dict:
        row = fdb.one("SELECT day, data FROM zx_quests WHERE guild_id = ? AND user_id = ?", (g, u))
        if row and row["day"] == fdb.today():
            return json.loads(row["data"])
        picks = random.sample(sorted(QUEST_POOL), 3)
        data = {"list": [{"k": k, "n": random.randint(QUEST_POOL[k][1], QUEST_POOL[k][2]), "p": 0, "r": random.randint(150, 400)}
                         for k in picks], "bonus": False}
        fdb.x("INSERT OR REPLACE INTO zx_quests (guild_id, user_id, day, data) VALUES (?, ?, ?, ?)", (g, u, fdb.today(), json.dumps(data)))
        return data

    def _progress(self, g: int, u: int, kind: str, amount: int = 1) -> list[str]:
        """Advance today's quests; pays rewards and returns the completion lines."""
        with fdb.tx() as conn:
            row = conn.execute("SELECT day, data FROM zx_quests WHERE guild_id = ? AND user_id = ?", (g, u)).fetchone()
            if not row or row["day"] != fdb.today():
                return []
            data, done = json.loads(row["data"]), []
            for qd in data["list"]:
                if qd["k"] == kind and qd["p"] < qd["n"]:
                    qd["p"] = min(qd["n"], qd["p"] + amount)
                    if qd["p"] >= qd["n"]:
                        fdb.move(conn, g, u, qd["r"])
                        done.append(f"✅ Quest done: **{QUEST_POOL[kind][0].format(n=qd['n'])}** → {fmt(qd['r'])}")
            if done and not data["bonus"] and all(qd["p"] >= qd["n"] for qd in data["list"]):
                data["bonus"] = True
                fdb.move(conn, g, u, QUEST_BONUS)
                done.append(f"🏆 All quests done! Bonus {fmt(QUEST_BONUS)}")
            conn.execute("UPDATE zx_quests SET data = ? WHERE guild_id = ? AND user_id = ?", (json.dumps(data), g, u))
            return done

    @commands.command(name="quests", aliases=["quest", "missions"], description="Today's 3 quests and their rewards.")
    @has_tier(TIER_MEMBER)
    async def quests(self, ctx: commands.Context) -> None:
        data = await _run(self._quests_today, ctx.guild.id, ctx.author.id)
        lines = [f"{'✅' if qd['p'] >= qd['n'] else '▫️'} {QUEST_POOL[qd['k']][0].format(n=qd['n'])} — **{qd['p']}/{qd['n']}** · {fmt(qd['r'])}"
                 for qd in data["list"]]
        lines.append(f"\n🏆 Finish all 3 for a {fmt(QUEST_BONUS)} bonus" + (" (claimed)" if data["bonus"] else "") + ". New quests every day (UTC).")
        await ctx.send(embed=discord.Embed(title=f"📜 {ctx.author.display_name}'s quests", description="\n".join(lines), colour=discord.Colour.gold()))

    @commands.Cog.listener()
    async def on_zx_progress(self, ctx: commands.Context, kind: str) -> None:
        if ctx.guild is None:
            return
        done = await _run(self._progress, ctx.guild.id, ctx.author.id, kind)
        if done:
            try:
                await ctx.send(f"{ctx.author.mention}\n" + "\n".join(done), allowed_mentions=discord.AllowedMentions(users=[ctx.author]))
            except discord.HTTPException:
                pass

    @commands.Cog.listener("on_message")
    async def _count_messages(self, message: discord.Message) -> None:
        if message.guild and not message.author.bot:
            key = (message.guild.id, message.author.id)
            self._msg_buf[key] += 1
            self._msg_channel[key] = message.channel.id

    @tasks.loop(seconds=60)
    async def ticker(self) -> None:
        buf, chans = self._msg_buf, self._msg_channel
        self._msg_buf, self._msg_channel = Counter(), {}
        for (g, u), n in buf.items():
            done = await _run(self._progress, g, u, "messages", n)
            ch = self.bot.get_channel(chans.get((g, u), 0))
            if done and ch:
                try:
                    await ch.send(f"<@{u}>\n" + "\n".join(done))
                except discord.HTTPException:
                    pass
        now = time.time()
        for g, cfg in await _run(fdb.kv_guilds, "lottery"):
            if cfg and cfg.get("next") and cfg["next"] <= now:
                await self._draw(g, self.bot.get_channel(int(cfg.get("channel") or 0)))

    @ticker.before_loop
    async def _before_ticker(self) -> None:
        await self.bot.wait_until_ready()

    # ---------- items ----------

    @commands.command(name="itemshop", aliases=["market"], description="Built-in usable items you can buy.")
    @has_tier(TIER_MEMBER)
    async def items_cmd(self, ctx: commands.Context) -> None:
        lines = [f"**{name.title()}** — {fmt(price)}\n└ {desc}" for name, (price, desc) in ITEMS.items()]
        e = discord.Embed(title="🧰 Item shop", description="\n".join(lines), colour=discord.Colour.teal())
        e.set_footer(text=f"{ctx.clean_prefix}buyitem name [qty] · {ctx.clean_prefix}use name · {ctx.clean_prefix}bag")
        await ctx.send(embed=e)

    @commands.command(name="buyitem", description="Buy a built-in item.", extras={"usage": "buyitem name [qty]", "example": "buyitem fishing rod"})
    @has_tier(TIER_MEMBER)
    async def buyitem(self, ctx: commands.Context, *, spec: str) -> None:
        parts = spec.rsplit(" ", 1)
        qty = int(parts[1]) if len(parts) == 2 and parts[1].isdigit() else 1
        name = find_item(parts[0] if len(parts) == 2 and parts[1].isdigit() else spec)
        if name is None or not 1 <= qty <= 100:
            await ctx.send(f"❌ Unknown item (or bad amount). See `{ctx.clean_prefix}itemshop`.")
            return
        g, u = ctx.guild.id, ctx.author.id

        def buy() -> int:
            with fdb.tx() as conn:
                fdb.move(conn, g, u, -ITEMS[name][0] * qty)
                return fdb.give_item(conn, g, u, name, qty)

        try:
            have = await _run(buy)
        except eco.EconomyError as e:
            await ctx.send(f"❌ {str(e).capitalize()}.")
            return
        await ctx.send(f"🛍️ Bought **{qty}× {name}** for {fmt(ITEMS[name][0] * qty)}. You have {have}.")

    @commands.command(name="use", description="Use an item from your bag.", extras={"usage": "use name", "example": "use mystery box"})
    @has_tier(TIER_MEMBER)
    async def use(self, ctx: commands.Context, *, name: str) -> None:
        item = find_item(name)
        g, u = ctx.guild.id, ctx.author.id
        if item in {"fishing rod", "bow", "pet food"}:
            await ctx.send("That one is used automatically (`fish`, `hunt`, `pet feed`).")
            return
        if item is None:
            await ctx.send(f"❌ Unknown item. See `{ctx.clean_prefix}bag`.")
            return
        coins = random.randint(50, 1500) if item == "mystery box" else 0

        def take() -> None:
            with fdb.tx() as conn:
                fdb.give_item(conn, g, u, item, -1)
                if coins:
                    fdb.move(conn, g, u, coins)
                if item == "energy drink":
                    conn.execute("UPDATE eco_accounts SET last_work = 0 WHERE guild_id = ? AND user_id = ?", (g, u))

        try:
            await _run(take)
        except eco.EconomyError as e:
            await ctx.send(f"❌ {str(e).capitalize()}.")
            return
        if item == "padlock":
            await _run(fdb.set_effect, g, u, "padlock", 86400)
            msg = "🔒 Padlock on: the next robbery against you in 24h fails."
        elif item == "lucky clover":
            await _run(fdb.set_effect, g, u, "lucky clover", 3600)
            msg = "🍀 You feel lucky for the next hour."
        elif item == "energy drink":
            msg = "⚡ Your work cooldown is reset."
        elif item == "mystery box":
            msg = f"🎁 The box had {fmt(coins)} inside!"
        else:  # xp potion
            from zeroai.storage.db import db as aidb
            from zeroai.tools.community.leveling import apply_level_up, _config

            ai = self.bot.get_cog("AI")
            if ai is not None:
                ai._ensure_db()
            row = await aidb.a_get_xp(g, u)
            xp = int(row["xp"]) + 500 if row else 500
            await aidb.a_set_xp(g, u, xp, int(row["level"]) if row else 0)
            lvl_cfg = await _config(g)
            if lvl_cfg.get("enabled"):  # no level-up messages or role rewards while the level system is off
                await apply_level_up(ctx.guild, ctx.author, {"xp": xp, "level": int(row["level"]) if row else 0}, lvl_cfg, ctx.channel)
            msg = "🧪 +500 XP!"
        await ctx.send(msg)

    @commands.command(name="bag", aliases=["backpack", "myitems"], description="Your built-in items.")
    @has_tier(TIER_MEMBER)
    async def bag(self, ctx: commands.Context, member: FriendlyMember = None) -> None:
        target = member or ctx.author
        have = await _run(fdb.items, ctx.guild.id, target.id)
        fx = [n for n in ("padlock", "lucky clover") if await _run(fdb.has_effect, ctx.guild.id, target.id, n)]
        text = "\n".join(f"• **{k}** × {v}" for k, v in have.items()) or "Empty."
        if fx:
            text += "\n\nActive: " + ", ".join(fx)
        await ctx.send(embed=discord.Embed(title=f"🎒 {target.display_name}'s bag", description=text, colour=discord.Colour.teal()))

    @commands.command(name="giveitem", description="Give items to a member.", extras={"usage": "giveitem @user item [qty]", "example": "giveitem alex padlock 2"})
    @has_tier(TIER_MEMBER)
    async def giveitem(self, ctx: commands.Context, member: FriendlyMember, *, spec: str) -> None:
        parts = spec.rsplit(" ", 1)
        qty = int(parts[1]) if len(parts) == 2 and parts[1].isdigit() else 1
        item = find_item(parts[0] if len(parts) == 2 and parts[1].isdigit() else spec)
        if item is None or member.bot or member.id == ctx.author.id or qty < 1:
            await ctx.send("❌ Pick another member, a real item and an amount.")
            return

        def do() -> None:
            with fdb.tx() as conn:
                fdb.give_item(conn, ctx.guild.id, ctx.author.id, item, -qty)
                fdb.give_item(conn, ctx.guild.id, member.id, item, qty)

        try:
            await _run(do)
        except eco.EconomyError as e:
            await ctx.send(f"❌ {str(e).capitalize()}.")
            return
        await ctx.send(f"🎁 Gave **{qty}× {item}** to {member.mention}.", allowed_mentions=discord.AllowedMentions(users=[member]))

    @commands.command(name="trade", description="Sell items to a member for coins (they confirm).",
                      extras={"usage": "trade @user qty item for price", "example": "trade alex 2 padlock for 700"})
    @has_tier(TIER_MEMBER)
    async def trade(self, ctx: commands.Context, member: FriendlyMember, *, spec: str) -> None:
        try:
            left, price_s = spec.rsplit(" for ", 1)
            qty_s, name = left.split(" ", 1)
            qty, price, item = int(qty_s), parse_amount(price_s) or 0, find_item(name)
        except ValueError:
            item = None
        if item is None or member.bot or member.id == ctx.author.id or not 1 <= qty <= 1000 or price <= 0:
            await ctx.send(f"❌ Use `{ctx.clean_prefix}trade @user 2 padlock for 700`.")
            return
        have = await _run(lambda: fdb.items(ctx.guild.id, ctx.author.id).get(item, 0))
        if have < qty:
            await ctx.send(f"❌ You only have {have}× {item}.")
            return
        await ctx.send(f"🤝 {member.mention}, {ctx.author.mention} offers **{qty}× {item}** for {fmt(price)}. Accept within 2 minutes?",
                       view=TradeView(self, ctx.author, member, item, qty, price), allowed_mentions=discord.AllowedMentions(users=[member]))

    # ---------- pets ----------

    @commands.group(name="pet", aliases=["pets"], invoke_without_command=True, description="Adopt and care for a pet; fed pets boost your earnings.",
                    extras={"usage": "pet · pet adopt type name · pet feed · pet play · pet rename name · pet release", "example": "pet adopt dog Rex"})
    @has_tier(TIER_MEMBER)
    async def pet(self, ctx: commands.Context, member: FriendlyMember = None) -> None:
        target = member or ctx.author
        p = await _run(fdb.one, "SELECT * FROM zx_pets WHERE guild_id = ? AND user_id = ?", (ctx.guild.id, target.id))
        if not p:
            kinds = " · ".join(f"{e} {k} ({fmt(c)})" for k, (e, c) in PETS.items())
            await ctx.send(f"{target.display_name} has no pet. Adopt one: `{ctx.clean_prefix}pet adopt dog Rex`\n{kinds}")
            return
        hours = (time.time() - p["fed_at"]) / 3600
        mood = "😋 well fed" if hours < 12 else "🙂 fine" if hours < 24 else "😟 hungry" if hours < 48 else "😭 starving (no bonus)"
        bonus = round((min(0.30, 0.02 * p["level"]) if hours <= 48 else 0) * 100)
        e = discord.Embed(title=f"{PETS[p['kind']][0]} {p['name']}", colour=discord.Colour.orange(),
                          description=f"Level **{p['level']}** · {p['xp']}/{p['level'] * 100} XP\nMood: {mood}\nEarnings bonus: **+{bonus}%**")
        e.set_footer(text=f"{target.display_name}'s {p['kind']}")
        await ctx.send(embed=e)

    @pet.command(name="adopt")
    async def pet_adopt(self, ctx: commands.Context, kind: str, *, name: str = "") -> None:
        kind = kind.lower()
        if kind not in PETS:
            await ctx.send(f"❌ Pets: {', '.join(PETS)}.")
            return
        name = (name or kind.title())[:24]
        g, u = ctx.guild.id, ctx.author.id

        def adopt() -> None:
            with fdb.tx() as conn:
                if conn.execute("SELECT 1 FROM zx_pets WHERE guild_id = ? AND user_id = ?", (g, u)).fetchone():
                    raise eco.EconomyError("you already have a pet")
                fdb.move(conn, g, u, -PETS[kind][1])
                conn.execute("INSERT INTO zx_pets (guild_id, user_id, kind, name, fed_at) VALUES (?, ?, ?, ?, ?)", (g, u, kind, name, time.time()))

        try:
            await _run(adopt)
        except eco.EconomyError as e:
            await ctx.send(f"❌ {str(e).capitalize()}.")
            return
        await ctx.send(f"{PETS[kind][0]} Say hi to **{name}**! Feed it with `{ctx.clean_prefix}pet feed` (needs pet food) and play with it to level it up.")

    @pet.command(name="feed")
    async def pet_feed(self, ctx: commands.Context) -> None:
        g, u = ctx.guild.id, ctx.author.id

        def feed() -> str:
            with fdb.tx() as conn:
                p = conn.execute("SELECT name FROM zx_pets WHERE guild_id = ? AND user_id = ?", (g, u)).fetchone()
                if not p:
                    raise eco.EconomyError("you don't have a pet")
                fdb.give_item(conn, g, u, "pet food", -1)
                conn.execute("UPDATE zx_pets SET fed_at = ? WHERE guild_id = ? AND user_id = ?", (time.time(), g, u))
                return p["name"]

        try:
            name = await _run(feed)
        except eco.EconomyError as e:
            await ctx.send(f"❌ {str(e).capitalize()}. Pet food: `{ctx.clean_prefix}buyitem pet food`.")
            return
        await ctx.send(f"🍖 **{name}** munches happily.")

    @pet.command(name="play")
    async def pet_play(self, ctx: commands.Context) -> None:
        g, u = ctx.guild.id, ctx.author.id
        if not await _run(fdb.one, "SELECT 1 AS x FROM zx_pets WHERE guild_id = ? AND user_id = ?", (g, u)):
            await ctx.send("❌ You don't have a pet.")
            return
        if not await self._wait(ctx, "petplay", 3600, "play with your pet"):
            return
        gain = random.randint(10, 25)

        def play() -> tuple[str, int, bool]:
            with fdb.tx() as conn:
                p = conn.execute("SELECT name, level, xp FROM zx_pets WHERE guild_id = ? AND user_id = ?", (g, u)).fetchone()
                xp, lvl, up = p["xp"] + gain, p["level"], False
                if xp >= lvl * 100:
                    xp, lvl, up = xp - lvl * 100, lvl + 1, True
                conn.execute("UPDATE zx_pets SET xp = ?, level = ?, played_at = ? WHERE guild_id = ? AND user_id = ?", (xp, lvl, time.time(), g, u))
                return p["name"], lvl, up

        name, lvl, up = await _run(play)
        await ctx.send(f"🎾 You played with **{name}** (+{gain} XP)." + (f" 🎉 {name} reached **level {lvl}**!" if up else ""))

    @pet.command(name="rename")
    async def pet_rename(self, ctx: commands.Context, *, name: str) -> None:
        await _run(fdb.x, "UPDATE zx_pets SET name = ? WHERE guild_id = ? AND user_id = ?", (name[:24], ctx.guild.id, ctx.author.id))
        await ctx.send(f"✅ Your pet is now called **{name[:24]}** (if you have one).")

    @pet.command(name="release")
    async def pet_release(self, ctx: commands.Context, confirm: str = "") -> None:
        if confirm.lower() != "confirm":
            await ctx.send(f"Are you sure? This can't be undone: `{ctx.clean_prefix}pet release confirm`")
            return
        await _run(fdb.x, "DELETE FROM zx_pets WHERE guild_id = ? AND user_id = ?", (ctx.guild.id, ctx.author.id))
        await ctx.send("👋 Your pet went to live on a big farm.")


def setup(bot: commands.Bot) -> None:
    bot.add_cog(EconomyPlus(bot))
