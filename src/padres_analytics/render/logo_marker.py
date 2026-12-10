"""Bakes the card logo: the real xFriars wordmark in ink over a hand-drawn highlighter swipe."""

from __future__ import annotations

import math
import random
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

INK = (31, 23, 18)
MARKER = (255, 225, 77)


def _swipe(w: int, h: int, rng: random.Random) -> Image.Image:
    """A slanted marker stroke filling a w by h box, edges wavering by a pixel or two."""
    ss = 3
    img = Image.new("L", (w * ss, h * ss), 0)
    slant = h * 0.14 * ss
    ph = [rng.uniform(0, 6.28) for _ in range(4)]

    def wob(t: float, k: int, amp: float) -> float:
        return amp * ss * (math.sin(t * 5.1 + ph[k]) * 0.6 + math.sin(t * 11.3 + ph[k] * 2) * 0.4)

    n = 40
    top = [
        (slant + i / n * (w * ss - slant), h * ss * 0.03 + wob(i / n, 0, h * 0.012))
        for i in range(n + 1)
    ]
    right = [
        (w * ss - h * ss * 0.015 + wob(i / 8, 1, h * 0.012), i / 8 * h * ss) for i in range(1, 8)
    ]
    bot = [
        ((1 - i / n) * (w * ss - slant * 0.4), h * ss * 0.97 + wob(i / n, 2, h * 0.012))
        for i in range(n + 1)
    ]
    left = [
        (slant * (1 - i / 8) + wob(i / 8, 3, h * 0.012), (1 - i / 8) * h * ss) for i in range(1, 8)
    ]
    ImageDraw.Draw(img).polygon(top + right + bot + left, fill=255)
    img = img.filter(ImageFilter.GaussianBlur(h * 0.05 * ss)).point([0] * 128 + [255] * 128)
    img = img.filter(ImageFilter.GaussianBlur(ss * 0.6))
    return img.resize((w, h), Image.Resampling.LANCZOS)


def build_marker(src: Path, dst: Path, seed: int = 11) -> tuple[int, int]:
    """Writes the highlighter-and-ink logo to dst and returns its size."""
    rng = random.Random(seed)
    logo = Image.open(src).convert("RGBA")
    lw, lh = logo.size
    px, py = round(lh * 0.22), round(lh * 0.1)
    w, h = lw + 2 * px, lh + 2 * py
    swipe = _swipe(w, h, rng)
    swipe = ImageChops.multiply(swipe, Image.new("L", (w, h), 236))
    canvas = Image.new("RGBA", (w, h), (*MARKER, 0))
    canvas.putalpha(swipe)
    ink = Image.new("RGBA", (lw, lh), (*INK, 255))
    ink.putalpha(logo.getchannel("A"))
    canvas.alpha_composite(ink, (px, py))
    tilt = -1.2
    canvas = canvas.rotate(tilt, resample=Image.Resampling.BICUBIC, expand=True)
    box = canvas.getbbox()
    if box:
        canvas = canvas.crop(box)
    canvas.save(dst, optimize=True)
    return canvas.size


if __name__ == "__main__":
    here = Path(__file__).parent / "templates" / "assets"
    print(build_marker(here / "xfriars_logo.png", here / "xfriars_logo_marker.png"))
