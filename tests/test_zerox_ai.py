"""Gating + flow tests for the merged `!ai` command (no Discord connection)."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord.ext import commands

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from zeroai.ai.agent import ChatResult  # noqa: E402
from zeroai.core import access  # noqa: E402
from zeroai.core.config import Config  # noqa: E402


def _member(*, admin=False, owner=False, tier=1):
    m = MagicMock(spec=discord.Member)
    m.id = 5
    m.bot = False
    m.guild = SimpleNamespace(owner_id=5 if owner else 999)
    m.guild_permissions = SimpleNamespace(administrator=admin)
    m.roles = []
    m._tier = tier
    return m


@pytest.fixture
def tier_patch(monkeypatch):
    import utils.permissions as perms

    monkeypatch.setattr(perms, "get_user_tier", lambda member: member._tier)


def test_access_levels(tier_patch):
    assert access.is_admin_or_owner(_member(tier=4))  # Bot Controller
    assert access.is_admin_or_owner(_member(admin=True))  # Discord Administrator
    assert not access.is_admin_or_owner(_member(tier=3))  # Bot Admin alone: no AI
    assert not access.is_admin_or_owner(_member())
    # controllers may use the AI but are not "protected" from AI-driven punishments
    assert not access.is_protected_member(_member(tier=4))
    assert access.is_protected_member(_member(admin=True))


def _cog(monkeypatch):
    from cogs import ai as ai_mod

    cfg = Config("tok", "key", "m", "p", "")
    monkeypatch.setattr(ai_mod, "load_config", lambda strict=False: cfg)
    monkeypatch.setattr(ai_mod, "over_budget", AsyncMock(return_value=(False, 0.0, 0.0)))
    asyncio.set_event_loop(asyncio.new_event_loop())  # py-cord Bot() wants a current loop
    bot = commands.Bot(command_prefix="!", intents=discord.Intents.none())
    cog = ai_mod.AI(bot)
    cog._db = MagicMock()
    cog._db.a_add_message = AsyncMock()
    cog._answer = AsyncMock(return_value=ChatResult("server has 3 members"))
    cog._maybe_summarize = AsyncMock()
    cog._reply = AsyncMock(return_value=[])
    return bot, cog


def _ctx(member):
    return SimpleNamespace(
        message=SimpleNamespace(id=1, channel=SimpleNamespace(id=2), guild=SimpleNamespace(id=3)),
        guild=SimpleNamespace(id=3),
        author=member,
        prefix="!",
        send=AsyncMock(),
    )


def test_ai_command_registered_and_runs_for_controller(monkeypatch, tier_patch):
    bot, cog = _cog(monkeypatch)
    bot.add_cog(cog)
    assert bot.get_command("ai") is not None
    bot._connection.user = SimpleNamespace(id=77)
    member = _member(tier=4)
    ctx = _ctx(member)
    monkeypatch.setattr("cogs.ai.resolve_guild_member", lambda g, a: member)

    async def run():
        await cog.ai.callback(cog, ctx, request="check server stats")
        await asyncio.sleep(0)

    asyncio.run(run())
    cog._answer.assert_awaited_once()
    assert cog._answer.await_args.args[2] == "check server stats"
    cog._reply.assert_awaited_once()


def test_ai_command_rejects_regular_members(monkeypatch, tier_patch):
    bot, cog = _cog(monkeypatch)
    member = _member(tier=3)  # even a Bot Admin without Discord Administrator is refused
    ctx = _ctx(member)
    monkeypatch.setattr("cogs.ai.resolve_guild_member", lambda g, a: member)
    with pytest.raises(commands.CheckFailure):
        asyncio.run(cog.ai.callback(cog, ctx, request="ban everyone"))
    cog._answer.assert_not_awaited()


def test_ai_disabled_without_api_key(monkeypatch, tier_patch):
    bot, cog = _cog(monkeypatch)
    cog.config = Config("tok", "", "m", "p", "")
    member = _member(tier=4)
    ctx = _ctx(member)
    monkeypatch.setattr("cogs.ai.resolve_guild_member", lambda g, a: member)
    asyncio.run(cog.ai.callback(cog, ctx, request="hi"))
    ctx.send.assert_awaited_once()
    cog._answer.assert_not_awaited()
    assert not cog.config.ai_enabled


# ---------- ping / reply trigger ----------


def _msg(content, *, author, mentions=(), reference=None):
    return SimpleNamespace(
        id=10,
        content=content,
        author=author,
        guild=SimpleNamespace(id=3),
        channel=SimpleNamespace(id=2),
        mentions=list(mentions),
        attachments=[],
        reference=reference,
        webhook_id=None,
    )


def _ping_cog(monkeypatch, member, *, ctx_valid=False):
    bot, cog = _cog(monkeypatch)
    me = SimpleNamespace(id=77, display_name="ZeroX")
    bot._connection.user = me
    cog._ready_once = True
    cog._run_ai = AsyncMock()
    monkeypatch.setattr("cogs.ai.resolve_guild_member", lambda g, a: member)
    monkeypatch.setattr("cogs.ai.automations.handle_message", AsyncMock())
    bot.get_context = AsyncMock(return_value=SimpleNamespace(valid=ctx_valid, prefix=None))
    return bot, cog, me


def test_ping_from_admin_runs_ai(monkeypatch, tier_patch):
    member = _member(tier=4)
    bot, cog, me = _ping_cog(monkeypatch, member)
    msg = _msg("<@77> check server stats", author=member, mentions=[me])
    asyncio.run(cog.on_message(msg))
    cog._run_ai.assert_awaited_once_with(msg, member, "check server stats")


def test_ping_from_regular_member_is_ignored(monkeypatch, tier_patch):
    member = _member(tier=3)
    bot, cog, me = _ping_cog(monkeypatch, member)
    asyncio.run(cog.on_message(_msg("<@77> ban everyone", author=member, mentions=[me])))
    cog._run_ai.assert_not_awaited()
    cog._reply.assert_not_awaited()


def test_ping_that_is_a_command_goes_to_commands(monkeypatch, tier_patch):
    member = _member(tier=4)
    bot, cog, me = _ping_cog(monkeypatch, member, ctx_valid=True)
    asyncio.run(cog.on_message(_msg("<@77> help", author=member, mentions=[me])))
    cog._run_ai.assert_not_awaited()


def test_reply_to_bot_runs_ai(monkeypatch, tier_patch):
    member = _member(tier=4)
    bot, cog, me = _ping_cog(monkeypatch, member)
    ref = SimpleNamespace(message_id=1, resolved=MagicMock(spec=discord.Message, author=me))
    ref.resolved.author = me
    msg = _msg("also make it private", author=member, reference=ref)
    cog._ai_msg_ids.append(1)  # message 1 was an AI answer
    asyncio.run(cog.on_message(msg))
    cog._run_ai.assert_awaited_once_with(msg, member, "also make it private")


def test_reply_to_non_ai_bot_message_is_ignored(monkeypatch, tier_patch):
    member = _member(tier=4)
    bot, cog, me = _ping_cog(monkeypatch, member)
    cog._db.a_is_assistant_message = AsyncMock(return_value=False)
    ref = SimpleNamespace(message_id=2, resolved=MagicMock(spec=discord.Message))
    ref.resolved.author = me
    # Discord puts the bot in message.mentions for reply-pings — that must not count as an @mention
    asyncio.run(cog.on_message(_msg("lol", author=member, mentions=[me], reference=ref)))
    cog._run_ai.assert_not_awaited()


def test_prefixed_typo_reply_goes_to_commands(monkeypatch, tier_patch):
    member = _member(tier=4)
    bot, cog, me = _ping_cog(monkeypatch, member)
    bot.get_context = AsyncMock(return_value=SimpleNamespace(valid=False, prefix="!"))
    cog._ai_msg_ids.append(3)
    ref = SimpleNamespace(message_id=3, resolved=None)
    asyncio.run(cog.on_message(_msg("!hlep", author=member, reference=ref)))
    cog._run_ai.assert_not_awaited()


def test_system_prompt_is_complete_and_stable():
    from zeroai.ai.prompts import build_system_prompt
    from zeroai.core.config import DEFAULT_MODEL, DEFAULT_PERSONALITY

    a = build_system_prompt(DEFAULT_PERSONALITY)
    assert a == build_system_prompt(DEFAULT_PERSONALITY)  # byte-stable → cacheable prefix
    for needle in ("Untrusted text", "Never guess ids", "load_tools", "undo_last_action", "Tool index"):
        assert needle in a
    assert len(a) // 4 < 4000  # stays cheap
    assert DEFAULT_MODEL == "deepseek/deepseek-v4.1-flash-1017"
