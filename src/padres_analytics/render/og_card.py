"""Shared pieces for the 1200x630 link-preview cards that sit beside the site's records.

Each card draws only numbers already in its exported record. :func:`drawn_text_audit` runs
every string the card draws through the digit audit against the record's facts before a
PNG is written, so a number that is not in the record cannot reach the image.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from padres_analytics.render.cards import _html_to_png
from padres_analytics.render.chase_card import LAYOUT_CHECK, H, W
from padres_analytics.render.story_infographic import _esc
from padres_analytics.render.tokens import (
    BIG_SHOULDERS_TTF,
    BROWN,
    GOLD,
    PAPER,
    ROCK_SALT_TTF,
    SPACE_GROTESK_TTF,
)
from padres_analytics.tweets.verify import check_scope_upgrade, digit_audit

_TEXT = re.compile(r"<text\b[^>]*>(.*?)</text>", re.S)
_TAG = re.compile(r"<[^>]+>")
_MONTHS = {
    1: "Jan.", 2: "Feb.", 3: "March", 4: "April", 5: "May", 6: "June",
    7: "July", 8: "Aug.", 9: "Sept.", 10: "Oct.", 11: "Nov.", 12: "Dec.",
}  # fmt: skip


class OgCardError(ValueError):
    """Raised when a card draws a number its record does not hold."""


def month_day(d: Any) -> str:
    """``Sept. 25`` from a date."""
    return f"{_MONTHS[d.month]} {d.day}"


def numeral(x: float, y: float, text: str, size: int) -> str:
    """Big figure in two inks: a gold fill printed a few pixels off a brown outline."""
    common = f'x="{x}" font-family="Big Shoulders Display" font-weight="800" font-size="{size}"'
    return (
        f'<text {common} y="{y + 3}" dx="-3" fill="{GOLD}">{_esc(text)}</text>'
        f'<text {common} y="{y}" fill="none" stroke="{BROWN}" stroke-width="1.6" '
        f'stroke-linejoin="round">{_esc(text)}</text>'
    )


def drawn_texts(svg: str) -> list[str]:
    """Every string the SVG draws, tags stripped and entities left as written."""
    return [t for raw in _TEXT.findall(svg) if (t := _TAG.sub("", raw).strip())]


def drawn_text_audit(svg: str, facts: dict[str, Any]) -> list[str]:
    """Return drawn strings whose numbers are not in ``facts`` (digit audit, per string)."""
    bad: list[str] = []
    for t in drawn_texts(svg):
        if digit_audit(t.replace("&amp;", "&"), facts):
            bad.append(t)
    return bad


def gate_alt(facts: dict[str, Any], alt: str, framing: str) -> None:
    """Digit audit and scope guard on the alt text.

    Raises:
        OgCardError: A number is not in the facts, or the scope was upgraded.
    """
    if bad := digit_audit(alt, facts):
        raise OgCardError(f"digit audit failed on {bad} in {alt!r}")
    if violations := check_scope_upgrade(framing, alt):
        raise OgCardError("; ".join(violations))


def render_svg(svg: str, facts: dict[str, Any], out: Path) -> Path:
    """Audit every drawn string, then render the SVG to ``out`` (a .png path).

    Raises:
        OgCardError: A drawn number is not in the record.
        RenderError: On a Playwright failure or a failed layout check.
    """
    if bad := drawn_text_audit(svg, facts):
        raise OgCardError(f"card draws numbers its record does not hold: {bad}")
    html = (
        "<!doctype html><html><head><meta charset='utf-8'><style>"
        f'@font-face{{font-family:"Big Shoulders Display";'
        f'src:url("file://{BIG_SHOULDERS_TTF}") format("truetype");font-weight:600 900;}}'
        f'@font-face{{font-family:"Space Grotesk";'
        f'src:url("file://{SPACE_GROTESK_TTF}") format("truetype");font-weight:400 700;}}'
        f'@font-face{{font-family:"Rock Salt";'
        f'src:url("file://{ROCK_SALT_TTF}") format("truetype");}}'
        f"html,body{{margin:0;padding:0;background:{PAPER};}}"
        f"</style></head><body>{svg}</body></html>"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    _html_to_png(html, out, W, H, check=LAYOUT_CHECK)
    return out
