"""Arcane-style leveling setup as plain commands (no AI): turn XP on/off, level-up messages, role rewards,
XP rate/cooldown, no-XP channels and roles, XP boosters, and XP management. Bot Admin+.

All of it edits the same leveling config the XP engine reads (zeroai/tools/community/leveling.py)."""

from __future__ import annotations

import discord
from discord.ext import commands

from utils.permissions import TIER_ADMIN, has_tier
from utils.toolbridge import call_tool, reply_result


async def _cfg(ctx: commands.Context) -> dict:
    ai = ctx.bot.get_cog("AI")
    if ai is not None:
        ai._ensure_db()
    from zeroai.tools.community.leveling import _config

    return await _config(ctx.guild.id)


async def _save(ctx: commands.Context, cfg: dict) -> None:
    from zeroai.tools.community.leveling import _save as save

    await save(ctx.guild.id, cfg, ctx.author.id)


def _toggle_id(lst: list, value: str) -> bool:
    """Add value if missing (returns True), else remove it (returns False)."""
    if value in lst:
        lst.remove(value)
        return False
    lst.append(value)
    return True


class LevelsAdmin(commands.Cog, name="Levels"):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @commands.command(name="levelsystem", aliases=["leveling"], description="Turns levels on or off, or shows the setup.")
    @has_tier(TIER_ADMIN)
    async def levelsystem(self, ctx: commands.Context, state: str = "") -> None:
        cfg = await _cfg(ctx)
        s = state.strip().lower()
        if s in {"on", "enable", "yes"}:
            data = await call_tool(ctx, "setup_leveling", enabled=True)
            await reply_result(ctx, data, f"✅ Levels are **on**. Members earn XP by chatting. See `{ctx.prefix}help levelrole`.")
            return
        if s in {"off", "disable", "no"}:
            data = await call_tool(ctx, "setup_leveling", enabled=False)
            await reply_result(ctx, data, "✅ Levels are **off** (XP is kept).")
            return
        roles = cfg.get("roles") or {}
        where = cfg.get("announce", "same")
        where_txt = {"same": "same channel", "off": "off", "dm": "DMs"}.get(where) or f"<#{where}>"
        boosts = cfg.get("boosts") or {}
        e = discord.Embed(title="⭐ Level system", colour=discord.Colour(0xF1C40F))
        e.add_field(name="Status", value="on" if cfg.get("enabled") else "off")
        e.add_field(name="XP per message", value=f"~{cfg.get('xp', 20)} every {cfg.get('cooldown', 60)}s")
        e.add_field(name="Level-up messages", value=where_txt)
        e.add_field(name="Role rewards", value=str(len(roles)))
        e.add_field(name="Stack roles", value="yes" if cfg.get("stack_roles", True) else "only highest")
        e.add_field(name="XP boosters", value=str(len(boosts)))
        e.add_field(name="No-XP", value=f"{len(cfg.get('ignore') or [])} channels · {len(cfg.get('ignore_roles') or [])} roles")
        e.set_footer(text=f"{ctx.prefix}levelsystem on|off")
        await ctx.send(embed=e)

    @commands.command(name="levelchannel", description="Where level-ups are announced: #channel, here, dm or off.")
    @has_tier(TIER_ADMIN)
    async def levelchannel(self, ctx: commands.Context, *, where: str) -> None:
        target = "same" if where.strip().lower() in {"here", "same"} else where
        data = await call_tool(ctx, "setup_leveling", enabled=(await _cfg(ctx)).get("enabled", False), announce_channel=target)
        await reply_result(ctx, data, f"✅ Level-up messages: **{where}**.")

    @commands.command(name="levelmessage", aliases=["levelmsg"], description="Level-up message. {mention} {user} {level} {server}.")
    @has_tier(TIER_ADMIN)
    async def levelmessage(self, ctx: commands.Context, *, text: str) -> None:
        data = await call_tool(ctx, "setup_leveling", enabled=(await _cfg(ctx)).get("enabled", False), message=text)
        await reply_result(ctx, data, "✅ Level-up message saved.")

    @commands.command(name="xprate", description="XP per message (1-200) and optional cooldown in seconds.")
    @has_tier(TIER_ADMIN)
    async def xprate(self, ctx: commands.Context, xp: int, cooldown: int = None) -> None:
        data = await call_tool(ctx, "setup_leveling", enabled=(await _cfg(ctx)).get("enabled", False),
                               xp_per_message=xp, cooldown_seconds=cooldown)
        await reply_result(ctx, data, f"✅ About {max(1, min(xp, 200))} XP per message"
                           + (f", once every {cooldown}s." if cooldown is not None else "."))

    @commands.command(name="levelrole", description="Role reward at a level: levelrole 10 @Role, or levelrole 10 remove.")
    @has_tier(TIER_ADMIN)
    async def levelrole(self, ctx: commands.Context, level: int, *, role: str) -> None:
        if role.strip().lower() in {"remove", "none", "off", "delete"}:
            data = await call_tool(ctx, "remove_level_role", level=level)
            await reply_result(ctx, data, f"✅ Removed the level {level} reward.")
            return
        data = await call_tool(ctx, "set_level_role", level=level, role=role)
        await reply_result(ctx, data, f"✅ Members get **{data.get('role', role)}** at level {level}.")

    @commands.command(name="levelroles", description="Lists level role rewards.")
    @has_tier(TIER_ADMIN)
    async def levelroles(self, ctx: commands.Context) -> None:
        roles = (await _cfg(ctx)).get("roles") or {}
        if not roles:
            await ctx.send(f"No role rewards yet. Add one with `{ctx.prefix}levelrole 5 @Role`.")
            return
        lines = [f"Level **{lvl}** → <@&{rid}>" for lvl, rid in sorted(roles.items(), key=lambda kv: int(kv[0]))]
        await ctx.send(embed=discord.Embed(title="🏅 Level rewards", description="\n".join(lines), colour=discord.Colour(0xF1C40F)),
                       allowed_mentions=discord.AllowedMentions.none())

    @commands.command(name="levelstack", description="on = keep every earned role, off = only the highest.")
    @has_tier(TIER_ADMIN)
    async def levelstack(self, ctx: commands.Context, state: str) -> None:
        on = state.strip().lower() in {"on", "yes", "true", "stack"}
        data = await call_tool(ctx, "setup_leveling", enabled=(await _cfg(ctx)).get("enabled", False), stack_roles=on)
        await reply_result(ctx, data, "✅ Members keep every earned level role." if on else "✅ Members keep only their highest level role.")

    @commands.command(name="noxp", description="Toggles no-XP for a #channel or @role.")
    @has_tier(TIER_ADMIN)
    async def noxp(self, ctx: commands.Context, *, target: str) -> None:
        cfg = await _cfg(ctx)
        try:
            ch = await commands.GuildChannelConverter().convert(ctx, target)
            added = _toggle_id(cfg.setdefault("ignore", []), str(ch.id))
            label = ch.mention
        except commands.BadArgument:
            try:
                role = await commands.RoleConverter().convert(ctx, target)
            except commands.BadArgument:
                await ctx.send("❌ Mention a channel or a role.")
                return
            added = _toggle_id(cfg.setdefault("ignore_roles", []), str(role.id))
            label = role.mention
        await _save(ctx, cfg)
        await ctx.send(f"✅ {label} {'no longer earns' if added else 'earns'} XP{' now' if not added else ''}.",
                       allowed_mentions=discord.AllowedMentions.none())

    @commands.command(name="xpboost", aliases=["xpmultiplier"], description="XP multiplier for a @role or #channel (e.g. 2 = double, 1 = remove).")
    @has_tier(TIER_ADMIN)
    async def xpboost(self, ctx: commands.Context, target: str, multiplier: float) -> None:
        if not 0 <= multiplier <= 10:
            await ctx.send("❌ Use a multiplier from 0 to 10 (1 removes the booster, 0 means no XP).")
            return
        try:
            obj = await commands.RoleConverter().convert(ctx, target)
        except commands.BadArgument:
            try:
                obj = await commands.GuildChannelConverter().convert(ctx, target)
            except commands.BadArgument:
                await ctx.send("❌ Mention a role or a channel.")
                return
        cfg = await _cfg(ctx)
        boosts = cfg.setdefault("boosts", {})
        if multiplier == 1:
            boosts.pop(str(obj.id), None)
            msg = f"✅ Removed the XP booster for {obj.mention}."
        else:
            boosts[str(obj.id)] = round(multiplier, 2)
            msg = f"✅ {obj.mention} now earns **×{multiplier:g}** XP."
        await _save(ctx, cfg)
        await ctx.send(msg, allowed_mentions=discord.AllowedMentions.none())

    @commands.command(name="xpboosts", description="Lists XP boosters and no-XP channels/roles.")
    @has_tier(TIER_ADMIN)
    async def xpboosts(self, ctx: commands.Context) -> None:
        cfg = await _cfg(ctx)
        lines = []
        for oid, m in (cfg.get("boosts") or {}).items():
            obj = ctx.guild.get_role(int(oid)) or ctx.guild.get_channel(int(oid))
            if obj is not None:
                lines.append(f"{obj.mention} ×{m:g}")
        lines += [f"<#{c}> no XP" for c in cfg.get("ignore") or []]
        lines += [f"<@&{r}> no XP" for r in cfg.get("ignore_roles") or []]
        await ctx.send(embed=discord.Embed(title="⚡ XP boosters", description="\n".join(lines) or "None set.",
                                           colour=discord.Colour(0xF1C40F)), allowed_mentions=discord.AllowedMentions.none())

    @commands.command(name="givexp", description="Gives (or with a minus, takes) XP from a member.")
    @has_tier(TIER_ADMIN)
    async def givexp(self, ctx: commands.Context, member: discord.Member, amount: int) -> None:
        data = await call_tool(ctx, "set_member_xp", member=str(member.id), add=amount)
        await reply_result(ctx, data, f"✅ {member.display_name} now has {data.get('xp', '?')} XP (level {data.get('level', '?')}).")

    @commands.command(name="setlevel", description="Sets a member's level.")
    @has_tier(TIER_ADMIN)
    async def setlevel(self, ctx: commands.Context, member: discord.Member, level: int) -> None:
        data = await call_tool(ctx, "set_member_xp", member=str(member.id), level=level)
        await reply_result(ctx, data, f"✅ {member.display_name} is now level {data.get('level', level)}.")

    @commands.command(name="resetxp", description="Resets a member's XP, or everyone's with: resetxp all confirm.")
    @has_tier(TIER_ADMIN)
    async def resetxp(self, ctx: commands.Context, target: str, confirm: str = "") -> None:
        if target.lower() == "all":
            if confirm.lower() != "confirm":
                await ctx.send(f"⚠️ This wipes everyone's XP. Run `{ctx.prefix}resetxp all confirm` to do it.")
                return
            data = await call_tool(ctx, "reset_xp", member="all", confirm=True)
            await reply_result(ctx, data, "✅ Everyone's XP was reset.")
            return
        try:
            member = await commands.MemberConverter().convert(ctx, target)
        except commands.BadArgument:
            await ctx.send("❌ Couldn't find that member.")
            return
        data = await call_tool(ctx, "reset_xp", member=str(member.id))
        await reply_result(ctx, data, f"✅ Reset {member.display_name}'s XP.")


def setup(bot: commands.Bot) -> None:
    bot.add_cog(LevelsAdmin(bot))
