from __future__ import annotations

import re
from datetime import timedelta

_CMD_PREFIX_RE = re.compile(r"(?<![A-Za-z0-9])!(?=[A-Za-z0-9])")


def live_prefix(bot) -> str:
    prefix = getattr(bot, "prefix", None)
    return prefix if isinstance(prefix, str) and prefix else "!"


def with_prefix(text: str, prefix: str) -> str:
    """Rewrite documented `!command` examples to the live prefix."""
    if prefix == "!":
        return text
    return _CMD_PREFIX_RE.sub(lambda _m: prefix, text)


DURATION_UNITS = {
    "s": "seconds",
    "sec": "seconds",
    "secs": "seconds",
    "second": "seconds",
    "seconds": "seconds",
    "m": "minutes",
    "min": "minutes",
    "mins": "minutes",
    "minute": "minutes",
    "minutes": "minutes",
    "h": "hours",
    "hr": "hours",
    "hrs": "hours",
    "hour": "hours",
    "hours": "hours",
    "d": "days",
    "day": "days",
    "days": "days",
    "w": "weeks",
    "wk": "weeks",
    "wks": "weeks",
    "week": "weeks",
    "weeks": "weeks",
}

_DURATION_TOKEN = re.compile(r"(\d+)\s*([a-z]+)?", re.IGNORECASE)

COLOR_NAMES = {
    "red": 0xED4245,
    "orange": 0xE67E22,
    "gold": 0xF1C40F,
    "yellow": 0xF1C40F,
    "green": 0x57F287,
    "teal": 0x1ABC9C,
    "blue": 0x3498DB,
    "purple": 0x9B59B6,
    "pink": 0xEB459E,
    "blurple": 0x5865F2,
    "white": 0xFFFFFF,
    "black": 0x23272A,
    "grey": 0x95A5A6,
    "gray": 0x95A5A6,
}

OFF_WORDS = {"off", "stop", "disable", "reset", "none", "0", "zero"}


def parse_duration_from_start(
    text: str, *, default_unit: str = "minutes"
) -> tuple[timedelta, str]:
    """Parse a duration from the start of text. Returns (delta, leftover).

    Accepts `10m`, `10 minutes`, `1h 30m`, `1h30m`, `1 hour and 30 minutes`,
    and a bare number (uses default_unit).
    """
    raw = (text or "").strip()
    if raw.lower().startswith("for "):
        raw = raw[4:].strip()
    if not raw:
        raise ValueError("Say how long, like `10m`, `2 hours`, or `1h 30m`.")

    total = timedelta()
    chunks = 0
    cursor = 0

    while cursor < len(raw):
        piece = raw[cursor:]
        stripped = piece.lstrip()
        skipped = len(piece) - len(stripped)
        if stripped.lower().startswith("and "):
            stripped = stripped[4:].lstrip()
            skipped = len(piece) - len(stripped)

        match = _DURATION_TOKEN.match(stripped)
        if not match:
            break

        amount = int(match.group(1))
        unit_token = (match.group(2) or "").lower()

        if unit_token and unit_token in DURATION_UNITS:
            unit = DURATION_UNITS[unit_token]
            consumed = match.end()
        elif unit_token:
            if chunks:
                break
            unit = DURATION_UNITS[default_unit]
            consumed = len(match.group(1))
        else:
            if chunks:
                break
            unit = DURATION_UNITS[default_unit]
            consumed = match.end()

        if amount <= 0:
            raise ValueError("Duration must be a positive number.")
        try:
            if unit == "weeks":
                chunk = timedelta(days=amount * 7)
            else:
                chunk = timedelta(**{unit: amount})
            total += chunk
        except OverflowError:
            raise ValueError("That duration is too long. Try something under 10 years.") from None
        if total.total_seconds() > 86400 * 3650:
            raise ValueError("That duration is too long. Try something under 10 years.")
        chunks += 1
        cursor += skipped + consumed

    if not chunks:
        raise ValueError("Say how long, like `10m`, `2 hours`, or `1h 30m`.")
    if total.total_seconds() < 1:
        raise ValueError("Duration is too short.")
    return total, raw[cursor:].strip()


def parse_duration(duration_str: str, *, default_unit: str = "minutes") -> timedelta:
    """Parse a string that is entirely a duration."""
    delta, leftover = parse_duration_from_start(duration_str, default_unit=default_unit)
    if leftover:
        raise ValueError("Say how long, like `10m`, `2 hours`, or `1h 30m`.")
    return delta


def parse_seconds(value: str, *, maximum: int = 21600) -> int:
    """Parse a slowmode-style delay such as `10`, `10s`, `2m`, or `off`."""
    if str(value).strip().lower() in OFF_WORDS:
        return 0
    delta = parse_duration(value, default_unit="seconds")
    seconds = int(delta.total_seconds())
    return max(0, min(seconds, maximum))


def format_duration(delta: timedelta) -> str:
    seconds = int(delta.total_seconds())
    parts = []
    days, seconds = divmod(seconds, 86400)
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if minutes:
        parts.append(f"{minutes}m")
    if seconds or not parts:
        parts.append(f"{seconds}s")
    return " ".join(parts)


def parse_color(value: str):
    import discord

    token = value.strip().lower()
    if token in COLOR_NAMES:
        return discord.Color(COLOR_NAMES[token])
    hex_part = token.removeprefix("#")
    if re.fullmatch(r"[0-9a-f]{6}", hex_part):
        return discord.Color(int(hex_part, 16))
    if re.fullmatch(r"[0-9a-f]{3}", hex_part):
        hex_part = "".join(ch * 2 for ch in hex_part)
        return discord.Color(int(hex_part, 16))
    raise ValueError(f"`{value}` is not a color. Try `#ff0000` or a name like `red`.")


def looks_like_color(value: str) -> bool:
    token = value.strip().lower()
    if token in COLOR_NAMES:
        return True
    hex_part = token.removeprefix("#")
    return bool(re.fullmatch(r"[0-9a-f]{3}", hex_part) or re.fullmatch(r"[0-9a-f]{6}", hex_part))


def parse_bool_word(value: str) -> bool | None:
    token = value.strip().lower()
    if token in {"on", "true", "yes", "enable", "enabled"}:
        return True
    if token in {"off", "false", "no", "disable", "disabled"}:
        return False
    return None


def split_choices(text: str) -> list[str]:
    """Split choose/poll options from commas, `or`, pipes, or spaces."""
    raw = (text or "").strip()
    if not raw:
        return []
    if "|" in raw:
        parts = [p.strip() for p in raw.split("|") if p.strip()]
        if len(parts) >= 2:
            return parts
    if "," in raw:
        parts = [p.strip() for p in raw.split(",") if p.strip()]
        if len(parts) >= 2:
            return parts
    or_parts = [p.strip() for p in re.split(r"\s+or\s+", raw, flags=re.IGNORECASE) if p.strip()]
    if len(or_parts) >= 2:
        return or_parts
    return [p for p in raw.split() if p]


def truncate(text: str, limit: int = 1000) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def embed_text(text: str, limit: int = 1024) -> str:
    """Discord embed field/description safe text (never empty)."""
    return truncate(text, limit) or "—"


def command_usage(command, prefix: str) -> str:
    extras = getattr(command, "extras", None) or {}
    usage = extras.get("usage")
    if usage:
        return f"{prefix}{usage}"
    signature = (command.signature or "").replace("=", " ").strip()
    return f"{prefix}{command.qualified_name} {signature}".strip()


def friendly_param(name: str) -> str:
    labels = {
        "member": "who (mention them or type their name)",
        "user_info": "a username or user ID",
        "duration": "how long (like `10m` or `2 hours`)",
        "reason": "a reason",
        "text": "the text",
        "question": "a question",
        "channel": "a channel",
        "role": "a role",
        "name": "a name",
        "report_id": "the report number",
        "choice": "`rock`, `paper`, or `scissors`",
        "options": "at least two options",
        "word": "the word",
        "notation": "dice like `2d6`",
        "delay": "a time like `10s` or `off`",
    }
    return labels.get(name, name.replace("_", " "))
