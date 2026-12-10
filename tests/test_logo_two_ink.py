"""The card logo is baked from the real wordmark in two inks, and the baked asset is in the repo."""

from __future__ import annotations

from pathlib import Path

from PIL import Image

from padres_analytics.render.logo_two_ink import BROWN, GOLD, build_two_ink
from padres_analytics.render.tokens import XFRIARS_LOGO_CARD_PNG, XFRIARS_LOGO_PNG


def test_two_ink_keeps_the_wordmark_and_prints_both_inks(tmp_path: Path) -> None:
    dst = tmp_path / "logo.png"
    w, h = build_two_ink(XFRIARS_LOGO_PNG, dst, heavy=True)
    src = Image.open(XFRIARS_LOGO_PNG)
    box = src.getchannel("A").getbbox()
    assert box is not None
    assert w >= box[2] - box[0] and h >= box[3] - box[1]
    out = Image.open(dst).convert("RGB")
    colours = {out.getpixel((x, y)) for x in range(0, w, 3) for y in range(0, h, 3)}
    assert GOLD in colours and BROWN in colours


def test_the_card_asset_is_checked_in() -> None:
    assert XFRIARS_LOGO_CARD_PNG.exists()
