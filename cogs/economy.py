"""Economy: coins, daily/weekly/work rewards, bank, payments, robbing, a coin-flip gamble,
a leaderboard, and a server shop where admins can sell roles. No AI involved."""

from __future__ import annotations

import asyncio
import random

import discord
from discord.ext import commands

from utils import economy_db as eco
from utils import feature_db as fdb
from utils.converters import FriendlyMember, FriendlyRole
from utils.helpers import truncate
from utils.permissions import TIER_ADMIN, TIER_MEMBER, has_tier

COIN = "🪙"
DAILY, WEEKLY = 250, 1500
WORK_MIN, WORK_MAX, WORK_COOLDOWN = 60, 220, 3600
ROB_COOLDOWN = 1800
JOBS = [
    "fixed the server's broken bots", "moderated a spicy debate", "streamed for 3 hours", "drew emotes for the server",
    "delivered pizza across town", "debugged a cursed Python script", "walked 12 dogs", "won a local chess tournament",
    "edited a viral video", "farmed potatoes in Minecraft", "tutored someone in math", "repaired a gaming PC",
]


def fmt(n: int) -> str:
    return f"{COIN} **{n:,}**"


def human_time(seconds: float) -> str:
    s = int(seconds) + 1
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    if h >= 24:
        return f"{h // 24}d {h % 24}h"
    if h:
        return f"{h}h {m}m"
    return f"{m}m {sec}s" if m else f"{sec}s"


def parse_amount(raw: str) -> int | None:
    """'all' → None, '1.5k' → 1500, '2m' → 2000000; raises ValueError on junk."""
    t = (raw or "").strip().lower().replace(",", "")
    if t in {"all", "max", "everything"}:
        return None
    mult = 1
    if t.endswith("k"):
        mult, t = 1_000, t[:-1]
    elif t.endswith("m"):
        mult, t = 1_000_000, t[:-1]
    value = int(float(t) * mult)
    if value <= 0:
        raise ValueError
    return value


class Economy(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    async def _run(self, fn, *args, **kwargs):
        # SQLite calls are quick but blocking — keep them off the event loop
        return await asyncio.to_thread(fn, *args, **kwargs)

    # ---------- balance & rewards ----------

    @commands.command(name="balance", aliases=["bal", "coins", "wallet"], description="Shows your (or someone's) coins.")
    @has_tier(TIER_MEMBER)
    async def balance(self, ctx: commands.Context, member: FriendlyMember = None) -> None:
        target = member or ctx.author
        acc = await self._run(eco.account, ctx.guild.id, target.id)
        e = discord.Embed(title=f"{COIN} {target.display_name}'s balance", colour=discord.Colour(0xF1C40F))
        e.add_field(name="Wallet", value=f"{acc['wallet']:,}")
        e.add_field(name="Bank", value=f"{acc['bank']:,}")
        e.add_field(name="Total", value=f"{acc['wallet'] + acc['bank']:,}")
        if acc["streak"] > 1:
            e.set_footer(text=f"🔥 {acc['streak']}-day daily streak")
        await ctx.send(embed=e)

    async def _claim(self, ctx: commands.Context, kind: str, cooldown: float, amount: int, verb: str) -> None:
        try:
            wallet, streak = await self._run(eco.claim, ctx.guild.id, ctx.author.id, kind, cooldown, amount)
        except eco.CooldownError as cd:
            await ctx.send(f"⏳ You already {verb}. Come back in **{human_time(cd.seconds_left)}**.")
            return
        bonus = min(streak - 1, 7) * 25 if kind == "daily" else 0
        note = f" (incl. +{bonus} streak bonus, 🔥 {streak} days)" if bonus else ""
        await ctx.send(f"✅ You got {fmt(amount + bonus)}{note}. Wallet: {fmt(wallet)}")
        self.bot.dispatch("zx_progress", ctx, kind)

    @commands.command(name="daily", description="Claim your daily coins (streaks give a bonus).")
    @has_tier(TIER_MEMBER)
    async def daily(self, ctx: commands.Context) -> None:
        await self._claim(ctx, "daily", 86400, DAILY, "claimed your daily")

    @commands.command(name="weekly", description="Claim your weekly coins.")
    @has_tier(TIER_MEMBER)
    async def weekly(self, ctx: commands.Context) -> None:
        await self._claim(ctx, "weekly", 7 * 86400, WEEKLY, "claimed your weekly")

    @commands.command(name="work", aliases=["job"], description="Work for some coins (once an hour).")
    @has_tier(TIER_MEMBER)
    async def work(self, ctx: commands.Context) -> None:
        pay = random.randint(WORK_MIN, WORK_MAX)
        try:
            wallet, _ = await self._run(eco.claim, ctx.guild.id, ctx.author.id, "work", WORK_COOLDOWN, pay)
        except eco.CooldownError as cd:
            await ctx.send(f"😮‍💨 You're tired. You can work again in **{human_time(cd.seconds_left)}**.")
            return
        await ctx.send(f"💼 You {random.choice(JOBS)} and earned {fmt(pay)}. Wallet: {fmt(wallet)}")
        self.bot.dispatch("zx_progress", ctx, "work")

    # ---------- moving coins ----------

    @commands.command(name="pay", aliases=["give-coins", "send"], description="Send coins to another member.")
    @has_tier(TIER_MEMBER)
    async def pay(self, ctx: commands.Context, member: FriendlyMember, amount: str) -> None:
        if member.bot:
            await ctx.send("Bots don't need coins 🤖")
            return
        try:
            value = parse_amount(amount)
            if value is None:
                value = (await self._run(eco.account, ctx.guild.id, ctx.author.id))["wallet"]
            await self._run(eco.transfer, ctx.guild.id, ctx.author.id, member.id, value)
        except ValueError:
            await ctx.send(f"Use a number, e.g. `{ctx.prefix}pay {member.display_name} 100` or `500`, `1.5k`, `all`.")
            return
        except eco.EconomyError as e:
            await ctx.send(f"❌ {str(e).capitalize()}.")
            return
        await ctx.send(f"💸 {ctx.author.mention} sent {fmt(value)} to {member.mention}.",
                       allowed_mentions=discord.AllowedMentions(users=[member]))
        self.bot.dispatch("zx_progress", ctx, "pay")

    async def _bank(self, ctx: commands.Context, amount: str, to_bank: bool) -> None:
        try:
            value = parse_amount(amount)
            acc = await self._run(eco.bank_move, ctx.guild.id, ctx.author.id, value, to_bank)
        except ValueError:
            await ctx.send(f"Use a number or `all`, e.g. `{ctx.prefix}{'deposit' if to_bank else 'withdraw'} all`.")
            return
        except eco.EconomyError as e:
            await ctx.send(f"❌ {str(e).capitalize()}.")
            return
        word = "Deposited" if to_bank else "Withdrew"
        await ctx.send(f"🏦 {word} {fmt(acc['moved'])}. Wallet: {acc['wallet']:,} · Bank: {acc['bank']:,}")

    @commands.command(name="deposit", aliases=["dep"], description="Move coins from your wallet to the bank (safe from robbers).")
    @has_tier(TIER_MEMBER)
    async def deposit(self, ctx: commands.Context, amount: str = "all") -> None:
        await self._bank(ctx, amount, True)

    @commands.command(name="withdraw", aliases=["with"], description="Move coins from the bank to your wallet.")
    @has_tier(TIER_MEMBER)
    async def withdraw(self, ctx: commands.Context, amount: str = "all") -> None:
        await self._bank(ctx, amount, False)

    @commands.command(name="rob", aliases=["steal"], description="Try to rob someone's wallet (risky!).")
    @has_tier(TIER_MEMBER)
    async def rob(self, ctx: commands.Context, member: FriendlyMember) -> None:
        if member.bot:
            await ctx.send("You can't rob a bot. It has nothing. Literally.")
            return
        success = random.random() < 0.40
        if success and await self._run(fdb.consume_effect, ctx.guild.id, member.id, "padlock"):
            await ctx.send(f"🔒 {member.display_name}'s padlock stopped you. The padlock broke, try again later.")
            return
        try:
            res = await self._run(
                eco.rob, ctx.guild.id, ctx.author.id, member.id,
                cooldown=ROB_COOLDOWN, success=success, share=random.uniform(0.10, 0.30), fine_share=0.15,
            )
        except eco.CooldownError as cd:
            await ctx.send(f"🚓 Lay low for **{human_time(cd.seconds_left)}** before robbing again.")
            return
        except eco.EconomyError as e:
            await ctx.send(f"❌ {str(e).capitalize()}.")
            return
        if res["success"]:
            await ctx.send(f"🦹 You robbed {member.mention} and got away with {fmt(res['amount'])}!",
                           allowed_mentions=discord.AllowedMentions(users=[member]))
        else:
            await ctx.send(f"🚔 You got caught robbing {member.display_name} and paid them a {fmt(res['amount'])} fine.")

    @commands.command(name="gamble", aliases=["bet", "cf"], description="Bet coins on a coin flip (45% to double).")
    @has_tier(TIER_MEMBER)
    async def gamble(self, ctx: commands.Context, amount: str) -> None:
        try:
            value = parse_amount(amount)
            if value is None:
                value = (await self._run(eco.account, ctx.guild.id, ctx.author.id))["wallet"]
            if value <= 0:
                raise eco.EconomyError("your wallet is empty")
            await self._run(eco.add, ctx.guild.id, ctx.author.id, -value)  # take the bet first
        except ValueError:
            await ctx.send(f"Use a number or `all`, e.g. `{ctx.prefix}gamble 100`.")
            return
        except eco.EconomyError as e:
            await ctx.send(f"❌ {str(e).capitalize()}.")
            return
        if random.random() < 0.45:
            wallet = await self._run(eco.add, ctx.guild.id, ctx.author.id, value * 2)
            await ctx.send(f"🪙 Heads! You won {fmt(value)}. Wallet: {fmt(wallet)}")
        else:
            wallet = (await self._run(eco.account, ctx.guild.id, ctx.author.id))["wallet"]
            await ctx.send(f"🪙 Tails… you lost {fmt(value)}. Wallet: {fmt(wallet)}")

    @commands.command(name="richest", aliases=["baltop", "rich"], description="Richest members on this server.")
    @has_tier(TIER_MEMBER)
    async def richest(self, ctx: commands.Context) -> None:
        rows = await self._run(eco.leaderboard, ctx.guild.id, 10)
        if not rows:
            await ctx.send(f"Nobody has coins yet. Try `{ctx.prefix}daily`!")
            return
        medals = {1: "🥇", 2: "🥈", 3: "🥉"}
        lines = []
        for i, (uid, total) in enumerate(rows, 1):
            m = ctx.guild.get_member(uid)
            lines.append(f"{medals.get(i, f'**{i}.**')} {truncate(m.display_name if m else f'user {uid}', 32)} — {COIN} {total:,}")
        await ctx.send(embed=discord.Embed(title=f"{COIN} Richest in {ctx.guild.name}", description="\n".join(lines),
                                           colour=discord.Colour(0xF1C40F)))

    # ---------- shop ----------

    @commands.command(name="shop", aliases=["store"], description="Browse the server shop.")
    @has_tier(TIER_MEMBER)
    async def shop(self, ctx: commands.Context) -> None:
        items = await self._run(eco.shop_items, ctx.guild.id)
        if not items:
            await ctx.send(f"The shop is empty. A Bot Admin can add items with `{ctx.prefix}shopadd price | name | @role | description`.")
            return
        e = discord.Embed(title=f"🛒 {ctx.guild.name} shop", colour=discord.Colour(0x2ECC71))
        for it in items:
            role = ctx.guild.get_role(it["role_id"]) if it["role_id"] else None
            extra = f"\nGives {role.mention}" if role else ""
            e.add_field(name=f"#{it['id']} · {it['name']} — {COIN} {it['price']:,}",
                        value=truncate(it["description"] or "—", 180) + extra, inline=False)
        e.set_footer(text=f"Buy with {ctx.prefix}buy <name or #id>")
        await ctx.send(embed=e)

    @commands.command(name="buy", aliases=["purchase"], description="Buy an item from the shop.")
    @has_tier(TIER_MEMBER)
    async def buy(self, ctx: commands.Context, *, item: str) -> None:
        found = await self._run(eco.find_item, ctx.guild.id, item)
        if found is None:
            await ctx.send(f"❌ No single shop item matches `{truncate(item, 40)}`. Check `{ctx.prefix}shop`.")
            return
        role = ctx.guild.get_role(found["role_id"]) if found["role_id"] else None
        if role is not None and role in ctx.author.roles:
            await ctx.send(f"You already have {role.mention}.", allowed_mentions=discord.AllowedMentions.none())
            return
        try:
            wallet = await self._run(eco.buy, ctx.guild.id, ctx.author.id, found)
        except eco.EconomyError as e:
            await ctx.send(f"❌ {str(e).capitalize()}.")
            return
        if role is not None:
            try:
                await ctx.author.add_roles(role, reason=f"ZeroX shop purchase #{found['id']}")
            except discord.HTTPException:
                await self._run(eco.refund, ctx.guild.id, ctx.author.id, found)
                await ctx.send("❌ I couldn't give you that role (my role must be above it), so you were refunded.")
                return
        await ctx.send(f"🛍️ You bought **{found['name']}** for {fmt(found['price'])}"
                       + (f" and got {role.mention}" if role else "") + f". Wallet: {fmt(wallet)}",
                       allowed_mentions=discord.AllowedMentions.none())

    @commands.command(name="inventory", aliases=["inv", "items"], description="Items you've bought.")
    @has_tier(TIER_MEMBER)
    async def inventory(self, ctx: commands.Context, member: FriendlyMember = None) -> None:
        target = member or ctx.author
        items = await self._run(eco.inventory, ctx.guild.id, target.id)
        if not items:
            await ctx.send(f"{target.display_name} has no items yet.")
            return
        lines = [f"• **{i['name']}** ×{i['qty']}" for i in items]
        await ctx.send(embed=discord.Embed(title=f"🎒 {target.display_name}'s inventory", description="\n".join(lines),
                                           colour=discord.Colour(0x3498DB)))

    # ---------- admin ----------

    @commands.command(name="shopadd", description="Adds a shop item: price | name | [@role] | [description].")
    @has_tier(TIER_ADMIN)
    async def shopadd(self, ctx: commands.Context, *, spec: str) -> None:
        parts = [p.strip() for p in spec.split("|")]
        if len(parts) < 2:
            await ctx.send(f"Use `{ctx.prefix}shopadd 500 | VIP | @VIP | Shiny name colour` (role and description optional).")
            return
        try:
            price = parse_amount(parts[0])
            if price is None:
                raise ValueError
        except ValueError:
            await ctx.send("❌ The price must be a positive number, like `500` or `2k`.")
            return
        name = parts[1][:60]
        role = None
        desc = None
        if len(parts) >= 3 and parts[2]:
            try:
                role = await FriendlyRole().convert(ctx, parts[2])
            except commands.BadArgument:
                desc = parts[2]
        if len(parts) >= 4:
            desc = parts[3]
        if role is not None:
            from zeroai.tools.perms import unsafe_auto_role

            why = unsafe_auto_role(role)
            if why:
                await ctx.send(f"❌ Can't sell that role: {why}.")
                return
            if ctx.guild.me is None or role >= ctx.guild.me.top_role:
                await ctx.send("❌ That role is above my highest role, so I couldn't give it out. Move my role higher first.")
                return
        try:
            item_id = await self._run(eco.shop_add, ctx.guild.id, name, price, role.id if role else None, desc)
        except eco.EconomyError as e:
            await ctx.send(f"❌ {str(e).capitalize()}.")
            return
        await ctx.send(f"✅ Added **#{item_id} {name}** for {fmt(price)}" + (f", gives {role.mention}" if role else "") + ".",
                       allowed_mentions=discord.AllowedMentions.none())

    @commands.command(name="shopremove", aliases=["shopdel"], description="Removes a shop item by its #id.")
    @has_tier(TIER_ADMIN)
    async def shopremove(self, ctx: commands.Context, item_id: str) -> None:
        try:
            ok = await self._run(eco.shop_remove, ctx.guild.id, int(item_id.lstrip("#")))
        except ValueError:
            await ctx.send(f"Use the item number from `{ctx.prefix}shop`, e.g. `{ctx.prefix}shopremove 3`.")
            return
        await ctx.send("🗑️ Removed." if ok else "❌ No item with that number.")

    @commands.command(name="givecoins", aliases=["addcoins"], description="Gives (or with a minus, takes) coins from a member.")
    @has_tier(TIER_ADMIN)
    async def givecoins(self, ctx: commands.Context, member: FriendlyMember, amount: int) -> None:
        if amount == 0:
            await ctx.send("Give a non-zero amount, e.g. `500` or `-200`.")
            return
        wallet = await self._run(eco.add, ctx.guild.id, member.id, amount, allow_negative=True)
        verb = "Gave" if amount > 0 else "Took"
        await ctx.send(f"✅ {verb} {fmt(abs(amount))} {'to' if amount > 0 else 'from'} {member.display_name}. Wallet: {fmt(wallet)}")


def setup(bot: commands.Bot) -> None:
    bot.add_cog(Economy(bot))
