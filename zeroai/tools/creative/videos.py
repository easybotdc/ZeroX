"""AI video generation via OpenRouter's async video API (/api/v1/videos), posted as an .mp4.

Model: OPENROUTER_VIDEO_MODEL in .env (default google/gemini-omni-1.2-flash), or per server with
`set_setting video_model=<id>`. Duration / resolution / aspect ratio are snapped to what the model
supports (from /api/v1/videos/models).

Cost guards: per-clip length cap (`video_max_seconds`, default 10), a daily per-server limit
(`video_daily_limit`, default 10), and the monthly AI budget.
"""

from __future__ import annotations

import asyncio
import io
import logging
import time
from datetime import datetime, timezone
from typing import Any

import discord

from zeroai.ai.budget import over_budget
from zeroai.core.config import DEFAULT_VIDEO_MODEL
from zeroai.core.runtime import get_bot
from zeroai.storage.db import db
from zeroai.tools.common import messageable, parse_bool, result_json, spawn_background
from zeroai.tools.perms import refuse

log = logging.getLogger("zeroai.tools.videos")

_POLL_EVERY = 10
_MAX_WAIT = 20 * 60
_USAGE_KEY = "_video_usage"
_running: dict[int, int] = {}  # guild -> jobs in flight
_MAX_PARALLEL = 2


def _client() -> Any:
    return getattr(get_bot(), "_openrouter", None)


def _nearest(value: int, options: list[Any]) -> int:
    nums = sorted(int(o) for o in options if str(o).isdigit())
    return min(nums, key=lambda o: (abs(o - value), o)) if nums else value


def _env_model() -> str:
    cfg = getattr(get_bot(), "config", None)
    return (getattr(cfg, "video_model", "") or "").strip() or DEFAULT_VIDEO_MODEL


def _res_value(r: str) -> int:
    digits = "".join(ch for ch in str(r) if ch.isdigit())
    if not digits:
        return 0
    n = int(digits)
    return n * 1000 if str(r).lower().endswith("k") else n  # "2k" ≈ 2000 rows


def _nearest_resolution(want: str, options: list[str]) -> str:
    target = _res_value(want) or 720
    return min(options, key=lambda o: (abs(_res_value(o) - target), -_res_value(o)))


def _spec(models: list[dict[str, Any]], model_id: str) -> dict[str, Any] | None:
    return next((m for m in models if str(m.get("id")) == model_id), None)


async def _int_setting(guild_id: int, key: str, default: int, lo: int, hi: int) -> int:
    raw = await db.a_get_setting(guild_id, key)
    try:
        return max(lo, min(int(raw), hi)) if raw else default
    except (TypeError, ValueError):
        return default


async def _today_count(guild_id: int) -> tuple[str, int]:
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    usage = await db.a_get_json_setting(guild_id, _USAGE_KEY, {}) or {}
    return today, int(usage.get(today, 0))


async def _bump_today(guild_id: int) -> None:
    today, n = await _today_count(guild_id)
    await db.a_set_json_setting(guild_id, _USAGE_KEY, {today: n + 1})


async def generate_video(
    guild: discord.Guild,
    prompt: str | None = None,
    duration: int | str | None = None,
    aspect_ratio: str | None = "16:9",
    resolution: str | None = "720p",
    audio: bool | str | None = True,
    model: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: Any = None,
    **_: Any,
) -> str:
    """Generate a short AI video from a text prompt and post it here as .mp4 (runs in the background)."""
    if requester is None:
        return refuse("internal: missing requester")
    text = (prompt or "").strip()
    if not text:
        return refuse("describe the video in prompt (scene, action, camera, style, sound)")
    if messageable(current_channel) is None:
        return refuse("run this in a text channel (the video is posted there)")
    client = _client()
    if client is None:
        return refuse("AI client not available yet")
    if _running.get(guild.id, 0) >= _MAX_PARALLEL:
        return refuse("already rendering videos for this server — wait for them to finish")
    blocked, budget, spent = await over_budget(guild.id)
    if blocked:
        return refuse(f"monthly AI budget reached (${spent:.2f} of ${budget:.2f})")
    daily = await _int_setting(guild.id, "video_daily_limit", 10, 0, 500)
    _today, used = await _today_count(guild.id)
    if used >= daily:
        return refuse(f"daily video limit reached ({daily}) — raise it with set_setting video_daily_limit=…")

    max_secs = await _int_setting(guild.id, "video_max_seconds", 10, 2, 30)
    try:
        secs = int(str(duration).rstrip("s")) if duration not in (None, "") else 8
    except ValueError:
        return refuse("duration must be seconds, e.g. 6")
    secs = max(2, min(secs, max_secs))

    chosen = (model or "").strip() or (await db.a_get_setting(guild.id, "video_model") or "").strip() or _env_model()

    # Snap settings to what the model actually supports (unsupported values are a 400)
    spec = _spec(await client.video_models(), chosen)
    if spec is None and await client.video_models():
        return refuse(f"{chosen!r} isn't an OpenRouter video model (see list_video_models)")
    ratio = (aspect_ratio or "16:9").strip()
    res = (resolution or "720p").strip().lower()
    if spec:
        durs = spec.get("supported_durations") or []
        if durs:
            secs = _nearest(secs, durs)
        ratios = [str(r) for r in spec.get("supported_aspect_ratios") or []]
        if ratios and ratio not in ratios:
            ratio = ratios[0]
        resolutions = [str(r).lower() for r in spec.get("supported_resolutions") or []]
        if resolutions and res not in resolutions:
            res = _nearest_resolution(res, resolutions)

    body: dict[str, Any] = {"model": chosen, "prompt": text[:4000], "duration": secs, "aspect_ratio": ratio, "resolution": res}
    if parse_bool(audio, True) is False:
        body["generate_audio"] = False
    else:
        body["generate_audio"] = True

    job, err = await client.submit_video(body)
    if err or job is None:
        return refuse(f"video request rejected: {err}")
    await _bump_today(guild.id)
    _running[guild.id] = _running.get(guild.id, 0) + 1
    spawn_background(_finish(guild, current_channel, requester, job, chosen, text, secs), name=f"zeroai-video-{guild.id}")
    return result_json(
        True,
        action="generate_video",
        model=chosen,
        seconds=secs,
        resolution=res,
        aspect_ratio=ratio,
        audio=body["generate_audio"],
        started_in_background=True,
        hint="rendering — videos usually take 1-5 minutes; it'll be posted here",
    )


async def _finish(
    guild: discord.Guild, channel: Any, requester: discord.Member, job: dict[str, Any], model: str, prompt: str, secs: int
) -> None:
    client = _client()
    try:
        deadline = time.monotonic() + _MAX_WAIT
        while job.get("status") not in {"completed", "failed", "cancelled", "expired", "error"}:
            if time.monotonic() > deadline:
                await channel.send(f"{requester.mention} ⚠️ the video took too long and was abandoned")
                return
            await asyncio.sleep(_POLL_EVERY)
            job = await client.poll_video(job)
        if job.get("status") != "completed":
            await channel.send(f"{requester.mention} ⚠️ video failed: {job.get('error') or job.get('status')}"[:2000])
            return
        await client.record_media_cost(job.get("usage"), model, guild.id, "video")
        data, err = await client.download_video(str(job["id"]))
        if err or not data:
            await channel.send(f"{requester.mention} ⚠️ video finished but the download failed: {err}"[:2000])
            return
        limit = int(getattr(guild, "filesize_limit", 10 * 1024 * 1024) or 10 * 1024 * 1024)
        if len(data) > limit:
            mb = len(data) / 1_048_576
            await channel.send(
                f"{requester.mention} ⚠️ the video is {mb:.1f} MB, over this server's {limit / 1_048_576:.0f} MB upload "
                "limit — try a shorter clip or 720p"
            )
            return
        cost = (job.get("usage") or {}).get("cost")
        caption = f"{requester.mention} 🎬 *{prompt[:300]}* · {secs}s · `{model}`" + (f" · ${float(cost):.2f}" if cost else "")
        await channel.send(
            caption[:2000],
            file=discord.File(io.BytesIO(data), filename="zeroai-video.mp4"),
            allowed_mentions=discord.AllowedMentions(users=True),
        )
    except discord.HTTPException as exc:
        log.warning("posting video failed: %s", exc)
    except Exception:
        log.exception("video job crashed")
    finally:
        _running[guild.id] = max(0, _running.get(guild.id, 1) - 1)


async def list_video_models(guild: discord.Guild, **_: Any) -> str:
    """Video models available on OpenRouter right now, with supported durations/resolutions."""
    client = _client()
    if client is None:
        return refuse("AI client not available yet")
    models = await client.video_models()
    if not models:
        return refuse("couldn't load the video model list from OpenRouter")
    current = (await db.a_get_setting(guild.id, "video_model") or "").strip() or _env_model()
    rows = [
        {
            "id": m.get("id"),
            "durations": m.get("supported_durations"),
            "resolutions": m.get("supported_resolutions"),
            "aspect_ratios": m.get("supported_aspect_ratios"),
            "pricing": (m.get("pricing_skus") or m.get("pricing")),
        }
        for m in models[:40]
    ]
    return result_json(
        True,
        action="list_video_models",
        server_default=current,
        models=rows,
        hint="change with set_setting video_model=<id>",
    )
