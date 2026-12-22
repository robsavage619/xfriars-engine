"""Render the chase-rate story to a 1200x630 share card: twin dot strips on one axis.

The card draws only numbers already in the exported story. Each week is one dot on a
shared rate axis, so the two halves of the season sit on the same span and their overlap
is visible without a computed band. The layout is landscape
because it is the link preview and the story page's ``og:image``.
"""

from __future__ import annotations

import textwrap
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

from padres_analytics.render.cards import _html_to_png
from padres_analytics.render.story_infographic import _esc, xfriars_logo_uri
from padres_analytics.render.tokens import (
    BIG_SHOULDERS_TTF,
    BROWN,
    GOLD,
    INK,
    PAPER,
    ROCK_SALT_TTF,
    SPACE_GROTESK_TTF,
    TEXT_MUTED,
)

if TYPE_CHECKING:
    from padres_analytics.export.chase import ChaseStory

W, H = 1200, 630
_ML = 56
_AX0, _AX1 = 92, 716
_LO, _HI = 26.0, 36.0
_R = 9
_PEN = "#7A5206"
_MONTHS = {
    1: "Jan.", 2: "Feb.", 3: "March", 4: "April", 5: "May", 6: "June",
    7: "July", 8: "Aug.", 9: "Sept.", 10: "Oct.", 11: "Nov.", 12: "Dec.",
}  # fmt: skip

LAYOUT_CHECK = f"""() => {{
  const bad = [];
  for (const t of document.querySelectorAll('svg text')) {{
    const b = t.getBoundingClientRect();
    if (b.left < 8 || b.right > {W - 8} || b.top < 4 || b.bottom > {H - 4}) {{
      bad.push('text outside card: ' + t.textContent.slice(0, 30));
    }}
  }}
  return bad;
}}"""


class ChaseCardError(ValueError):
    """Raised when a number the card must show is missing from the drawn card."""


def _x(v: float) -> float:
    return _AX0 + (v - _LO) / (_HI - _LO) * (_AX1 - _AX0)


def _swarm(values: list[float]) -> list[tuple[float, int]]:
    """Place each value on the axis, stacking dots that would touch, nearest the line first."""
    placed: list[tuple[float, int]] = []
    for v in sorted(values):
        for level in (0, -1, 1, -2, 2, -3, 3):
            if all(
                (_x(v) - _x(u)) ** 2 + ((level - lv) * 2 * _R) ** 2 >= (2 * _R + 1) ** 2
                for u, lv in placed
            ):
                placed.append((v, level))
                break
        else:
            raise ChaseCardError(f"cannot place a dot for {v}")
    return placed


def _strip(cy: float, values: list[float], *, hollow: bool, rate: float, league: float) -> str:
    out = [
        f'<line x1="{_AX0}" y1="{cy}" x2="{_AX1}" y2="{cy}" stroke="rgba(28,23,20,.25)" '
        f'stroke-width="2"/>',
        f'<line x1="{_x(league):.1f}" y1="{cy - 54}" x2="{_x(league):.1f}" y2="{cy + 54}" '
        f'stroke="{INK}" stroke-width="2" stroke-dasharray="5 5" opacity="0.6"/>',
        f'<line x1="{_x(rate):.1f}" y1="{cy - 46}" x2="{_x(rate):.1f}" y2="{cy + 46}" '
        f'stroke="{INK}" stroke-width="4"/>',
    ]
    for v, level in _swarm(values):
        c = f'cx="{_x(v):.1f}" cy="{cy + level * 2 * _R:.1f}" r="{_R}"'
        out.append(
            f'<circle {c} fill="{PAPER}" stroke="{BROWN}" stroke-width="3"/>'
            if hollow
            else f'<circle {c} fill="{BROWN}" stroke="{BROWN}" stroke-width="3"/>'
        )
    return "".join(out)


def _numeral(x: float, y: float, text: str, size: int) -> str:
    """Big figure in two inks: a gold fill printed a few pixels off a brown outline."""
    common = f'x="{x}" font-family="Big Shoulders Display" font-weight="800" font-size="{size}"'
    return (
        f'<text {common} y="{y + 3}" dx="-3" fill="{GOLD}">{_esc(text)}</text>'
        f'<text {common} y="{y}" fill="none" stroke="{BROWN}" stroke-width="1.6" '
        f'stroke-linejoin="round">{_esc(text)}</text>'
    )


def _range_text(story: ChaseStory) -> str:
    lo, hi = (f"{v:+.1f}".replace("-", "\N{MINUS SIGN}") for v in (story.noise.lo, story.noise.hi))
    return f"Change, 95% range: {lo} to {hi} points"


def compose(story: ChaseStory) -> str:
    """Compose the 1200x630 card SVG from an exported chase story."""
    first, second = story.weekly.firstHalf, story.weekly.secondHalf
    n = len(first)
    start = story.headline.startLabel
    through = f"{_MONTHS[story.through.month]} {story.through.day}"
    tb, ta, lg = story.totals.before, story.totals.after, story.league
    c1, c2 = 228, 392

    days = (story.through - date.fromisoformat(story.weekly.weekStarts[-1])).days + 1
    last = "" if days == 7 else f" The last covers {days} days."

    p: list[str] = [
        f'<rect width="{W}" height="{H}" fill="{PAPER}"/>',
        f'<rect width="{W}" height="8" fill="{BROWN}"/>',
        f'<text x="{_ML}" y="54" font-size="17" font-weight="700" letter-spacing="3" '
        f'fill="{BROWN}">{story.season} · PADRES · {_esc(story.metric.upper())} · '
        f"SPLIT {n} WEEKS IN</text>",
        f'<image href="{xfriars_logo_uri()}" x="{W - _ML - 150}" y="26" width="150" '
        f'height="{150 * 334 / 1414:.1f}"/>',
    ]
    for i, line in enumerate(textwrap.wrap(story.title.upper(), 60)[:1]):
        p.append(
            f'<text x="{_ML - 2}" y="{112 + i * 54}" font-family="Big Shoulders Display" '
            f'font-weight="800" font-size="52" fill="{INK}">{_esc(line)}</text>'
        )
    for cy, label, vals, hollow, tot, lg_rate in (
        (c1, f"BEFORE {start.upper()} · {n} WEEKS", first, False, tb, lg.before.rate),
        (c2, f"{start.upper()} ON · {n} WEEKS", second, True, ta, lg.after.rate),
    ):
        p.append(
            f'<text x="{_AX0}" y="{cy - 48}" font-size="14" font-weight="700" '
            f'letter-spacing="1.6" fill="{BROWN}">{_esc(label)}</text>'
        )
        p.append(_strip(cy, vals, hollow=hollow, rate=tot.rate, league=lg_rate))
        p.append(
            f'<text x="{_x(tot.rate) + 8:.1f}" y="{cy + 66}" font-size="13" '
            f'font-weight="700" fill="{INK}">Padres {tot.rate:.1f}%</text>'
            f'<text x="{_x(lg_rate) - 8:.1f}" y="{cy + 66}" text-anchor="end" '
            f'font-size="13" fill="{INK}" opacity="0.75">league {lg_rate:.1f}%</text>'
        )
    axis_y = c2 + 92
    p.append(f'<line x1="{_AX0}" y1="{axis_y}" x2="{_AX1}" y2="{axis_y}" stroke="{INK}"/>')
    for v in range(int(_LO), int(_HI) + 1, 2):
        p.append(
            f'<line x1="{_x(v):.1f}" y1="{axis_y}" x2="{_x(v):.1f}" y2="{axis_y + 6}" '
            f'stroke="{INK}"/><text x="{_x(v):.1f}" y="{axis_y + 22}" text-anchor="middle" '
            f'font-size="14" fill="{INK}">{v}{"%" if v == _HI else ""}</text>'
        )
    p.append(
        f'<text x="{_ML}" y="{axis_y + 44}" font-size="15" fill="{INK}" opacity="0.8">'
        f"Each dot is one week: the percent of pitches outside the zone swung at."
        f"{last}</text>"
    )
    ax = _AX1 - 22
    p.append(
        f'<path d="M{ax} {c1 + 4} V{c2 - 4} M{ax - 6} {c1 + 12} L{ax} {c1 + 4} L{ax + 6} {c1 + 12} '
        f'M{ax - 6} {c2 - 12} L{ax} {c2 - 4} L{ax + 6} {c2 - 12}" fill="none" stroke="{_PEN}" '
        f'stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/>'
        f'<text x="{ax - 14}" y="{(c1 + c2) / 2 + 8:.1f}" text-anchor="end" '
        f'font-family="Rock Salt" font-size="21" fill="{_PEN}">the weeks overlap</text>'
    )

    rx = 770
    verdict = {
        "same": "NO REAL DIFFERENCE",
        "less": "A REAL DROP",
        "more": "A REAL RISE",
        "unclear": "TOO CLOSE TO CALL",
    }[story.noise.verdict]
    support = {
        "same": f"Any change is under {story.noise.margin:g} point.",
        "unclear": "It could be chance, or a small real change.",
        "less": "A gap this large is beyond chance.",
        "more": "A gap this large is beyond chance.",
    }[story.noise.verdict]
    p.append(
        f'<text x="{rx}" y="208" font-family="Big Shoulders Display" font-weight="800" '
        f'font-size="42" fill="{INK}">{verdict}</text>'
    )
    for y, tot, tag, hollow in (
        (300, tb, f"BEFORE {start.upper()}", False),
        (410, ta, f"{start.upper()} ON", True),
    ):
        fill = PAPER if hollow else BROWN
        p.append(
            f'<circle cx="{rx + 8}" cy="{y - 67}" r="7" fill="{fill}" stroke="{BROWN}" '
            f'stroke-width="2.5"/>'
            f'<text x="{rx + 24}" y="{y - 62}" font-size="14" font-weight="700" '
            f'letter-spacing="1.6" fill="{BROWN}">{tag}</text>'
        )
        p.append(_numeral(rx, y, f"{tot.rate:.1f}%", 68))
        p.append(
            f'<text x="{rx}" y="{y + 24}" font-size="14" font-weight="500" fill="{BROWN}">'
            f"swung at {tot.swings:,} of {tot.outside:,}</text>"
        )
    p.append(
        f'<text x="{rx}" y="476" font-size="17" font-weight="600" fill="{BROWN}">'
        f"{_esc(support)}</text>"
        f'<text x="{rx}" y="500" font-size="15" fill="{INK}" opacity="0.8">'
        f"{_range_text(story)}</text>"
    )
    p.append(
        f'<text x="{_ML}" y="562" font-size="16" fill="{INK}" opacity="0.8">'
        f"{_esc(story.gloss)}</text>"
        f'<line x1="{_ML}" y1="580" x2="{W - _ML}" y2="580" stroke="rgba(28,23,20,.18)"/>'
        f'<text x="{_ML}" y="606" font-size="13" letter-spacing="0.8" fill="{TEXT_MUTED}">'
        f"SOURCE: {_esc(story.window.source.upper())} · THROUGH {_esc(through.upper())}</text>"
        f'<text x="{W - _ML}" y="606" text-anchor="end" font-size="14" fill="{TEXT_MUTED}">'
        f'<tspan fill="{BROWN}" font-weight="700">@xFriars</tspan>'
        " · SD BASEBALL INTELLIGENCE</text>"
    )
    return (
        f'<svg viewBox="0 0 {W} {H}" width="{W}" height="{H}" xmlns="http://www.w3.org/2000/svg" '
        f'font-family="Space Grotesk,sans-serif" role="img" aria-label="{_esc(story.title)}">'
        + "".join(p)
        + "</svg>"
    )


def audit(story: ChaseStory, svg: str) -> list[str]:
    """Return the numbers the card must show that are not drawn."""
    tb, ta, lg = story.totals.before, story.totals.after, story.league
    needed = [
        f"{tb.rate:.1f}%", f"{ta.rate:.1f}%", f"{tb.swings:,} of {tb.outside:,}",
        f"{ta.swings:,} of {ta.outside:,}", f"league {lg.before.rate:.1f}%",
        f"league {lg.after.rate:.1f}%", _range_text(story),
        story.headline.startLabel.upper(),
    ]  # fmt: skip
    return [n for n in needed if n not in svg]


def alt_text(story: ChaseStory) -> str:
    """Alt text built only from numbers in the story."""
    tb, ta, lg = story.totals.before, story.totals.after, story.league
    n = len(story.weekly.firstHalf)
    return (
        f"Two dot strips of {n} weekly Padres chase rates each, before {story.headline.startLabel} "
        f"and after, overlapping on one axis. {tb.rate:.1f}% of pitches outside the zone swung at "
        f"before, {ta.rate:.1f}% after. League: {lg.before.rate:.1f}% before, "
        f"{lg.after.rate:.1f}% after."
    )


def render_chase_card(story: ChaseStory, out: Path) -> Path:
    """Render the card to ``out`` (a .png path), auditing its numbers first.

    Raises:
        ChaseCardError: A required number is missing from the drawn card.
        RenderError: On a Playwright failure or a failed layout check.
    """
    svg = compose(story)
    if missing := audit(story, svg):
        raise ChaseCardError(f"chase card is missing {missing}")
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
