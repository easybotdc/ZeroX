"""Pillow image cards: rank cards and welcome cards. Pure functions (bytes in, PNG out) so they run in a thread."""

from __future__ import annotations

import io
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

_FONTS = {
    True: ["arialbd.ttf", "seguisb.ttf", "DejaVuSans-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
           "/System/Library/Fonts/Supplemental/Arial Bold.ttf"],
    False: ["arial.ttf", "segoeui.ttf", "DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/System/Library/Fonts/Supplemental/Arial.ttf"],
}
ACCENT = (88, 101, 242)


@lru_cache(maxsize=32)
def font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    for name in _FONTS[bold]:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def _avatar(data: bytes | None, size: int) -> Image.Image:
    try:
        av = Image.open(io.BytesIO(data)).convert("RGBA").resize((size, size)) if data else None
    except Exception:  # noqa: BLE001 - a broken avatar must never break the card
        av = None
    if av is None:
        av = Image.new("RGBA", (size, size), ACCENT + (255,))
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size, size), fill=255)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(av, (0, 0), mask)
    return out


def _fit(draw: ImageDraw.ImageDraw, text: str, size: int, width: int, bold: bool = True) -> tuple[str, ImageFont.ImageFont]:
    f = font(size, bold)
    while size > 14 and draw.textlength(text, font=f) > width:
        size -= 2
        f = font(size, bold)
    while draw.textlength(text, font=f) > width and len(text) > 4:
        text = text[:-2] + "…"
    return text, f


def _png(img: Image.Image) -> io.BytesIO:
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "PNG", optimize=True)
    buf.seek(0)
    return buf


def rank_card(name: str, avatar: bytes | None, level: int, xp_in: int, xp_need: int, rank: int, total_xp: int,
              color: tuple[int, int, int] = ACCENT) -> io.BytesIO:
    w, h = 900, 250
    img = Image.new("RGBA", (w, h), (24, 26, 33, 255))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((12, 12, w - 12, h - 12), radius=28, fill=(35, 38, 48), outline=color, width=3)
    img.alpha_composite(_avatar(avatar, 170), (40, 40))
    d.ellipse((36, 36, 214, 214), outline=color, width=5)
    text, f = _fit(d, name, 44, 430)
    d.text((245, 52), text, font=f, fill=(255, 255, 255))
    d.text((w - 50, 50), f"RANK #{rank}", font=font(30, True), fill=(200, 200, 210), anchor="ra")
    d.text((w - 50, 92), f"LEVEL {level}", font=font(40, True), fill=color, anchor="ra")
    d.text((245, 118), f"{xp_in:,} / {xp_need:,} XP  ·  {total_xp:,} total", font=font(24), fill=(185, 187, 195))
    x0, y0, x1, y1 = 245, 165, w - 50, 205
    d.rounded_rectangle((x0, y0, x1, y1), radius=20, fill=(55, 58, 70))
    frac = 0 if xp_need <= 0 else max(0.0, min(1.0, xp_in / xp_need))
    if frac > 0:
        d.rounded_rectangle((x0, y0, x0 + max(40, int((x1 - x0) * frac)), y1), radius=20, fill=color)
    return _png(img)


def welcome_card(name: str, avatar: bytes | None, server: str, count: int, color: tuple[int, int, int] = ACCENT) -> io.BytesIO:
    w, h = 1000, 360
    img = Image.new("RGBA", (w, h), (24, 26, 33, 255))
    d = ImageDraw.Draw(img)
    for i in range(h):  # soft vertical gradient
        t = i / h
        d.line([(0, i), (w, i)], fill=(int(24 + color[0] * 0.25 * t), int(26 + color[1] * 0.25 * t), int(33 + color[2] * 0.25 * t)))
    img.alpha_composite(_avatar(avatar, 180), (w // 2 - 90, 28))
    d.ellipse((w // 2 - 94, 24, w // 2 + 94, 212), outline=(255, 255, 255), width=5)
    text, f = _fit(d, f"Welcome, {name}!", 50, w - 80)
    d.text((w // 2, 238), text, font=f, fill=(255, 255, 255), anchor="mt")
    sub, f2 = _fit(d, f"You're member #{count:,} of {server}", 28, w - 80, bold=False)
    d.text((w // 2, 302), sub, font=f2, fill=(210, 212, 220), anchor="mt")
    return _png(img)
