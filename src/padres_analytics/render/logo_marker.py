"""Bakes the card logo: the real xFriars wordmark in ink over a hand-drawn highlighter swipe."""

from __future__ import annotations

import math
import random
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

INK = (31, 23, 18)
MARKER = (255, 225, 77)
DEEP = (250, 196, 28)


def _swipe(w: int, h: int, rng: random.Random, amp: float = 0.012) -> Image.Image:
    """A slanted marker stroke filling a w by h box, edges wavering by a pixel or two."""
    ss = 3
    img = Image.new("L", (w * ss, h * ss), 0)
    slant = h * 0.14 * ss
    ph = [rng.uniform(0, 6.28) for _ in range(4)]

    def wob(t: float, k: int, amp: float) -> float:
        return amp * ss * (math.sin(t * 5.1 + ph[k]) * 0.6 + math.sin(t * 11.3 + ph[k] * 2) * 0.4)

    n = 40
    top = [
        (slant + i / n * (w * ss - slant), h * ss * 0.03 + wob(i / n, 0, h * amp))
        for i in range(n + 1)
    ]
    right = [
        (w * ss - h * ss * 0.015 + wob(i / 8, 1, h * amp), i / 8 * h * ss) for i in range(1, 8)
    ]
    bot = [
        ((1 - i / n) * (w * ss - slant * 0.4), h * ss * 0.97 + wob(i / n, 2, h * amp))
        for i in range(n + 1)
    ]
    left = [
        (slant * (1 - i / 8) + wob(i / 8, 3, h * amp), (1 - i / 8) * h * ss) for i in range(1, 8)
    ]
    ImageDraw.Draw(img).polygon(top + right + bot + left, fill=255)
    img = img.filter(ImageFilter.GaussianBlur(h * 0.05 * ss)).point([0] * 128 + [255] * 128)
    img = img.filter(ImageFilter.GaussianBlur(ss * 0.6))
    return img.resize((w, h), Image.Resampling.LANCZOS)


def _streaks(w: int, h: int, rng: random.Random, lo: int) -> Image.Image:
    """Faint horizontal bands where the marker ran dry or pressed harder."""
    col = Image.new("L", (1, h))
    col.putdata([rng.randint(lo, 255) for _ in range(h)])
    return col.resize((w, h), Image.Resampling.BILINEAR).filter(ImageFilter.GaussianBlur(0.8))


def build_marker(src: Path, dst: Path, seed: int = 11) -> tuple[int, int]:
    """Writes the highlighter-and-ink logo to dst and returns its size.

    Two uneven marker passes (the overlap goes deeper), dry streaks, and ink that sits a hair
    off the swipe, so it reads as drawn by hand.
    """
    rng = random.Random(seed)
    logo = Image.open(src).convert("RGBA")
    lw, lh = logo.size
    px, py = round(lh * 0.22), round(lh * 0.1)
    w, h = lw + 2 * px, lh + 2 * py
    first = _swipe(w, h, rng, 0.03)
    w2, h2 = round(w * 0.74), round(h * 0.58)
    second = Image.new("L", (w, h), 0)
    second.paste(_swipe(w2, h2, rng, 0.04), (round(w * 0.13), round(h * 0.34)))
    union = ImageChops.lighter(first, second)
    overlap = ImageChops.multiply(first, second)
    alpha = ImageChops.multiply(union, _streaks(w, h, rng, 205)).point(
        [round(v * 0.93) for v in range(256)]
    )
    canvas = Image.new("RGBA", (w, h), (*MARKER, 0))
    canvas.paste(
        Image.new("RGBA", (w, h), (*DEEP, 255)),
        mask=overlap.point([round(v * 0.55) for v in range(256)]),
    )
    canvas.putalpha(alpha)
    ink = Image.new("RGBA", (lw, lh), (*INK, 255))
    ink.putalpha(logo.getchannel("A"))
    ink = ink.rotate(0.8, resample=Image.Resampling.BICUBIC)
    canvas.alpha_composite(ink, (px + 3, py - 2))
    canvas = canvas.rotate(-1.2, resample=Image.Resampling.BICUBIC, expand=True)
    box = canvas.getbbox()
    if box:
        canvas = canvas.crop(box)
    canvas.save(dst, optimize=True)
    return canvas.size


if __name__ == "__main__":
    here = Path(__file__).parent / "templates" / "assets"
    print(build_marker(here / "xfriars_logo.png", here / "xfriars_logo_marker.png"))
