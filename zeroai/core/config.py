"""Load and validate ZeroX configuration from environment variables."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

# Repo root (the folder with bot.py, .env, zeroai.db) — zeroai/core/config.py → ../..
PROJECT_ROOT = Path(__file__).resolve().parents[2]

# Placeholder tokens that mean the user hasn't filled in .env yet.
_PLACEHOLDERS = frozenset(
    {
        "your_discord_bot_token_here",
        "your_openrouter_api_key_here",
        "changeme",
        "replace_me",
        "xxx",
        "todo",
    }
)

DEFAULT_MODEL = "deepseek/deepseek-v4.1-flash-1017"
DEFAULT_PERSONALITY = (
    "You're ZeroX, the Discord server manager. Sound like a sharp, relaxed staff member: short, direct, "
    "a little warm, never preachy, no filler."
)
OPENROUTER_API_BASE = "https://openrouter.ai/api/v1"
OPENROUTER_URL = OPENROUTER_API_BASE + "/chat/completions"
OPENROUTER_MODELS_URL = OPENROUTER_API_BASE + "/models"
# Default media models (override in .env with OPENROUTER_IMAGE_MODEL / OPENROUTER_VIDEO_MODEL,
# or per server with set_setting image_model=… / video_model=…)
DEFAULT_IMAGE_MODEL = "microsoft/mai-image-2.7-flash"  # ~$0.01/image, AA text-to-image Elo ~1160 (Nov 2026)
DEFAULT_VIDEO_MODEL = "google/gemini-omni-1.2-flash"  # ~$0.07/s at 720p WITH audio, 3-15 s clips, top of the T2V arena
OPENROUTER_REFERER = "https://github.com/easybotdc/mimicbot"
OPENROUTER_TITLE = "ZeroX"
# How long to cache the OpenRouter /models list (context lengths, pricing)
MODEL_INFO_TTL_SECONDS = 6 * 3600
# Used when the model's context length can't be looked up
CONTEXT_FALLBACK_TOKENS = 128_000
# Never fill more than this many input tokens per request, even on a 1M-context model.
# Admin chat rarely needs more; bigger prompts mostly just cost more. Override with
# ZEROX_AI_MAX_INPUT_TOKENS.
DEFAULT_MAX_INPUT_TOKENS = 48_000
# Share of the model's context window ZeroX may use for input
CONTEXT_INPUT_FRACTION = 0.5

# Discord message hard limit
DISCORD_MAX_CHARS = 2000

# Tool-calling loop cap (includes load_tools rounds)
MAX_TOOL_ROUNDS = 8
# After load_tools, still give the model a chance to actually call those tools
MAX_LOADER_STREAK = 3

# OpenRouter HTTP attempts (429 / 5xx / network). Timeouts are not retried.
OPENROUTER_MAX_RETRIES = 3
OPENROUTER_RETRY_BASE = 1.0
OPENROUTER_TIMEOUT_SECONDS = 60
# Whole mention (all tool rounds) — releases the guild lock so it can't sit in typing forever
CHAT_DEADLINE_SECONDS = 210
# Output caps. Replies are short chat lines; tool rounds rarely need more than ~1.5k tokens
# (slash-command code is the exception, which is why this isn't lower).
OPENROUTER_MAX_TOKENS = 6000
# One retry with this much room when a round gets cut off (big slash-command code, long pages)
OPENROUTER_LONG_MAX_TOKENS = 16000
OPENROUTER_SUMMARY_MAX_TOKENS = 800
# Baseline per-tool-result cap; context.py scales it a little for big-context models
TOOL_RESULT_MAX_CHARS = 8_000
# Default per-tool timeout (slow tools override this in tools/registry/dispatch.py)
TOOL_TIMEOUT_SECONDS = 25

# Rolling conversation summaries (cheap background call that compresses old turns)
SUMMARY_TRIGGER_TURNS = 30
SUMMARY_KEEP_RECENT = 12
SUMMARY_MAX_TOKENS = 600

# Monthly AI spend cap per server in USD when the admins haven't set one: none (0 = unlimited) —
# your OpenRouter credit balance is the limit. Admins can still ask the AI to set one
# ("set the AI budget to $20"), or set ZEROX_AI_DEFAULT_BUDGET_USD for a default.
try:
    DEFAULT_MONTHLY_BUDGET_USD = max(0.0, float(os.getenv("ZEROX_AI_DEFAULT_BUDGET_USD") or 0.0))
except ValueError:
    DEFAULT_MONTHLY_BUDGET_USD = 0.0

# Hard ceiling on prompt tokens one request may consume across all its tool rounds
# (each round re-sends the conversation). Past it the agent wraps up instead of looping on.
MAX_TURN_INPUT_TOKENS = int(os.getenv("ZEROX_AI_MAX_TURN_INPUT_TOKENS") or 400_000)

# Requests that may wait behind a running one in the same server before we say "busy"
GUILD_QUEUE_MAX = 3

# Trusted channel messages to include as context (scaled by context.py)
HISTORY_LIMIT = 20
# Stored admin/bot turns to load from SQLite into context (scaled by context.py)
DB_HISTORY_LIMIT = 12

# Soft pause between many sequential Discord edits (seconds)
OVERWRITE_RATE_DELAY = 0.12

# Max messages purge_messages may delete in one call
PURGE_MAX = 500

# Background scheduler poll interval
REMINDER_POLL_SECONDS = 15

# How long to keep typing alive during long tool loops
TYPING_KEEPALIVE_SECONDS = 8

# After a purge, delete ZeroX's confirmation reply after this many seconds
PURGE_REPLY_DELETE_SECONDS = 5

# SQLite path (relative to cwd or absolute). Empty = <project>/zeroai.db
DEFAULT_DB_PATH = ""


@dataclass(frozen=True)
class Config:
    """Runtime configuration loaded from the environment."""

    discord_token: str
    openrouter_api_key: str
    openrouter_model: str
    bot_personality: str
    db_path: str
    # Optional OpenRouter model tried if the primary is down
    fallback_model: str = ""
    # Optional OpenRouter provider sort: price | throughput | latency (blank = default routing)
    provider_sort: str = ""
    # Max input tokens per request (0 = auto from the model's context window, capped)
    max_input_tokens: int = 0
    # Reasoning effort for thinking models: low | medium | high ("" = provider default)
    reasoning_effort: str = ""
    # Days of chat history / audit log kept in SQLite (0 = keep forever)
    retention_days: int = 60
    # Media generation models (any OpenRouter image / video model id)
    image_model: str = DEFAULT_IMAGE_MODEL
    video_model: str = DEFAULT_VIDEO_MODEL

    @property
    def ai_enabled(self) -> bool:
        return bool(self.openrouter_api_key)


def _looks_like_placeholder(value: str) -> bool:
    lowered = value.strip().lower()
    if not lowered:
        return True
    if lowered in _PLACEHOLDERS:
        return True
    # Common copy-paste placeholders
    return "your_" in lowered and "_here" in lowered


def _int_env(name: str, default: int, *, minimum: int = 0) -> int:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return max(minimum, int(raw))
    except ValueError:
        print(f"ZeroX warning: {name}={raw!r} is not an integer — using {default}", file=sys.stderr)
        return default


def load_config(*, strict: bool = True) -> Config:
    """
    Load `.env`, validate required keys, and return a Config.

    strict=True: exits the process if required values are missing or placeholders.
    strict=False (ZeroX): never exits; a missing OpenRouter key just leaves `ai_enabled` False
    so the moderation/utility commands keep working without the AI.
    """
    load_dotenv(PROJECT_ROOT / ".env")
    load_dotenv()  # also allow cwd overrides

    discord_token = (os.getenv("DISCORD_TOKEN") or "").strip()
    openrouter_api_key = (os.getenv("OPENROUTER_API_KEY") or "").strip()
    openrouter_model = (os.getenv("OPENROUTER_MODEL") or DEFAULT_MODEL).strip() or DEFAULT_MODEL
    bot_personality = (os.getenv("BOT_PERSONALITY") or DEFAULT_PERSONALITY).strip()
    db_path = (os.getenv("ZEROX_AI_DB") or DEFAULT_DB_PATH or "").strip()
    if db_path and not Path(db_path).is_absolute():
        # Relative paths are relative to the project, not whatever directory you launched from
        db_path = str(PROJECT_ROOT / db_path)

    problems: list[str] = []
    if not strict:
        if _looks_like_placeholder(openrouter_api_key):
            openrouter_api_key = ""
        discord_token = "" if _looks_like_placeholder(discord_token) else discord_token
    for name, value in (("DISCORD_TOKEN", discord_token), ("OPENROUTER_API_KEY", openrouter_api_key)):
        if not strict:
            break
        if not value:
            problems.append(f"{name} is missing")
        elif _looks_like_placeholder(value):
            problems.append(f"{name} is still the placeholder value")
    if problems:
        print(
            "ZeroX can't start: "
            + "; ".join(problems)
            + "\nEdit the `.env` file in the project root (copy .env.example) and fill in real values.",
            file=sys.stderr,
        )
        sys.exit(1)

    fallback_model = (os.getenv("OPENROUTER_FALLBACK_MODEL") or "").strip()
    provider_sort = (os.getenv("OPENROUTER_PROVIDER_SORT") or "").strip().lower()
    if provider_sort not in {"", "price", "throughput", "latency"}:
        print(
            f"ZeroX warning: OPENROUTER_PROVIDER_SORT={provider_sort!r} ignored (use price, throughput or latency)",
            file=sys.stderr,
        )
        provider_sort = ""
    effort = (os.getenv("OPENROUTER_REASONING_EFFORT") or "").strip().lower()
    if effort not in {"", "auto", "low", "medium", "high"}:
        print(f"ZeroX warning: OPENROUTER_REASONING_EFFORT={effort!r} ignored (auto/low/medium/high)", file=sys.stderr)
        effort = ""

    return Config(
        discord_token=discord_token,
        openrouter_api_key=openrouter_api_key,
        openrouter_model=openrouter_model,
        bot_personality=bot_personality,
        db_path=db_path,
        fallback_model=fallback_model,
        provider_sort=provider_sort,
        # Old README name MAX_INPUT_TOKENS still works
        max_input_tokens=_int_env("ZEROX_AI_MAX_INPUT_TOKENS", _int_env("MAX_INPUT_TOKENS", 0)),
        reasoning_effort=effort,
        retention_days=_int_env("ZEROX_AI_RETENTION_DAYS", 60),
        image_model=(os.getenv("OPENROUTER_IMAGE_MODEL") or "").strip() or DEFAULT_IMAGE_MODEL,
        video_model=(os.getenv("OPENROUTER_VIDEO_MODEL") or "").strip() or DEFAULT_VIDEO_MODEL,
    )
