"""One background loop for all timed work (no AI): reminders, temp bans/roles, giveaways,
scheduled tools, recurring posts, birthdays, stat counters, and database housekeeping.

Each job runs isolated: one failing job never stops the others or the loop.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Awaitable, Callable

import discord

from zeroai.core.config import REMINDER_POLL_SECONDS

log = logging.getLogger("zeroai.scheduler")

_STATS_EVERY = 600.0  # Discord: max 2 channel renames / 10 min
_PRUNE_EVERY = 86400.0
_MODELS_EVERY = 6 * 3600.0


async def _run_job(name: str, fn: Callable[[], Awaitable[int | Any]]) -> None:
    try:
        n = await fn()
        if isinstance(n, int) and n:
            log.info("%s: %d", name, n)
    except asyncio.CancelledError:
        raise
    except Exception:
        log.exception("scheduled job %s failed", name)


async def scheduler_loop(bot: Any) -> None:
    from zeroai.storage.db import db
    from zeroai.tools.automation.jobs import execute_due_jobs
    from zeroai.tools.automation.reminders import fire_due_reminders
    from zeroai.tools.channels.temp_voice import cleanup_empty_rooms
    from zeroai.tools.community.giveaways import fire_due_giveaways
    from zeroai.tools.community.scheduling import (
        fire_due_birthdays,
        fire_due_recurring,
    )
    from zeroai.tools.guild.stats_channels import refresh_stats_channels
    from zeroai.tools.moderation.temporary import fire_due_temp_actions

    await bot.wait_until_ready()
    log.info("scheduler started")
    last_stats = last_prune = last_models = float("-inf")

    while not bot.is_closed():
        await _run_job("reminders", lambda: fire_due_reminders(bot))
        await _run_job("temp actions", lambda: fire_due_temp_actions(bot))
        await _run_job("giveaways", lambda: fire_due_giveaways(bot))
        await _run_job("scheduled tools", lambda: execute_due_jobs(bot))
        await _run_job("recurring posts", lambda: fire_due_recurring(bot))
        await _run_job("birthdays", lambda: fire_due_birthdays(bot))

        now = time.monotonic()
        if now - last_stats >= _STATS_EVERY:
            last_stats = now
            await _run_job("stats channels", lambda: refresh_stats_channels(bot))
            await _run_job("temp voice cleanup", lambda: cleanup_empty_rooms(bot))
        if now - last_prune >= _PRUNE_EVERY:
            last_prune = now
            days = int(getattr(bot.config, "retention_days", 60) or 0)
            if days > 0:
                await _run_job("db prune", lambda: db.a_prune(conversations_days=days, actions_days=max(days, 90)))
        if now - last_models >= _MODELS_EVERY and getattr(bot, "_openrouter", None) is not None:
            last_models = now
            await _run_job("model list", bot._openrouter.ensure_models)

        await asyncio.sleep(REMINDER_POLL_SECONDS)


def start(bot: discord.Client) -> asyncio.Task[None]:
    return asyncio.create_task(scheduler_loop(bot), name="zeroai-scheduler")
