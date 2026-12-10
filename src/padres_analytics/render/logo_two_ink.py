"""Bakes the card logo: the real xFriars wordmark as gold printed off a brown outline."""

from __future__ import annotations

import logging
from pathlib import Path

from PIL import Image, ImageChops, ImageFilter

log = logging.getLogger(__name__)

BROWN = (47, 36, 29)
GOLD = (255, 196, 37)
# (fill offset, outline radius) in source pixels. The heavy cut is for footer and avatar sizes,
# where the regular outline thins out to nothing.
REGULAR = ((-17, -13), 5)
HEAVY = ((-12, -10), 12)


def build_two_ink(src: Path, dst: Path, *, heavy: bool) -> tuple[int, int]:
    """Writes the two-ink logo to dst and returns its size.

    The letter shapes are the source's alpha, untouched: a gold fill shifted a few pixels,
    under a brown outline of the same shapes in register.
    """
    off, r = HEAVY if heavy else REGULAR
    alpha = Image.open(src).convert("RGBA").getchannel("A")
    pad = 2 * r + max(abs(off[0]), abs(off[1]))
    canvas = Image.new("RGBA", (alpha.width + 2 * pad, alpha.height + 2 * pad), (0, 0, 0, 0))
    fill = Image.new("RGBA", alpha.size, (*GOLD, 255))
    fill.putalpha(alpha)
    canvas.alpha_composite(fill, (pad + off[0], pad + off[1]))
    edge = Image.new("RGBA", alpha.size, (*BROWN, 255))
    edge.putalpha(ImageChops.subtract(alpha.filter(ImageFilter.MaxFilter(2 * r + 1)), alpha))
    canvas.alpha_composite(edge, (pad, pad))
    box = canvas.getbbox()
    if box:
        canvas = canvas.crop(box)
    canvas.save(dst, optimize=True)
    return canvas.size


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    here = Path(__file__).parent / "templates" / "assets"
    for name, heavy in (
        ("xfriars_logo_two_ink.png", False),
        ("xfriars_logo_two_ink_small.png", True),
    ):
        log.info("%s %s", name, build_two_ink(here / "xfriars_logo.png", here / name, heavy=heavy))
