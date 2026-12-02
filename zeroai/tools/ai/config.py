"""Tools for AI model configuration, usage reports, and budget management."""

from __future__ import annotations

import logging
import time
from typing import Any

import discord

from zeroai.ai.context import get_model_info, model_exists, plan_for, suggest_models
from zeroai.core.runtime import get_bot
from zeroai.storage.db import db
from zeroai.tools.common import result_json
from zeroai.tools.perms import refuse

log = logging.getLogger("zeroai.tools.ai.config")


async def get_ai_config(
    guild: discord.Guild,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Show the currently active AI model, context window, pricing, and guild usage."""
    if requester is None:
        return refuse("internal: missing requester")

    bot = get_bot()
    client = getattr(bot, "_openrouter", None) if bot else None
    active_model = (
        await client.model_for_guild(guild.id)
        if client
        else (await db.a_get_setting(guild.id, "ai_model")) or "default"
    )
    custom_personality = await db.a_get_setting(guild.id, "bot_personality")
    budget = await db.a_get_setting(guild.id, "monthly_budget_usd")

    info = get_model_info(active_model)
    plan = plan_for(active_model, getattr(getattr(bot, "config", None), "max_input_tokens", 0) or 0)
    usage = await db.a_usage_summary(guild.id, since=time.time() - 30 * 86400)
    totals = usage.get("totals", {})

    return result_json(
        True,
        action="get_ai_config",
        guild=guild.name,
        active_model=active_model,
        has_custom_personality=bool(custom_personality),
        monthly_budget_usd=float(budget) if budget else None,
        model_context_length=info.context_length if info else "unknown",
        input_token_budget=plan.input_tokens,
        pricing={
            "prompt_per_million": round(info.prompt_price * 1_000_000, 4) if info else None,
            "completion_per_million": round(info.completion_price * 1_000_000, 4) if info else None,
        }
        if info
        else "unknown",
        past_30d_usage={
            "total_calls": totals.get("calls", 0),
            "prompt_tokens": totals.get("prompt_tokens", 0),
            "completion_tokens": totals.get("completion_tokens", 0),
            "cached_tokens": totals.get("cached_tokens", 0),
            "total_cost_usd": round(float(totals.get("cost") or 0.0), 4),
        },
    )


async def set_model(
    guild: discord.Guild,
    model: str | None = None,
    reset: bool | str | None = False,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Set the AI model for this server, or reset to default."""
    if requester is None:
        return refuse("internal: missing requester")

    is_reset = str(reset).strip().lower() in {"1", "true", "yes", "y", "on"}
    if is_reset or not model or model.strip().lower() in {"default", "reset", "none"}:
        await db.a_delete_setting(guild.id, "ai_model")
        bot = get_bot()
        default_model = bot.config.openrouter_model if bot else "default"
        return result_json(
            True,
            action="set_model",
            status="reset_to_default",
            active_model=default_model,
        )

    clean_model = model.strip()
    # Check if the model exists in the OpenRouter models catalog if available
    exists = model_exists(clean_model)
    suggestions: list[str] = []
    if exists is False:
        suggestions = suggest_models(clean_model, limit=5)
        if not suggestions:
            # Try matching part after slash
            short = clean_model.split("/")[-1]
            suggestions = suggest_models(short, limit=5)
        # Saving an unknown id would make every later request in this server fail
        return refuse(
            f"{clean_model!r} isn't an OpenRouter model id"
            + (f" — did you mean: {', '.join(suggestions)}?" if suggestions else "")
        )

    await db.a_set_setting(guild.id, "ai_model", clean_model, updated_by=requester.id)
    info = get_model_info(clean_model)
    bot = get_bot()
    plan = plan_for(clean_model, getattr(getattr(bot, "config", None), "max_input_tokens", 0) or 0)

    payload: dict[str, Any] = {
        "action": "set_model",
        "guild": guild.name,
        "model": clean_model,
        "input_budget_tokens": plan.input_tokens,
    }
    if info:
        payload["context_length"] = info.context_length
        payload["pricing_prompt_m"] = round(info.prompt_price * 1_000_000, 4)
        payload["pricing_completion_m"] = round(info.completion_price * 1_000_000, 4)

    return result_json(True, **payload)


async def set_personality(
    guild: discord.Guild,
    personality: str | None = None,
    reset: bool | str | None = False,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Set custom AI instructions / tone for this server, or reset to default."""
    if requester is None:
        return refuse("internal: missing requester")

    is_reset = str(reset).strip().lower() in {"1", "true", "yes", "y", "on"}
    if is_reset or not personality or personality.strip().lower() in {"default", "reset", "none"}:
        await db.a_delete_setting(guild.id, "bot_personality")
        return result_json(True, action="set_personality", status="reset_to_default")

    text = personality.strip()[:2000]
    await db.a_set_setting(guild.id, "bot_personality", text, updated_by=requester.id)
    return result_json(
        True,
        action="set_personality",
        guild=guild.name,
        preview=text[:200] + ("..." if len(text) > 200 else ""),
    )


async def usage_report(
    guild: discord.Guild,
    days: int | str | None = 30,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Summary of token consumption and estimated cost for this server."""
    if requester is None:
        return refuse("internal: missing requester")

    try:
        num_days = max(1, min(int(days or 30), 365))
    except (TypeError, ValueError):
        num_days = 30

    since = time.time() - (num_days * 86400)
    data = await db.a_usage_summary(guild.id, since=since)
    totals = data.get("totals", {})
    by_model = data.get("by_model", [])
    budget_raw = await db.a_get_setting(guild.id, "monthly_budget_usd")
    budget = float(budget_raw) if budget_raw else None

    tot_cost = float(totals.get("cost") or 0.0)
    budget_status = None
    if budget is not None:
        pct = (tot_cost / budget) * 100 if budget > 0 else 0
        budget_status = {
            "budget_usd": budget,
            "used_usd": round(tot_cost, 4),
            "percent_used": round(pct, 1),
            "exceeded": tot_cost >= budget,
        }

    return result_json(
        True,
        action="usage_report",
        guild=guild.name,
        period_days=num_days,
        totals={
            "requests": totals.get("calls", 0),
            "prompt_tokens": totals.get("prompt_tokens", 0),
            "completion_tokens": totals.get("completion_tokens", 0),
            "cached_tokens": totals.get("cached_tokens", 0),
            "total_tokens": (totals.get("prompt_tokens", 0) or 0) + (totals.get("completion_tokens", 0) or 0),
            "cost_usd": round(tot_cost, 4),
        },
        models_breakdown=[
            {
                "model": r["model"],
                "calls": r["calls"],
                "prompt_tokens": r["prompt_tokens"],
                "completion_tokens": r["completion_tokens"],
                "cost_usd": round(float(r["cost"] or 0.0), 4),
            }
            for r in by_model
        ],
        budget=budget_status,
    )


async def set_usage_budget(
    guild: discord.Guild,
    max_usd: float | int | str | None = None,
    reset: bool | str | None = False,
    *,
    requester: discord.Member | None = None,
    **_: Any,
) -> str:
    """Set a monthly dollar budget limit alert for this server, or remove it."""
    if requester is None:
        return refuse("internal: missing requester")

    is_reset = str(reset).strip().lower() in {"1", "true", "yes", "y", "on"}
    if is_reset or max_usd is None or str(max_usd).strip().lower() in {"0", "none", "reset"}:
        await db.a_delete_setting(guild.id, "monthly_budget_usd")
        return result_json(True, action="set_usage_budget", status="removed")

    try:
        val = float(max_usd)
        if val <= 0:
            return refuse("budget must be a positive dollar amount")
    except (TypeError, ValueError):
        return refuse("max_usd must be a number (e.g. 5.00)")

    await db.a_set_setting(guild.id, "monthly_budget_usd", str(round(val, 2)), updated_by=requester.id)
    return result_json(
        True,
        action="set_usage_budget",
        guild=guild.name,
        monthly_budget_usd=round(val, 2),
    )
