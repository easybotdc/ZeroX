"""ZeroX AI cog: the `!ai` command (server owners, Discord Administrators and Bot Controllers only)
plus the no-AI automations / logging / scheduler that used to be the standalone MimicBot.

Everything the AI can do lives in `zeroai/` (tools, agent, OpenRouter client, storage). This cog is the
glue between that engine and the ZeroX bot: event listeners, background scheduler and the command.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from pathlib import Path
from typing import Any, Optional

import aiohttp
import discord
from discord.ext import commands

from zeroai.ai.agent import Agent, ChatResult
from zeroai.ai.budget import over_budget
from zeroai.ai.context import ContextPlan, plan_for
from zeroai.ai import ratelimit
from zeroai.ai.openrouter import OpenRouterClient
from zeroai.ai.prompts import (
    build_system_prompt,
    build_user_payload,
    collect_channel_history,
    forum_starter_context,
    visible_setting_lines,
)
from zeroai.bot import automations, events, interactions, scheduler, server_logs
from zeroai.core import runtime
from zeroai.core.access import is_admin_or_owner, resolve_guild_member
from zeroai.core.config import (
    CHAT_DEADLINE_SECONDS,
    GUILD_QUEUE_MAX,
    PURGE_REPLY_DELETE_SECONDS,
    SUMMARY_KEEP_RECENT,
    SUMMARY_MAX_TOKENS,
    SUMMARY_TRIGGER_TURNS,
    TYPING_KEEPALIVE_SECONDS,
    load_config,
)
from zeroai.slash.sync import sync_guild_slash_commands
from zeroai.storage.db import BotDB, db
from zeroai.tools.registry.catalog import write_tools_txt
from zeroai.utils.text import describe_error, pick_fail_reply, split_message, strip_bot_mention, truncate

log = logging.getLogger("zerox.ai")

# Bot replies never ping @everyone/@here/roles, whatever the model writes
_SAFE_MENTIONS = discord.AllowedMentions(everyone=False, roles=False, users=True, replied_user=False)


class AI(commands.Cog, name="AI"):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.config = load_config(strict=False)
        # The engine's tools reach the bot through zeroai.core.runtime and read these two attributes.
        bot.config = self.config  # type: ignore[attr-defined]
        bot._openrouter = None  # type: ignore[attr-defined]

        self._http_session: Optional[aiohttp.ClientSession] = None
        self._openrouter: Optional[OpenRouterClient] = None
        self._agent: Optional[Agent] = None
        self._db: BotDB = db
        self._system_prompt = ""
        self._guild_locks: dict[int, asyncio.Lock] = {}
        self._guild_queues: dict[int, int] = {}
        self._summaries_running: set[tuple[int, int]] = set()
        self._scheduler_task: Optional[asyncio.Task[None]] = None
        self._background: set[asyncio.Task[Any]] = set()
        self._ready_once = False
        # Recent AI answer ids (replying to one continues the conversation); DB covers older ones.
        self._ai_msg_ids: deque[int] = deque(maxlen=500)

    # ---------- lifecycle ----------

    def _spawn(self, coro: Any, name: str) -> None:
        task = asyncio.create_task(coro, name=name)
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    async def _ensure_openrouter(self) -> Optional[OpenRouterClient]:
        """Lazily create the aiohttp + OpenRouter clients. None when no OPENROUTER_API_KEY is set."""
        if not self.config.ai_enabled:
            return None
        if self._http_session is None or self._http_session.closed:
            self._http_session = aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(limit=32, ttl_dns_cache=300, keepalive_timeout=30),
            )
            self._openrouter = None
        if self._openrouter is None:
            self._openrouter = OpenRouterClient(self.config, self._http_session)
            self._agent = Agent(self._openrouter)
            self.bot._openrouter = self._openrouter  # type: ignore[attr-defined]
            log.info("aiohttp session ready; model=%s", self.config.openrouter_model)
            try:
                await self._openrouter.ensure_models()
            except Exception:
                log.debug("initial model refresh skipped")
        return self._openrouter

    def _ensure_db(self) -> BotDB:
        if self._db._conn is None:
            if self.config.db_path:
                self._db.path = Path(self.config.db_path)
            self._db.open()
        return self._db

    async def shutdown(self) -> None:
        """Cancel background work and close the HTTP session / database (called from ZeroXBot.close)."""
        tasks = [t for t in (self._scheduler_task, *self._background) if t is not None and not t.done()]
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if self._http_session and not self._http_session.closed:
            await self._http_session.close()
        try:
            self._db.close()
        except Exception:
            pass


    @commands.Cog.listener()
    async def on_ready(self) -> None:
        if self._ready_once:
            return  # on_ready fires again after every gateway resume — do the setup once
        self._ready_once = True
        runtime.set_bot(self.bot)  # type: ignore[arg-type]
        self._ensure_db()
        try:
            write_tools_txt()
        except OSError:
            log.exception("failed to write TOOLS.txt")
        self._system_prompt = build_system_prompt(self.config.bot_personality)
        if self.config.ai_enabled:
            await self._ensure_openrouter()
        else:
            log.warning("OPENROUTER_API_KEY not set — the !ai command is disabled (everything else works)")

        self._scheduler_task = scheduler.start(self.bot)  # type: ignore[arg-type]
        self._spawn(self._restore_slash_commands(), "zerox-slash-restore")
        self._spawn(self._chunk_guilds(), "zerox-chunk-guilds")
        from zeroai.tools.guild.invite_tracking import warm_all

        self._spawn(warm_all(self.bot), "zerox-invite-cache")

    async def _restore_slash_commands(self) -> None:
        # Let the main bot finish its own slash sync first so we never race it.
        for _ in range(60):
            if getattr(self.bot, "commands_synced", False):
                break
            await asyncio.sleep(1)
        try:
            guild_ids = await self._db.a_list_guilds_with_slash_commands()
        except Exception:
            log.exception("slash command restore skipped")
            return
        for gid in guild_ids:
            if self.bot.get_guild(gid) is None:
                continue
            try:
                n = await sync_guild_slash_commands(gid)
                log.info("restored %d custom slash command(s) for guild %s", n, gid)
            except Exception:
                log.exception("failed restoring slash commands for guild %s", gid)

    async def _chunk_guilds(self) -> None:
        """Cache all members (fast name resolution) without blocking startup."""
        for g in list(self.bot.guilds):
            try:
                if not g.chunked:
                    await g.chunk()
            except Exception:
                log.debug("chunk failed for guild %s", g.id)

    # ---------- events (no AI) ----------

    @commands.Cog.listener()
    async def on_guild_join(self, guild: discord.Guild) -> None:
        self._spawn(guild.chunk(), f"zerox-chunk-{guild.id}")

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        await self._safe(events.on_member_join(member), "on_member_join")

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member) -> None:
        await self._safe(events.on_member_remove(member), "on_member_remove")

    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent) -> None:
        await self._safe(events.on_raw_reaction_add(payload, self.bot), "on_raw_reaction_add")  # type: ignore[arg-type]

    @commands.Cog.listener()
    async def on_raw_reaction_remove(self, payload: discord.RawReactionActionEvent) -> None:
        await self._safe(events.on_raw_reaction_remove(payload, self.bot), "on_raw_reaction_remove")  # type: ignore[arg-type]

    @commands.Cog.listener()
    async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent) -> None:
        await self._safe(server_logs.message_delete(self.bot, payload), "message_delete log")  # type: ignore[arg-type]

    @commands.Cog.listener()
    async def on_raw_bulk_message_delete(self, payload: discord.RawBulkMessageDeleteEvent) -> None:
        await self._safe(server_logs.bulk_message_delete(self.bot, payload), "bulk delete log")  # type: ignore[arg-type]

    @commands.Cog.listener()
    async def on_raw_message_edit(self, payload: discord.RawMessageUpdateEvent) -> None:
        await self._safe(server_logs.message_edit(self.bot, payload), "message_edit log")  # type: ignore[arg-type]

    @commands.Cog.listener()
    async def on_member_ban(self, guild: discord.Guild, user: discord.User) -> None:
        await self._safe(server_logs.member_ban(guild, user), "ban log")

    @commands.Cog.listener()
    async def on_member_unban(self, guild: discord.Guild, user: discord.User) -> None:
        await self._safe(server_logs.member_unban(guild, user), "unban log")

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member) -> None:
        await self._safe(server_logs.member_update(before, after), "member_update log")

    @commands.Cog.listener()
    async def on_guild_channel_create(self, channel: discord.abc.GuildChannel) -> None:
        await self._safe(server_logs.channel_change("create", channel), "channel log")

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel) -> None:
        await self._safe(server_logs.channel_change("delete", channel), "channel log")

    @commands.Cog.listener()
    async def on_guild_channel_update(self, before: discord.abc.GuildChannel, after: discord.abc.GuildChannel) -> None:
        await self._safe(server_logs.channel_change("update", after, before), "channel log")

    @commands.Cog.listener()
    async def on_guild_role_create(self, role: discord.Role) -> None:
        await self._safe(server_logs.role_change("create", role), "role log")

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role: discord.Role) -> None:
        await self._safe(server_logs.role_change("delete", role), "role log")

    @commands.Cog.listener()
    async def on_guild_role_update(self, before: discord.Role, after: discord.Role) -> None:
        await self._safe(server_logs.role_change("update", after, before), "role log")

    @commands.Cog.listener()
    async def on_voice_state_update(
        self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState
    ) -> None:
        await self._safe(server_logs.voice_state(member, before, after), "voice log")
        from zeroai.tools.channels.temp_voice import handle_voice

        await self._safe(handle_voice(member, before, after), "join-to-create")

    @commands.Cog.listener()
    async def on_invite_create(self, invite: discord.Invite) -> None:
        from zeroai.tools.guild.invite_tracking import on_invite_change

        await self._safe(on_invite_change(invite), "invite cache")

    @commands.Cog.listener()
    async def on_invite_delete(self, invite: discord.Invite) -> None:
        from zeroai.tools.guild.invite_tracking import on_invite_change

        await self._safe(on_invite_change(invite), "invite cache")

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction) -> None:
        await self._safe(interactions.handle(interaction), "interaction")

    @staticmethod
    async def _safe(coro: Any, label: str) -> None:
        try:
            await coro
        except Exception:
            log.exception("%s handler failed", label)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        """No-AI automations + modmail, and the ping/reply trigger for the AI (`!ai` is the command form)."""
        if message.author.bot or getattr(message, "webhook_id", None):
            return
        if self.bot.user is None or not self._ready_once:
            return
        if message.guild is None:
            if message.author.id in getattr(self.bot, "dm_sessions", ()):
                return  # they're answering application questions, not writing to modmail
            # DMs → modmail (if a shared server has it set up); the AI never answers DMs
            from zeroai.tools.community.modmail import handle_dm

            self._spawn(handle_dm(self.bot, message), "zerox-modmail-dm")
            return

        if isinstance(message.channel, discord.Thread):
            from zeroai.tools.community.modmail import handle_thread_message

            if await handle_thread_message(message):
                return

        self._spawn(automations.handle_message(self.bot, message), "zerox-automations")  # type: ignore[arg-type]

        # Ping / reply trigger. Hard gate first: only the owner, Discord Administrators and Bot Controllers
        # ever reach the model (no fetch, no typing, no tokens) — everyone else's pings are ignored.
        member = resolve_guild_member(message.guild, message.author)  # type: ignore[arg-type]
        if member is None or not is_admin_or_owner(member):
            return
        # An explicit @ZeroX in the text — not the silent "mention" Discord adds when you reply to any bot message.
        bot_id = self.bot.user.id
        content = message.content or ""
        mentioned = f"<@{bot_id}>" in content or f"<@!{bot_id}>" in content
        if not mentioned and not await self._is_reply_to_ai(message):
            return
        try:
            ctx = await self.bot.get_context(message)
            # "@ZeroX help", "@ZeroX ai …" are normal commands — the command system handles those.
            if ctx.valid:
                return
            # "!typo" replying to an AI answer is a mistyped command, not an AI request.
            if ctx.prefix is not None and not str(ctx.prefix).startswith("<@"):
                return
        except Exception:
            log.debug("get_context failed for ping trigger", exc_info=True)
        if not self.config.ai_enabled:
            if mentioned:
                await self._reply(message, "The AI isn't set up yet — add `OPENROUTER_API_KEY` to `.env` and restart me.")
            return
        request = strip_bot_mention(message.content or "", self.bot.user.id)
        if not request and not message.attachments:
            await self._reply(message, f"yo — tell me what you need, e.g. `@{self.bot.user.display_name} check server stats`")
            return
        await self._run_ai(message, member, request)

    async def _is_reply_to_ai(self, message: discord.Message) -> bool:
        """True only if this message replies to one of the AI's own answers (not help menus, game
        messages or error replies — replying "lol" to those must not spend tokens)."""
        ref = message.reference
        if self.bot.user is None or ref is None or ref.message_id is None or message.guild is None:
            return False
        if ref.message_id in self._ai_msg_ids:
            return True
        resolved = getattr(ref, "resolved", None)
        if isinstance(resolved, discord.Message) and resolved.author.id != self.bot.user.id:
            return False
        try:
            return bool(await self._db.a_is_assistant_message(message.guild.id, ref.message_id))
        except Exception:
            log.debug("assistant-message lookup failed", exc_info=True)
            return False

    # ---------- the !ai command ----------

    @commands.command(
        name="ai",
        description="Ask the ZeroX AI to manage the server (owner / Administrators / Bot Controllers only).",
    )
    @commands.guild_only()
    async def ai(self, ctx: commands.Context, *, request: str = "") -> None:
        message = ctx.message
        member = resolve_guild_member(ctx.guild, ctx.author)
        # Hard gate: nobody else ever reaches the model (no fetch, no typing, no tokens)
        if member is None or not is_admin_or_owner(member):
            raise commands.CheckFailure(
                "The AI is for the server owner, Administrators and **Bot Controllers** only."
            )
        request = (request or "").strip()
        if not self.config.ai_enabled:
            await ctx.send("The AI isn't set up yet — add `OPENROUTER_API_KEY` to `.env` and restart me.")
            return
        if not request:
            await ctx.send(
                f"Tell me what to do, e.g. `{ctx.prefix}ai check server stats` or "
                f"`{ctx.prefix}ai make a #announcements channel only admins can post in`."
            )
            return

        await self._run_ai(message, member, request)

    @commands.command(
        name="aibudget",
        description="Show this month's AI spend, or set/remove a monthly AI budget (admins / Bot Controllers).",
    )
    @commands.guild_only()
    async def aibudget(self, ctx: commands.Context, amount: str = "") -> None:
        member = resolve_guild_member(ctx.guild, ctx.author)
        if member is None or not is_admin_or_owner(member):
            raise commands.CheckFailure("AI budgets are for the server owner, Administrators and **Bot Controllers**.")
        self._ensure_db()
        from zeroai.ai.budget import budget_status
        from zeroai.tools.registry.dispatch import run_tool

        arg = amount.strip().lower().lstrip("$")
        if arg:
            if arg in {"off", "none", "0", "reset", "remove", "unlimited"}:
                args: dict[str, Any] = {"reset": True}
            else:
                try:
                    if float(arg) <= 0:
                        raise ValueError
                except ValueError:
                    await ctx.send(f"Use a dollar amount like `{ctx.prefix}aibudget 20`, or `{ctx.prefix}aibudget off`.")
                    return
                args = {"max_usd": arg}
            raw = await run_tool("set_usage_budget", args, guild=ctx.guild, requester=member, current_channel=ctx.channel)
            if '"ok":false' in raw.replace(" ", ""):
                await ctx.send(f"❌ Couldn't change the budget: {truncate(raw, 300)}")
                return
        budget, spent = await budget_status(ctx.guild.id)
        cap = f"of **${budget:.2f}** monthly budget" if budget else "(no budget — your OpenRouter credits are the limit)"
        await ctx.send(f"🤖 AI spend this month: **${spent:.2f}** {cap}")

    async def _run_ai(self, message: discord.Message, member: discord.Member, request: str) -> None:
        """Shared by `!ai` and the ping/reply trigger. Callers must already have passed the access gate."""
        guild = message.guild
        assert guild is not None
        blocked, budget, spent = await over_budget(guild.id)
        if blocked:
            prefix = getattr(self.bot, "prefix", "!")
            await self._reply(
                message,
                f"monthly AI budget reached (${spent:.2f} of ${budget:.2f}). Raise it with `{prefix}aibudget 20` "
                f"or remove it with `{prefix}aibudget off`. Everything else keeps running.",
            )
            return

        waiting = self._guild_queues.get(guild.id, 0)
        if waiting >= GUILD_QUEUE_MAX:
            await self._reply(message, "busy on a couple other things — give me a few seconds")
            return
        # Rate-limit after the queue check so a "busy" bounce doesn't use up someone's quota
        wait = ratelimit.check_and_record(guild.id, member.id)
        if wait > 0:
            await self._reply(message, f"easy there — I'm rate-limiting AI requests; try again in {ratelimit.describe_wait(wait)}")
            return

        lock = self._guild_lock(guild.id)
        if lock.locked():
            try:  # show it's queued instead of looking ignored
                await message.add_reaction("⏳")
            except discord.HTTPException:
                pass
        self._guild_queues[guild.id] = waiting + 1
        try:
            async with self._guild_lock(guild.id):
                result = await self._answer(message, member, request)
        finally:
            rem = self._guild_queues.get(guild.id, 1) - 1
            if rem <= 0:
                self._guild_queues.pop(guild.id, None)
            else:
                self._guild_queues[guild.id] = rem

        sent = await self._reply(message, result.text or pick_fail_reply())
        self._ai_msg_ids.extend(sm.id for sm in sent)
        try:
            for sm in sent:
                await self._db.a_add_message(
                    guild_id=guild.id,
                    channel_id=message.channel.id,
                    user_id=self.bot.user.id,
                    user_name="ZeroX",
                    role="assistant",
                    content=sm.content or "",
                    message_id=sm.id,
                )
        except Exception:
            log.exception("failed to store assistant message in db")

        if result.used_purge and sent:
            self._spawn(self._delete_later(sent, float(PURGE_REPLY_DELETE_SECONDS)), "zerox-purge-reply-cleanup")
        self._spawn(self._maybe_summarize(guild.id, message.channel.id), "zerox-summary")

    async def _answer(self, message: discord.Message, member: discord.Member, cleaned: str) -> ChatResult:
        guild = message.guild
        assert guild is not None and self.bot.user is not None
        bot_id = self.bot.user.id
        channel = message.channel
        tool_channel = channel if isinstance(channel, (discord.abc.GuildChannel, discord.Thread)) else None
        started = time.perf_counter()
        typing_task = asyncio.create_task(self._keep_typing(channel))
        try:
            openrouter = await self._ensure_openrouter()
            if openrouter is None or self._agent is None:
                return ChatResult("the AI isn't configured (no OPENROUTER_API_KEY)")
            model = await openrouter.model_for_guild(guild.id)
            plan = plan_for(model, self.config.max_input_tokens)
            personality = await self._db.a_get_setting(guild.id, "bot_personality")
            system_prompt = build_system_prompt(personality) if personality else self._system_prompt

            store = self._db.a_add_message(
                guild_id=guild.id,
                channel_id=channel.id,
                user_id=member.id,
                user_name=getattr(member, "display_name", None) or member.name,
                role="user",
                content=cleaned or message.content or "",
                message_id=message.id,
            )
            db_pack, starter, _ = await asyncio.gather(
                self._load_db_context(guild.id, channel.id, plan),
                forum_starter_context(message, bot_user_id=bot_id)
                if isinstance(channel, discord.Thread)
                else asyncio.sleep(0, result=None),
                store,
            )
            db_lines, db_ids, mem_lines, setting_lines, alias_lines, summary_line = db_pack
            history_lines = await collect_channel_history(
                channel,
                guild=guild,
                bot_user_id=bot_id,
                before=message,
                limit=plan.history_limit,
                max_chars=plan.line_chars,
                skip_ids=db_ids,
            )
            payload = build_user_payload(
                message=message,
                cleaned_content=cleaned,
                history_lines=history_lines,
                starter_context=starter,
                bot_user_id=bot_id,
                db_history_lines=db_lines,
                memory_lines=mem_lines,
                setting_lines=setting_lines,
                alias_lines=alias_lines,
                summary_line=summary_line,
                budget_tokens=plan.input_tokens - 6_000,  # leave room for system prompt + schemas
            )
            result = await asyncio.wait_for(
                self._agent.run(
                    system_prompt=system_prompt,
                    user_payload=payload,
                    user_text=cleaned,
                    guild=guild,
                    requester=member,
                    current_channel=tool_channel,
                    source_message=message,
                    model=model,
                    plan=plan,
                ),
                timeout=CHAT_DEADLINE_SECONDS,
            )
            log.info(
                "ai replied to %s in #%s (%.1fs, model=%s, tools=%s)",
                member.display_name,
                getattr(channel, "name", channel.id),
                time.perf_counter() - started,
                model,
                ",".join(result.tools_used) or "-",
            )
            return result
        except asyncio.TimeoutError:
            log.warning("chat deadline (%ss) hit", CHAT_DEADLINE_SECONDS)
            return ChatResult("that took too long and I stopped — some steps may have run; ask me what changed")
        except Exception as exc:
            log.exception("failed to generate reply")
            return ChatResult(
                f"⚠️ Something broke on my side while working on that ({describe_error(exc)}). "
                "Any steps before the error may already have run — ask me what changed."
            )
        finally:
            typing_task.cancel()

    async def _load_db_context(
        self, guild_id: int, channel_id: int, plan: ContextPlan
    ) -> tuple[list[str], set[int], list[str], list[str], list[str], Optional[str]]:
        memory = self._db
        summary_row = await memory.a_get_summary(guild_id, channel_id)
        summary_text = summary_row["summary"] if summary_row else None
        upto = float(summary_row["upto_created_at"]) if summary_row else 0.0

        conv, mems, settings, aliases = await asyncio.gather(
            # newest=True: the most RECENT unsummarized turns (the old query returned the oldest)
            memory.a_turns_after(guild_id, channel_id, after=upto, limit=plan.db_limit, newest=True),
            memory.a_list_memories(guild_id, limit=plan.memory_limit),
            memory.a_list_settings(guild_id),
            memory.a_list_aliases(guild_id),
        )
        lines, ids = [], set()
        for row in conv:
            who = "you" if row["role"] == "assistant" else (row["user_name"] or "admin")
            lines.append(f"{who}: {truncate(row['content'], plan.line_chars)}")
            if row.get("message_id"):
                ids.add(int(row["message_id"]))
        mem_lines = [truncate(f"#{m['id']} {m['content']}", plan.line_chars) for m in mems]
        alias_lines = [f"{a['name']} → {a['kind']}:{a['target_name'] or a['target_id']}" for a in aliases[:30]]
        return lines, ids, mem_lines, visible_setting_lines(settings), alias_lines, summary_text

    def _guild_lock(self, guild_id: int) -> asyncio.Lock:
        return self._guild_locks.setdefault(guild_id, asyncio.Lock())

    async def _reply(self, message: discord.Message, text: str) -> list[discord.Message]:
        sent: list[discord.Message] = []
        for i, chunk in enumerate(split_message(text)):
            try:
                if i == 0:
                    sent.append(await message.reply(chunk, mention_author=False, allowed_mentions=_SAFE_MENTIONS))
                else:
                    sent.append(await message.channel.send(chunk, allowed_mentions=_SAFE_MENTIONS))
            except discord.HTTPException:
                try:
                    sent.append(await message.channel.send(chunk, allowed_mentions=_SAFE_MENTIONS))
                except discord.HTTPException:
                    log.exception("failed to send reply chunk")
                    break
        return sent

    async def _keep_typing(self, channel: discord.abc.Messageable) -> None:
        """Discord typing indicators expire ~10s; refresh until cancelled."""
        try:
            while True:
                try:
                    await channel.trigger_typing()
                except (discord.HTTPException, AttributeError):
                    return
                await asyncio.sleep(TYPING_KEEPALIVE_SECONDS)
        except asyncio.CancelledError:
            return

    async def _delete_later(self, messages: list[discord.Message], delay: float) -> None:
        await asyncio.sleep(delay)
        for msg in messages:
            try:
                await msg.delete()
            except discord.HTTPException:
                continue

    async def _maybe_summarize(self, guild_id: int, channel_id: int) -> None:
        """Condense old turns into a rolling summary once a channel's history grows long."""
        key = (guild_id, channel_id)
        if key in self._summaries_running:
            return  # one summarizer per channel at a time (they used to race and double-bill)
        self._summaries_running.add(key)
        try:
            memory = self._db
            summary_row = await memory.a_get_summary(guild_id, channel_id)
            upto = float(summary_row["upto_created_at"]) if summary_row else 0.0
            if await memory.a_count_turns_after(guild_id, channel_id, upto) < SUMMARY_TRIGGER_TURNS:
                return
            unsummarized = await memory.a_turns_after(guild_id, channel_id, after=upto, limit=200)
            to_summarize = unsummarized[:-SUMMARY_KEEP_RECENT]
            if not to_summarize:
                return
            turns_text = "\n".join(
                f"{'ZeroX' if r['role'] == 'assistant' else (r.get('user_name') or 'admin')}: {truncate(r['content'], 500)}"
                for r in to_summarize
            )
            openrouter = await self._ensure_openrouter()
            if openrouter is None:
                return
            model = await openrouter.model_for_guild(guild_id)
            prev = f"Previous summary:\n{summary_row['summary']}\n\n" if summary_row else ""
            condensed = await openrouter.quick_complete(
                system="You summarize Discord staff conversations with a server-management bot. Be factual and brief.",
                user=(
                    f"{prev}Update the summary with these newer turns in at most 2 short paragraphs. "
                    "Keep decisions, configuration changes, ongoing tasks, and preferences:\n\n"
                    f"{turns_text}"
                ),
                model=model,
                guild_id=guild_id,
                max_tokens=SUMMARY_MAX_TOKENS,
                kind="rolling_summary",
            )
            if condensed:
                await memory.a_set_summary(guild_id, channel_id, condensed, float(to_summarize[-1]["created_at"]))
                log.info("rolling summary updated for %s/%s (%d turns)", guild_id, channel_id, len(to_summarize))
        except Exception:
            log.exception("background conversation summary failed")
        finally:
            self._summaries_running.discard(key)


def setup(bot: commands.Bot) -> None:
    bot.add_cog(AI(bot))
