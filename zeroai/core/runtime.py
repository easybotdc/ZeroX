"""Process-wide runtime handles (bot instance for guild slash sync)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from discord.ext.commands import Bot as ZeroX

_bot: Optional["ZeroX"] = None


def set_bot(bot: "ZeroX") -> None:
    global _bot
    _bot = bot


def get_bot() -> Optional["ZeroX"]:
    return _bot
