"""Render the bounce-back case's lead figure to a 1200x630 share card.

The line is each season's expected wOBA and the ball is that season's actual wOBA, so the
2026 gap between them reads without a legend. Every number is in the exported case record.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from padres_analytics.render.chase_card import _ML, _PEN, H, W
from padres_analytics.render.og_card import month_day, numeral, render_svg
from padres_analytics.render.story_infographic import _esc, xfriars_logo_uri
from padres_analytics.render.tokens import BROWN, GOLD, INK, PAPER, TEXT_MUTED

if TYPE_CHECKING:
    from padres_analytics.export.case import BounceCase

_X0, _X1 = 150, 700
_Y0, _Y1 = 176, 470
_LO, _HI = 0.23, 0.37
_RX = 790


def rate(v: float) -> str:
    """``.301`` style; a negative gets a real minus sign."""
    s = f"{abs(v):.3f}".removeprefix("0")
    return f"\N{MINUS SIGN}{s}" if v < 0 else s


def facts_of(rec: BounceCase) -> dict[str, Any]:
    """The record plus the strings the card prints from its stored values."""
    shown = [rate(s.woba) for s in rec.seasons] + [rate(s.est_woba) for s in rec.seasons]
    shown += [rate(s.under) for s in rec.seasons] + [rate(v) for v in (0.25, 0.30, 0.35)]
    return {**rec.model_dump(mode="json"), "shown": shown}


def _x(i: int, n: int) -> float:
    return _X0 + i * (_X1 - _X0) / (n - 1)


def _y(v: float) -> float:
    return _Y1 - (v - _LO) / (_HI - _LO) * (_Y1 - _Y0)


def compose(rec: BounceCase) -> str:
    """Compose the card SVG from an exported case record."""
    seasons = rec.seasons
    n, last = len(seasons), seasons[-1]
    peak_i = next(i for i, s in enumerate(seasons) if s.year == rec.peak_year)
    peak = seasons[peak_i]
    surname = rec.name.split()[-1]
    half = 34.0
    path = f"M{_x(0, n) - half:.1f} {_y(seasons[0].est_woba):.1f}"
    for i in range(n):
        end = _x(i, n) + half if i == n - 1 else (_x(i, n) + _x(i + 1, n)) / 2
        path += f"H{end:.1f}"
        if i < n - 1:
            path += f"V{_y(seasons[i + 1].est_woba):.1f}"
    p = [
        f'<rect width="{W}" height="{H}" fill="{PAPER}"/>',
        f'<rect width="{W}" height="8" fill="{BROWN}"/>',
        f'<text x="{_ML}" y="54" font-size="17" font-weight="700" letter-spacing="3" '
        f'fill="{BROWN}">{_esc(rec.name.upper())} · {seasons[0].year} TO {last.year} · '
        f"EXPECTED AND ACTUAL WOBA</text>",
        f'<image href="{xfriars_logo_uri()}" x="{W - _ML - 150}" y="26" width="150" '
        f'height="{150 * 334 / 1414:.1f}"/>',
        f'<text x="{_ML - 2}" y="112" font-family="Big Shoulders Display" font-weight="800" '
        f'font-size="52" fill="{INK}">EXPECTED WOBA HAD {_esc(surname.upper())} AT '
        f"{rate(last.est_woba)} IN {last.year}. HE GOT {rate(last.woba)}.</text>",
    ]
    for v in (0.25, 0.30, 0.35):
        p.append(
            f'<line x1="{_X0 - 56}" y1="{_y(v):.1f}" x2="{_X1 + 50}" y2="{_y(v):.1f}" '
            f'stroke="rgba(28,23,20,.18)"/><text x="{_X0 - 64}" y="{_y(v) + 5:.1f}" '
            f'text-anchor="end" font-size="14" fill="{TEXT_MUTED}">{rate(v)}</text>'
        )
    p.append(
        f'<path d="{path}" fill="none" stroke="{BROWN}" stroke-width="6" stroke-linejoin="round"/>'
    )
    for i, s in enumerate(seasons):
        small = s.pa < 300
        r = 8 if small else 14
        p.append(
            f'<circle cx="{_x(i, n):.1f}" cy="{_y(s.woba):.1f}" r="{r}" fill="{GOLD}" '
            f'stroke="{BROWN}" stroke-width="3"/>'
        )
        if not small:
            p.append(
                f'<text x="{_x(i, n):.1f}" y="{_y(s.woba) - 22:.1f}" text-anchor="middle" '
                f'font-size="14" font-weight="700" fill="{INK}">{rate(s.woba)}</text>'
            )
        if small:
            p.append(
                f'<text x="{_x(i, n):.1f}" y="{_y(s.woba) + 28:.1f}" text-anchor="middle" '
                f'font-size="13" fill="{INK}" opacity="0.75">{s.pa} PA</text>'
            )
        p.append(
            f'<text x="{_x(i, n):.1f}" y="{_Y1 + 40}" text-anchor="middle" font-size="16" '
            f'font-weight="600" fill="{INK}">{s.year}</text>'
        )
    px = _x(peak_i, n)
    p.append(
        f'<text x="{px:.1f}" y="{_y(peak.est_woba) + 28:.1f}" text-anchor="middle" '
        f'font-size="15" font-weight="700" fill="{INK}">{rate(peak.est_woba)}</text>'
    )
    p.append(
        f'<text x="628" y="224" font-family="Rock Salt" font-size="16" fill="{_PEN}">'
        f"expected fell</text>"
        f'<text x="628" y="248" font-family="Rock Salt" font-size="16" fill="{_PEN}">'
        f"since the peak</text>"
        f'<path d="M640 256 C 634 268, 640 278, 645 290" fill="none" stroke="{_PEN}" '
        f'stroke-width="2.5" stroke-linecap="round"/>'
    )
    p.append(
        f'<text x="{_RX}" y="204" font-size="14" font-weight="700" letter-spacing="1.6" '
        f'fill="{BROWN}">EXPECTED, {last.year}</text>'
    )
    p.append(numeral(_RX, 270, rate(last.est_woba), 68))
    p.append(
        f'<text x="{_RX}" y="318" font-size="14" font-weight="700" letter-spacing="1.6" '
        f'fill="{BROWN}">ACTUAL, {last.year}</text>'
    )
    p.append(numeral(_RX, 384, rate(last.woba), 68))
    p.append(
        f'<text x="{_RX}" y="440" font-family="Rock Salt" font-size="20" fill="{_PEN}">'
        f"landed {rate(last.under)} under</text>"
    )
    p.append(
        f'<text x="{_ML}" y="548" font-size="16" fill="{INK}" opacity="0.8">'
        f"The line is expected wOBA, from how hard and at what angle he hit each ball. "
        f"The ball is actual wOBA. Small balls are shorter seasons.</text>"
        f'<line x1="{_ML}" y1="580" x2="{W - _ML}" y2="580" stroke="rgba(28,23,20,.18)"/>'
        f'<text x="{_ML}" y="606" font-size="13" letter-spacing="0.8" fill="{TEXT_MUTED}">'
        f"SOURCE: {_esc(rec.sources[0].upper())} · THROUGH {month_day(rec.through).upper()}</text>"
        f'<text x="{W - _ML}" y="606" text-anchor="end" font-size="14" fill="{TEXT_MUTED}">'
        f'<tspan fill="{BROWN}" font-weight="700">@xFriars</tspan>'
        " · SD BASEBALL INTELLIGENCE</text>"
    )
    return (
        f'<svg viewBox="0 0 {W} {H}" width="{W}" height="{H}" xmlns="http://www.w3.org/2000/svg" '
        f'font-family="Space Grotesk,sans-serif" role="img" '
        f'aria-label="{_esc(rec.name)} expected and actual wOBA by season">' + "".join(p) + "</svg>"
    )


def alt_text(rec: BounceCase) -> str:
    """Alt text built only from numbers in the record."""
    seasons = rec.seasons
    last = seasons[-1]
    return (
        f"A stepped line of {rec.name}'s expected wOBA with his actual wOBA as a ball for each "
        f"season from {seasons[0].year} to {last.year}. In {last.year} expected wOBA was "
        f"{rate(last.est_woba)} and actual wOBA was {rate(last.woba)}, "
        f"{rate(last.under)} under."
    )


def render_case_card(rec: BounceCase, out: Path) -> Path:
    """Render the card to ``out`` (a .png path) after auditing every drawn number."""
    return render_svg(compose(rec), facts_of(rec), out)
