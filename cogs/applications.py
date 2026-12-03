"""Appy-style applications (no AI): staff build forms with questions, members apply from a button or
`!apply`, answer in DMs, and staff accept (optionally giving a role) or deny with a reason.

Buttons use fixed custom ids handled in on_interaction, so they keep working after restarts."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import discord
from discord.ext import commands

from utils import apps_db as apps
from utils.helpers import truncate
from utils.permissions import TIER_ADMIN, TIER_MEMBER, get_user_tier, has_tier

PREFIX_ID = "zxapp:"
ANSWER_TIMEOUT = 600  # seconds per question


class DenyModal(discord.ui.Modal):
    def __init__(self, cog: "Applications", sub_id: int):
        super().__init__(title="Deny application")
        self.cog, self.sub_id = cog, sub_id
        self.add_item(discord.ui.InputText(label="Reason (sent to the applicant)", style=discord.InputTextStyle.long,
                                           required=False, max_length=500))

    async def callback(self, interaction: discord.Interaction) -> None:
        await self.cog._decide(interaction, self.sub_id, "denied", self.children[0].value or "")


def review_view(sub_id: int, *, disabled: bool = False) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(discord.ui.Button(label="Accept", style=discord.ButtonStyle.success, emoji="✅",
                                    custom_id=f"{PREFIX_ID}accept:{sub_id}", disabled=disabled))
    view.add_item(discord.ui.Button(label="Deny", style=discord.ButtonStyle.danger, emoji="✖️",
                                    custom_id=f"{PREFIX_ID}deny:{sub_id}", disabled=disabled))
    return view


class Applications(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        # users answering questions in DMs right now (modmail ignores their DMs meanwhile)
        if not hasattr(bot, "dm_sessions"):
            bot.dm_sessions = set()

    async def _run(self, fn, *a, **kw):
        return await asyncio.to_thread(fn, *a, **kw)

    async def _form_or_say(self, ctx: commands.Context, name: str) -> dict | None:
        form = await self._run(apps.get_form, ctx.guild.id, name)
        if form is None:
            await ctx.send(f"❌ No application called **{truncate(name, 40)}**. See `{ctx.prefix}applications`.")
        return form

    # ---------- staff setup ----------

    @commands.command(name="appcreate", description="Creates an application form: appcreate Staff")
    @has_tier(TIER_ADMIN)
    async def appcreate(self, ctx: commands.Context, *, name: str) -> None:
        try:
            form = await self._run(apps.create_form, ctx.guild.id, name)
        except apps.AppError as e:
            await ctx.send(f"❌ {str(e).capitalize()}.")
            return
        p = ctx.prefix
        await ctx.send(
            f"✅ Created **{form['name']}**. Next:\n"
            f"• `{p}appq {form['name']} add Why do you want to join staff?` (add questions)\n"
            f"• `{p}appchannel {form['name']} #applications` (where staff review them)\n"
            f"• `{p}approle {form['name']} @Staff` (optional role on accept)\n"
            f"• `{p}apppanel {form['name']}` (posts an Apply button)"
        )

    @commands.command(name="appdelete", description="Deletes an application form and its submissions.")
    @has_tier(TIER_ADMIN)
    async def appdelete(self, ctx: commands.Context, *, name: str) -> None:
        form = await self._form_or_say(ctx, name)
        if form:
            await self._run(apps.delete_form, ctx.guild.id, form["id"])
            await ctx.send(f"🗑️ Deleted **{form['name']}**.")

    @commands.command(name="appq", aliases=["appquestion"], description="Questions: appq <app> add <text> | remove <n> | list")
    @has_tier(TIER_ADMIN)
    async def appq(self, ctx: commands.Context, name: str, action: str = "list", *, text: str = "") -> None:
        form = await self._form_or_say(ctx, name)
        if not form:
            return
        qs = list(form["questions"])
        act = action.lower()
        if act == "add":
            if not text.strip():
                await ctx.send(f"Write the question after `add`, e.g. `{ctx.prefix}appq {form['name']} add How old are you?`")
                return
            if len(qs) >= apps.MAX_QUESTIONS:
                await ctx.send(f"❌ Max {apps.MAX_QUESTIONS} questions.")
                return
            qs.append(text.strip()[:300])
            await self._run(apps.update_form, ctx.guild.id, form["id"], questions=qs)
            await ctx.send(f"✅ Added question **{len(qs)}**.")
            return
        if act in {"remove", "delete", "del"}:
            try:
                n = int(text.strip())
                removed = qs.pop(n - 1)
            except (ValueError, IndexError):
                await ctx.send(f"Give the question number, e.g. `{ctx.prefix}appq {form['name']} remove 2`.")
                return
            await self._run(apps.update_form, ctx.guild.id, form["id"], questions=qs)
            await ctx.send(f"🗑️ Removed: {truncate(removed, 100)}")
            return
        lines = [f"**{i}.** {q}" for i, q in enumerate(qs, 1)] or ["No questions yet."]
        await ctx.send(embed=discord.Embed(title=f"📝 {form['name']} questions", description="\n".join(lines)[:4000],
                                           colour=discord.Colour(0x5865F2)))

    @commands.command(name="appchannel", description="Where submissions are posted for staff review.")
    @has_tier(TIER_ADMIN)
    async def appchannel(self, ctx: commands.Context, name: str, channel: discord.TextChannel) -> None:
        form = await self._form_or_say(ctx, name)
        if form:
            await self._run(apps.update_form, ctx.guild.id, form["id"], review_channel_id=channel.id)
            await ctx.send(f"✅ **{form['name']}** submissions go to {channel.mention}.")

    @commands.command(name="approle", description="Role given when an application is accepted (or none).")
    @has_tier(TIER_ADMIN)
    async def approle(self, ctx: commands.Context, name: str, *, role: str) -> None:
        form = await self._form_or_say(ctx, name)
        if not form:
            return
        if role.strip().lower() in {"none", "off", "remove"}:
            await self._run(apps.update_form, ctx.guild.id, form["id"], accept_role_id=None)
            await ctx.send(f"✅ Accepting **{form['name']}** won't give a role.")
            return
        try:
            r = await commands.RoleConverter().convert(ctx, role)
        except commands.BadArgument:
            await ctx.send("❌ Couldn't find that role.")
            return
        if ctx.guild.me is None or r >= ctx.guild.me.top_role:
            await ctx.send("❌ That role is above my highest role, so I couldn't give it. Move my role higher.")
            return
        if r.managed or r.is_default():
            await ctx.send("❌ That role can't be handed out.")
            return
        if ctx.author.id != ctx.guild.owner_id and r >= ctx.author.top_role:
            await ctx.send("❌ You can't set a role that is equal to or above your own highest role.")
            return
        await self._run(apps.update_form, ctx.guild.id, form["id"], accept_role_id=r.id)
        await ctx.send(f"✅ Accepted applicants for **{form['name']}** get {r.mention}.",
                       allowed_mentions=discord.AllowedMentions.none())

    @commands.command(name="appopen", description="Opens an application for new submissions.")
    @has_tier(TIER_ADMIN)
    async def appopen(self, ctx: commands.Context, *, name: str) -> None:
        form = await self._form_or_say(ctx, name)
        if form:
            await self._run(apps.update_form, ctx.guild.id, form["id"], is_open=1)
            await ctx.send(f"✅ **{form['name']}** is open.")

    @commands.command(name="appclose", description="Closes an application (no new submissions).")
    @has_tier(TIER_ADMIN)
    async def appclose(self, ctx: commands.Context, *, name: str) -> None:
        form = await self._form_or_say(ctx, name)
        if form:
            await self._run(apps.update_form, ctx.guild.id, form["id"], is_open=0)
            await ctx.send(f"🔒 **{form['name']}** is closed.")

    @commands.command(name="apppanel", description="Posts an Apply button for an application.")
    @has_tier(TIER_ADMIN)
    async def apppanel(self, ctx: commands.Context, name: str, channel: discord.TextChannel = None) -> None:
        form = await self._form_or_say(ctx, name)
        if not form:
            return
        if not form["questions"]:
            await ctx.send(f"❌ Add questions first: `{ctx.prefix}appq {form['name']} add <question>`.")
            return
        dest = channel or ctx.channel
        e = discord.Embed(title=f"📝 {form['name']} application",
                          description=f"Click **Apply** to start. I'll DM you {len(form['questions'])} question(s).",
                          colour=discord.Colour(0x5865F2))
        view = discord.ui.View(timeout=None)
        view.add_item(discord.ui.Button(label="Apply", style=discord.ButtonStyle.primary, emoji="📝",
                                        custom_id=f"{PREFIX_ID}apply:{form['id']}"))
        await dest.send(embed=e, view=view)
        if dest != ctx.channel:
            await ctx.send(f"✅ Posted the panel in {dest.mention}.")

    @commands.command(name="appinfo", description="Shows an application's setup.")
    @has_tier(TIER_ADMIN)
    async def appinfo(self, ctx: commands.Context, *, name: str) -> None:
        form = await self._form_or_say(ctx, name)
        if not form:
            return
        e = discord.Embed(title=f"📝 {form['name']}", colour=discord.Colour(0x5865F2))
        e.add_field(name="Status", value="open" if form["open"] else "closed")
        e.add_field(name="Questions", value=str(len(form["questions"])))
        e.add_field(name="Review channel", value=f"<#{form['review_channel_id']}>" if form["review_channel_id"] else "not set")
        e.add_field(name="Role on accept", value=f"<@&{form['accept_role_id']}>" if form["accept_role_id"] else "none")
        waiting = await self._run(apps.pending, ctx.guild.id, form["id"])
        e.add_field(name="Waiting for review", value=str(len(waiting)))
        await ctx.send(embed=e, allowed_mentions=discord.AllowedMentions.none())

    # ---------- members ----------

    @commands.command(name="applications", aliases=["apps"], description="Lists the applications you can apply for.")
    @has_tier(TIER_MEMBER)
    async def applications(self, ctx: commands.Context) -> None:
        forms = [f for f in await self._run(apps.list_forms, ctx.guild.id) if f["open"] and f["questions"]]
        if not forms:
            await ctx.send("There are no open applications right now.")
            return
        lines = [f"• **{f['name']}** — {len(f['questions'])} questions · `{ctx.prefix}apply {f['name']}`" for f in forms]
        await ctx.send(embed=discord.Embed(title="📝 Open applications", description="\n".join(lines), colour=discord.Colour(0x5865F2)))

    @commands.command(name="apply", description="Apply for something, e.g. apply Staff.")
    @has_tier(TIER_MEMBER)
    async def apply(self, ctx: commands.Context, *, name: str) -> None:
        form = await self._form_or_say(ctx, name)
        if form:
            note = await self._start(ctx.author, ctx.guild, form)
            await ctx.send(note)

    async def _start(self, member: discord.Member, guild: discord.Guild, form: dict) -> str:
        """Checks + launches the DM interview in the background. Returns what to tell the member now."""
        if not form["open"]:
            return f"🔒 **{form['name']}** isn't accepting applications right now."
        if not form["questions"]:
            return f"**{form['name']}** has no questions yet."
        if not form["review_channel_id"] or guild.get_channel(form["review_channel_id"]) is None:
            return "Staff haven't set a review channel for this application yet."
        if member.id in self.bot.dm_sessions:
            return "You're already answering an application in your DMs."
        if await self._run(apps.has_pending, guild.id, form["id"], member.id):
            return "You already have an application waiting for review."
        try:
            await member.send(
                f"📝 **{form['name']}** application for **{guild.name}** — {len(form['questions'])} question(s). "
                "Reply to each one here. Type `cancel` to stop."
            )
        except discord.HTTPException:
            return "I can't DM you. Turn on DMs from server members (Privacy Settings), then try again."
        self.bot.dm_sessions.add(member.id)
        task = asyncio.create_task(self._interview(member, guild, form))
        task.add_done_callback(lambda _t: self.bot.dm_sessions.discard(member.id))
        return "📬 Check your DMs!"

    async def _interview(self, member: discord.Member, guild: discord.Guild, form: dict) -> None:
        answers: list[dict[str, str]] = []
        dm = member.dm_channel or await member.create_dm()
        for i, q in enumerate(form["questions"], 1):
            await dm.send(f"**{i}/{len(form['questions'])}.** {q}")
            try:
                msg = await self.bot.wait_for(
                    "message", check=lambda m: m.author.id == member.id and m.channel.id == dm.id, timeout=ANSWER_TIMEOUT
                )
            except asyncio.TimeoutError:
                await dm.send("⏰ You took too long, so the application was cancelled. You can start again anytime.")
                return
            if msg.content.strip().lower() == "cancel":
                await dm.send("Application cancelled.")
                return
            text = msg.content.strip() or ("(attachment) " + " ".join(a.url for a in msg.attachments))
            answers.append({"q": q, "a": text[:1000]})
        try:
            sub_id = await self._run(apps.submit, guild.id, form["id"], member.id, answers)
        except apps.AppError as e:
            await dm.send(f"❌ {str(e).capitalize()}.")
            return
        channel = guild.get_channel(form["review_channel_id"])
        e = discord.Embed(title=f"📝 {form['name']} application #{sub_id}", colour=discord.Colour(0x5865F2),
                          timestamp=datetime.now(timezone.utc))
        e.set_author(name=f"{member} ({member.id})", icon_url=member.display_avatar.url)
        for a in answers[:24]:
            e.add_field(name=truncate(a["q"], 250), value=truncate(a["a"], 1000) or "—", inline=False)
        e.add_field(name="Status", value="⏳ Waiting for review", inline=False)
        try:
            await channel.send(embed=e, view=review_view(sub_id), allowed_mentions=discord.AllowedMentions.none())
        except (discord.HTTPException, AttributeError):
            await dm.send("✅ Submitted, but I couldn't post it for staff — please tell a staff member.")
            return
        await dm.send(f"✅ Your **{form['name']}** application was submitted. You'll get a DM when staff decide.")

    # ---------- buttons ----------

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction) -> None:
        if interaction.type is not discord.InteractionType.component:
            return
        cid = str((interaction.data or {}).get("custom_id") or "")
        if not cid.startswith(PREFIX_ID) or interaction.guild is None:
            return
        parts = cid.split(":")
        if len(parts) != 3 or not parts[2].isdigit():
            return
        action, obj_id = parts[1], int(parts[2])
        member = interaction.guild.get_member(interaction.user.id)
        if member is None and isinstance(interaction.user, discord.Member):
            member = interaction.user
        if member is None:
            await interaction.response.send_message("I couldn't load your member info — try again in a moment.", ephemeral=True)
            return
        if action == "apply":
            form = await self._run(apps.get_form, interaction.guild.id, obj_id)
            if form is None:
                await interaction.response.send_message("That application no longer exists.", ephemeral=True)
                return
            note = await self._start(member, interaction.guild, form)
            await interaction.response.send_message(note, ephemeral=True)
            return
        if get_user_tier(member) < TIER_ADMIN:
            await interaction.response.send_message("Only Bot Admins can review applications.", ephemeral=True)
            return
        if action == "accept":
            await self._decide(interaction, obj_id, "accepted", "")
        elif action == "deny":
            await interaction.response.send_modal(DenyModal(self, obj_id))

    async def _decide(self, interaction: discord.Interaction, sub_id: int, status: str, reason: str) -> None:
        sub = await self._run(apps.get_submission, sub_id)
        if sub is None or sub["guild_id"] != interaction.guild.id:
            await interaction.response.send_message("That application no longer exists.", ephemeral=True)
            return
        if not await self._run(apps.decide, sub_id, status, interaction.user.id, reason):
            await interaction.response.send_message("Someone already reviewed this application.", ephemeral=True)
            return
        form = await self._run(apps.get_form, interaction.guild.id, sub["form_id"])
        name = form["name"] if form else "application"
        applicant = interaction.guild.get_member(sub["user_id"])
        notes = []
        if status == "accepted" and form and form["accept_role_id"] and applicant is not None:
            role = interaction.guild.get_role(form["accept_role_id"])
            if role is not None:
                try:
                    await applicant.add_roles(role, reason=f"{name} application accepted by {interaction.user}")
                    notes.append(f"gave {role.mention}")
                except discord.HTTPException:
                    notes.append(f"couldn't give {role.mention} (check my role position)")
        if applicant is not None:
            text = (f"🎉 Your **{name}** application in **{interaction.guild.name}** was **accepted**!"
                    if status == "accepted" else
                    f"Your **{name}** application in **{interaction.guild.name}** was **denied**."
                    + (f"\nReason: {reason}" if reason else ""))
            try:
                await applicant.send(text)
            except discord.HTTPException:
                notes.append("couldn't DM the applicant")
        msg = interaction.message
        if msg is not None and msg.embeds:
            e = msg.embeds[0]
            label = ("✅ Accepted" if status == "accepted" else "✖️ Denied") + f" by {interaction.user.display_name}"
            if reason:
                label += f" — {truncate(reason, 200)}"
            for i, f in enumerate(e.fields):
                if f.name == "Status":
                    e.set_field_at(i, name="Status", value=label, inline=False)
            e.colour = discord.Colour.green() if status == "accepted" else discord.Colour.red()
            await interaction.response.edit_message(embed=e, view=review_view(sub_id, disabled=True))
        else:
            await interaction.response.send_message(f"Marked as {status}.", ephemeral=True)
        if notes:
            await interaction.followup.send("ℹ️ " + "; ".join(notes) + ".", ephemeral=True,
                                            allowed_mentions=discord.AllowedMentions.none())


def setup(bot: commands.Bot) -> None:
    bot.add_cog(Applications(bot))
