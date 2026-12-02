"""Embed builder shared by tools and the slash sandbox (https-only media, Discord size limits)."""

from __future__ import annotations

from typing import Any

import discord


def make_embed(
    title: str | None = None,
    description: str | None = None,
    color: int | str | None = None,
    url: str | None = None,
    image: str | None = None,
    thumbnail: str | None = None,
    footer: str | None = None,
    fields: list[dict[str, Any]] | None = None,
    author: str | None = None,
    author_url: str | None = None,
    author_icon: str | None = None,
    timestamp: bool | str | None = None,
) -> discord.Embed:
    """Build a Discord embed (no imports needed in slash code)."""
    emb = discord.Embed()
    if title:
        emb.title = str(title)[:256]
    if description:
        emb.description = str(description)[:4096]
    if url and str(url).startswith("https://"):
        emb.url = str(url)
    if color is not None:
        try:
            if isinstance(color, str):
                c = color.strip().lstrip("#")
                emb.colour = int(c, 16) if c else discord.Colour.default()
            else:
                emb.colour = int(color)
        except (TypeError, ValueError):
            pass
    if image and str(image).startswith("https://"):
        emb.set_image(url=str(image))
    if thumbnail and str(thumbnail).startswith("https://"):
        emb.set_thumbnail(url=str(thumbnail))
    if footer:
        emb.set_footer(text=str(footer)[:2048])
    if author:
        icon = str(author_icon) if author_icon and str(author_icon).startswith("https://") else None
        aurl = str(author_url) if author_url and str(author_url).startswith("https://") else None
        emb.set_author(name=str(author)[:256], url=aurl, icon_url=icon)
    if timestamp is True:
        emb.timestamp = discord.utils.utcnow()
    elif isinstance(timestamp, str) and timestamp.strip():
        try:
            from datetime import datetime, timezone

            emb.timestamp = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
            if emb.timestamp.tzinfo is None:
                emb.timestamp = emb.timestamp.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    for field in (fields or [])[:25]:
        if not isinstance(field, dict):
            continue
        name = str(field.get("name") or field.get("title") or "\u200b")[:256]
        value = str(field.get("value") or field.get("text") or "\u200b")[:1024]
        inline = bool(field.get("inline", True))
        emb.add_field(name=name, value=value, inline=inline)
    return emb
