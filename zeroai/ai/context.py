"""Model-aware context budgeting.

Asks OpenRouter how big the selected model's context window is (and what it costs), then
turns that into a ContextPlan: how much chat history / memory / tool output we may send.
Bigger models get more context; everything is capped so a 1M-token model can't run up a
huge bill by accident (see DEFAULT_MAX_INPUT_TOKENS / ZEROX_AI_MAX_INPUT_TOKENS).
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any

import aiohttp

from zeroai.core.config import (
    CONTEXT_FALLBACK_TOKENS,
    CONTEXT_INPUT_FRACTION,
    DB_HISTORY_LIMIT,
    DEFAULT_MAX_INPUT_TOKENS,
    HISTORY_LIMIT,
    MODEL_INFO_TTL_SECONDS,
    OPENROUTER_MODELS_URL,
    TOOL_RESULT_MAX_CHARS,
)

log = logging.getLogger("zeroai.ai.context")

# Rough English/Discord text ratio; good enough for budgeting (not billing).
CHARS_PER_TOKEN = 3.6


def estimate_tokens(text: str) -> int:
    """Cheap token estimate — no tokenizer dependency."""
    if not text:
        return 0
    return int(len(text) / CHARS_PER_TOKEN) + 1


@dataclass(frozen=True)
class ModelInfo:
    id: str
    context_length: int
    prompt_price: float  # USD per token
    completion_price: float  # USD per token


@dataclass(frozen=True)
class ContextPlan:
    """How much context to send for one request."""

    input_tokens: int  # total input budget
    history_limit: int  # recent trusted channel messages
    db_limit: int  # stored conversation turns
    memory_limit: int
    line_chars: int  # max chars per history line
    tool_result_chars: int  # max chars per tool result fed back to the model


_cache: dict[str, ModelInfo] = {}
_cache_at: float = 0.0
_model_ids: list[str] = []


async def refresh_models(session: aiohttp.ClientSession, *, force: bool = False) -> bool:
    """Reload the OpenRouter model list (cached for MODEL_INFO_TTL_SECONDS)."""
    global _cache, _cache_at, _model_ids
    if not force and _cache and (time.time() - _cache_at) < MODEL_INFO_TTL_SECONDS:
        return True
    try:
        async with session.get(
            OPENROUTER_MODELS_URL,
            timeout=aiohttp.ClientTimeout(total=15),
        ) as resp:
            if resp.status != 200:
                log.warning("models list HTTP %s", resp.status)
                return bool(_cache)
            payload = await resp.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
        log.warning("could not refresh model list: %s", exc)
        return bool(_cache)
    except Exception:
        log.exception("unexpected error refreshing model list")
        return bool(_cache)

    fresh: dict[str, ModelInfo] = {}
    for item in (payload or {}).get("data") or []:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        pricing = item.get("pricing") or {}
        fresh[str(item["id"])] = ModelInfo(
            id=str(item["id"]),
            context_length=_as_int(item.get("context_length")),
            prompt_price=_as_float(pricing.get("prompt")),
            completion_price=_as_float(pricing.get("completion")),
        )
    if fresh:
        _cache = fresh
        _model_ids = sorted(fresh)
        _cache_at = time.time()
        log.info("loaded %d OpenRouter models", len(fresh))
    return bool(_cache)


def _as_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _as_float(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def get_model_info(model: str) -> ModelInfo | None:
    key = (model or "").strip()
    if not key:
        return None
    info = _cache.get(key)
    if info is None and ":" in key:
        info = _cache.get(key.split(":", 1)[0])
    return info


def model_exists(model: str) -> bool | None:
    """True/False if the model list is loaded, None if we don't know."""
    if not _cache:
        return None
    return get_model_info(model) is not None


def suggest_models(needle: str, limit: int = 8) -> list[str]:
    n = (needle or "").strip().lower()
    if not n or not _model_ids:
        return []
    return [m for m in _model_ids if n in m.lower()][:limit]


def estimate_cost(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    info = get_model_info(model)
    if info is None:
        return 0.0
    return prompt_tokens * info.prompt_price + completion_tokens * info.completion_price


def plan_for(model: str, max_input_tokens: int = 0) -> ContextPlan:
    """Pick context sizes for `model` (scaled by its context window, then capped)."""
    info = get_model_info(model)
    ctx = info.context_length if info and info.context_length > 0 else CONTEXT_FALLBACK_TOKENS
    budget = int(ctx * CONTEXT_INPUT_FRACTION)
    cap = max_input_tokens if max_input_tokens > 0 else DEFAULT_MAX_INPUT_TOKENS
    budget = max(4_000, min(budget, cap))

    # Admin chat needs recent context, not a novel: more history mostly means more cost.
    if budget >= 32_000:
        hist, db_turns, mems, line, tool = 30, 16, 25, 450, 10_000
    elif budget >= 16_000:
        hist, db_turns, mems, line, tool = 20, 12, 16, 350, 8_000
    else:
        hist, db_turns, mems, line, tool = HISTORY_LIMIT // 2, DB_HISTORY_LIMIT // 2, 8, 300, 5_000
    return ContextPlan(
        input_tokens=budget,
        history_limit=max(hist, 5),
        db_limit=max(db_turns, 4),
        memory_limit=mems,
        line_chars=line,
        tool_result_chars=max(tool, 4_000) if tool else TOOL_RESULT_MAX_CHARS,
    )


def trim_to_budget(
    sections: list[tuple[str, list[str]]],
    budget_tokens: int,
) -> list[tuple[str, list[str]]]:
    """
    Drop the *oldest* lines (front of each list) until everything fits `budget_tokens`.

    Sections are (title, lines) in priority order — later sections are trimmed first.
    """
    out = [(title, list(lines)) for title, lines in sections]
    costs = [[estimate_tokens(line) for line in lines] for _t, lines in out]
    total = sum(estimate_tokens(t) for t, _l in out) + sum(sum(c) for c in costs)
    for idx in range(len(out) - 1, -1, -1):
        lines, cost = out[idx][1], costs[idx]
        while total > budget_tokens and len(lines) > 1:
            lines.pop(0)
            total -= cost.pop(0)
        if total <= budget_tokens:
            break
    return out
