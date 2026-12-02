"""AI image generation via OpenRouter's images API, posted straight to the channel.

Model: OPENROUTER_IMAGE_MODEL in .env (default microsoft/mai-image-2.7-flash), or per server with
`set_setting image_model=<openrouter id>`.
"""

from __future__ import annotations

import io
import logging
from typing import Any

import discord

from zeroai.ai.budget import over_budget
from zeroai.core.config import DEFAULT_IMAGE_MODEL
from zeroai.core.runtime import get_bot
from zeroai.storage.db import db
from zeroai.tools.common import messageable, result_json, spawn_background
from zeroai.tools.perms import refuse

log = logging.getLogger("zeroai.tools.images")

_running: set[int] = set()
_RATIOS = {"1:1", "16:9", "9:16", "4:3", "3:4", "3:2", "2:3", "21:9", "auto"}


async def _build(
    guild: discord.Guild,
    channel: Any,
    requester: discord.Member,
    prompt: str,
    model: str,
    aspect_ratio: str | None,
    quality: str | None,
    count: int,
) -> None:
    client = getattr(get_bot(), "_openrouter", None)
    try:
        if client is None:
            await channel.send("⚠️ the AI client isn't ready yet — try again in a moment")
            return
        images, _caption, err = await client.generate_image(
            prompt, model=model, guild_id=guild.id, aspect_ratio=aspect_ratio, quality=quality, n=count
        )
        if err or not images:
            await channel.send(f"{requester.mention} ⚠️ image failed: {err or 'no image returned'}"[:2000])
            return
        files = [discord.File(io.BytesIO(b), filename=f"zeroai-image-{i + 1}.png") for i, b in enumerate(images[:4])]
        await channel.send(
            f"{requester.mention} 🎨 *{prompt[:300]}*"[:2000], files=files, allowed_mentions=discord.AllowedMentions(users=True)
        )
    except discord.HTTPException as exc:
        log.warning("posting generated image failed: %s", exc)
    except Exception:
        log.exception("image generation crashed")
    finally:
        _running.discard(guild.id)


async def generate_image(
    guild: discord.Guild,
    prompt: str | None = None,
    aspect_ratio: str | None = None,
    quality: str | None = None,
    count: int | str | None = 1,
    model: str | None = None,
    *,
    requester: discord.Member | None = None,
    current_channel: Any = None,
    **_: Any,
) -> str:
    """Generate image(s) from a text prompt and post them in this channel (runs in the background)."""
    if requester is None:
        return refuse("internal: missing requester")
    text = (prompt or "").strip()
    if not text:
        return refuse("describe the image in prompt")
    if messageable(current_channel) is None:
        return refuse("run this in a text channel")
    if guild.id in _running:
        return refuse("already generating an image for this server — wait a moment")
    blocked, budget, spent = await over_budget(guild.id)
    if blocked:
        return refuse(f"monthly AI budget reached (${spent:.2f} of ${budget:.2f})")
    ratio = (aspect_ratio or "").strip() or None
    if ratio and ratio not in _RATIOS:
        return refuse(f"aspect_ratio must be one of {', '.join(sorted(_RATIOS))}")
    q = (quality or "").strip().lower() or None
    if q and q not in {"auto", "low", "medium", "high"}:
        return refuse("quality must be auto, low, medium, or high")
    try:
        n = max(1, min(int(count or 1), 4))
    except (TypeError, ValueError):
        n = 1
    env_model = (getattr(getattr(get_bot(), "config", None), "image_model", "") or "").strip() or DEFAULT_IMAGE_MODEL
    chosen = (model or "").strip() or (await db.a_get_setting(guild.id, "image_model") or "").strip() or env_model
    _running.add(guild.id)
    spawn_background(_build(guild, current_channel, requester, text[:4000], chosen, ratio, q, n), name=f"zeroai-image-{guild.id}")
    return result_json(
        True, action="generate_image", model=chosen, images=n, started_in_background=True,
        hint="generating — it'll be posted here in a few seconds",
    )
