"""The README's four custom visuals, drawn in the paper house style.

Every figure printed here is one the repo already states (DECISIONS.md, docs/evaluation.md,
the coverage windows in CLAUDE.md). They are constants, not data, so each is asserted
against its source text in ``tests/test_readme_visuals.py``. Decoration is seeded, so the
same constants always draw the same picture. Run ``python -m padres_analytics.render.readme_visuals``
to redraw all four into ``cards/``.
"""

# ruff: noqa: E501

from __future__ import annotations

import math
import random
from collections.abc import Callable
from itertools import pairwise
from pathlib import Path

from padres_analytics.render.cards import _html_to_png
from padres_analytics.render.story_infographic import _esc, xfriars_logo_uri
from padres_analytics.render.tokens import (
    BIG_SHOULDERS_TTF,
    BROWN,
    BROWN_DIM,
    GOLD,
    HOT,
    INK,
    PAPER,
    ROCK_SALT_TTF,
    SPACE_GROTESK_TTF,
)

W = 1800
_PEN = "#7A5206"
_ML = 90

# Facts, each checked against DECISIONS.md or docs/evaluation.md by the tests.
LUCK = {"hitters": 291, "rose": 210, "rose_pct": 72, "gap": 0.024, "control_pct": 75,
        "control": 0.022, "edge": 0.002, "floor": 0.010}  # fmt: skip
BITS = {"found": 3.3, "search": 5.2, "pairs": 36}
WINDOWS = {"bwar": 1871, "retro_from": 1880, "retro_to": 2009, "api": 2010, "statcast": 2015}


def _rate(v: float, sign: bool = False) -> str:
    """Format a wOBA move the way the cards do: no leading zero."""
    s = f"{abs(v):.3f}".lstrip("0")
    return ("+" if sign and v >= 0 else "") + s


def _head(kicker: str, title: str, h: int, source: str) -> list[str]:
    """Shared frame: paper, brown rule, kicker, title, logo, footer."""
    logo_w = 230
    return [
        f'<rect width="{W}" height="{h}" fill="{PAPER}"/>',
        f'<rect width="{W}" height="10" fill="{BROWN}"/>',
        f'<text x="{_ML}" y="74" font-size="28" font-weight="700" letter-spacing="5" '
        f'fill="{BROWN}">{_esc(kicker)}</text>',
        f'<text x="{_ML - 3}" y="170" font-family="Big Shoulders Display" font-weight="800" '
        f'font-size="96" fill="{INK}">{_esc(title)}</text>',
        f'<image href="{xfriars_logo_uri()}" x="{W - _ML - logo_w}" y="40" width="{logo_w}" '
        f'height="{logo_w * 334 / 1414:.1f}"/>',
        f'<line x1="{_ML}" y1="{h - 74}" x2="{W - _ML}" y2="{h - 74}" '
        f'stroke="rgba(28,23,20,.18)" stroke-width="2"/>',
        f'<text x="{_ML}" y="{h - 30}" font-size="24" letter-spacing="1.5" '
        f'fill="{BROWN_DIM}">{_esc(source)}</text>',
        f'<text x="{W - _ML}" y="{h - 30}" text-anchor="end" font-size="26" fill="{BROWN_DIM}">'
        f'<tspan fill="{BROWN}" font-weight="700">@xFriars</tspan> · SD BASEBALL INTELLIGENCE</text>',
    ]


def _numeral(x: float, y: float, text: str, size: int, anchor: str = "start") -> str:
    """Big figure in two inks: gold fill printed a few pixels off a brown outline."""
    common = (
        f'x="{x}" text-anchor="{anchor}" font-family="Big Shoulders Display" '
        f'font-weight="800" font-size="{size}"'
    )
    return (
        f'<text {common} y="{y + 5}" dx="-5" fill="{GOLD}">{_esc(text)}</text>'
        f'<text {common} y="{y}" fill="none" stroke="{BROWN}" stroke-width="2.4" '
        f'stroke-linejoin="round">{_esc(text)}</text>'
    )


def _pen(x: float, y: float, text: str, size: int = 38, anchor: str = "start") -> str:
    return (
        f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-family="Rock Salt" '
        f'font-size="{size}" fill="{_PEN}">{_esc(text)}</text>'
    )


def _grain(h: int) -> str:
    """Faint paper grain over the whole card. Pure decoration."""
    return (
        '<filter id="g" x="0" y="0" width="100%" height="100%">'
        '<feTurbulence type="fractalNoise" baseFrequency=".9" numOctaves="2" seed="7"/>'
        '<feColorMatrix values="0 0 0 0 .11  0 0 0 0 .09  0 0 0 0 .08  0 0 0 .075 0"/></filter>'
        f'<rect width="{W}" height="{h}" filter="url(#g)" pointer-events="none"/>'
    )


def _wobble(pts: list[tuple[float, float]], seed: int, amp: float = 3.0) -> str:
    """A closed path through ``pts`` whose long edges drift a little, like a pen line."""
    rng = random.Random(seed)
    d = f"M{pts[0][0]:.1f} {pts[0][1]:.1f}"
    for a, b in zip(pts, pts[1:] + pts[:1], strict=True):
        mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
        d += (
            f" Q{mx + rng.uniform(-amp, amp):.1f} {my + rng.uniform(-amp, amp):.1f} "
            f"{b[0]:.1f} {b[1]:.1f}"
        )
    return d


# --------------------------------------------------------------------------- gauntlet

_H = 1020
_HOME, _B1, _B2, _B3 = (900, 820), (1390, 560), (900, 300), (410, 560)
_CENTER = (900, 570)
# (title, subtitle, is_gate). Index 0 is the batter's box; 9 scores at home.
_STAGES = [
    ("Ingest", "MLB, Savant, Retrosheet", False),
    ("Detect and scan", "38 detectors", False),
    ("Statistical gates", "shrink samples, cap false hits", True),
    ("Interest score", "how rare, minus the search", False),
    ("Study and story", "a lead gets decomposed", False),
    ("Render", "Playwright to PNG", False),
    ("Digit audit, scope guard", "one mismatch aborts", True),
    ("Referee", "five lenses, any BLOCK", True),
    ("The Board", "a person approves", True),
    ("Post", "command line only", False),
]


_STATION_T = {1: 0.08, 2: 0.17, 3: 0.33, 4: 0.42, 5: 0.58, 6: 0.67, 7: 0.83, 8: 0.92}


def _along(t: float) -> tuple[float, float]:
    """Point at fraction ``t`` of the way around home, first, second, third, home."""
    loop = [_HOME, _B1, _B2, _B3, _HOME]
    lens = [math.dist(a, b) for a, b in pairwise(loop)]
    d = (t % 1.0) * sum(lens) if t < 1 else sum(lens)
    for (a, b), n in zip(pairwise(loop), lens, strict=True):
        if d <= n:
            return a[0] + (b[0] - a[0]) * d / n, a[1] + (b[1] - a[1]) * d / n
        d -= n
    return _HOME


def _station_label(i: int, x: float, y: float) -> str:
    title, sub, _ = _STAGES[i]
    if i == 0:
        ax, ay, anchor = x, y + 76, "middle"
    elif i == 9:
        ax, ay, anchor = x + 96, y + 44, "start"
    else:
        dx, dy = x - _CENTER[0], y - _CENTER[1]
        n = math.hypot(dx, dy) or 1
        ax, ay = x + dx / n * 84, y + dy / n * 84 + (10 if dy > -40 else -2)
        anchor = "start" if dx > 80 else "end" if dx < -80 else "middle"
        if abs(dx) <= 80 and dy < 0:
            ay -= 22
    return (
        f'<text x="{ax:.1f}" y="{ay:.1f}" text-anchor="{anchor}" font-size="34" '
        f'font-weight="700" fill="{INK}">{_esc(title)}</text>'
        f'<text x="{ax:.1f}" y="{ay + 36:.1f}" text-anchor="{anchor}" font-size="28" '
        f'fill="{INK}" opacity=".82">{_esc(sub)}</text>'
    )


def compose_gauntlet() -> str:
    """The claim runs the bases: ten stations, four gates, two outs and one score."""
    p = _head("THE GAUNTLET", "EVERY CLAIM RUNS THE BASES", _H, "SOURCE: THE ENGINE'S OWN PIPELINE")
    p.append(
        f'<path d="{_wobble([_HOME, _B1, _B2, _B3], 11)}" fill="#EFE8D6" stroke="{BROWN}" '
        f'stroke-width="7" stroke-linejoin="round"/>'
    )
    p.append(
        f'<path d="{_wobble([_HOME, _B1, _B2, _B3], 12, 2)}" fill="none" stroke="{GOLD}" '
        f'stroke-width="3" stroke-dasharray="3 16" stroke-linecap="round"/>'
    )
    for bx, by in (_B1, _B2, _B3):
        p.append(
            f'<rect x="{bx - 20}" y="{by - 20}" width="40" height="40" fill="{PAPER}" '
            f'stroke="{BROWN}" stroke-width="5" transform="rotate(45 {bx} {by})"/>'
        )
    hx, hy = _HOME
    p.append(
        f'<path d="M{hx - 34} {hy - 22} H{hx + 34} V{hy + 6} L{hx} {hy + 34} L{hx - 34} {hy + 6} Z" '
        f'fill="{PAPER}" stroke="{BROWN}" stroke-width="5" stroke-linejoin="round"/>'
    )
    pos: dict[int, tuple[float, float]] = {0: (hx - 120, hy + 2), 9: (hx, hy + 6)}
    for k in range(1, 9):
        pos[k] = _along(_STATION_T[k])
    for i, (x, y) in pos.items():
        gate = _STAGES[i][2]
        if gate:
            p.append(
                f'<rect x="{x - 30}" y="{y - 30}" width="60" height="60" fill="{GOLD}" '
                f'stroke="{BROWN}" stroke-width="6" transform="rotate(45 {x} {y})"/>'
            )
        elif i != 9:
            p.append(
                f'<circle cx="{x:.1f}" cy="{y:.1f}" r="22" fill="{PAPER}" stroke="{BROWN}" '
                f'stroke-width="5"/>'
            )
        if i != 9:
            p.append(
                f'<text x="{x:.1f}" y="{y + 10:.1f}" text-anchor="middle" '
                f'font-family="Big Shoulders Display" font-weight="800" font-size="30" '
                f'fill="{INK}">{i}</text>'
            )
        p.append(_station_label(i, x, y))
    # direction of play: chevrons along the first leg
    ux, uy = _B1[0] - _HOME[0], _B1[1] - _HOME[1]
    n = math.hypot(ux, uy)
    ux, uy = ux / n, uy / n
    for t in (0.04, 0.125, 0.21):
        cx, cy = _along(t)
        p.append(
            f'<path d="M{cx - ux * 14 - uy * 12:.1f} {cy - uy * 14 + ux * 12:.1f} '
            f"L{cx + ux * 10:.1f} {cy + uy * 10:.1f} "
            f'L{cx - ux * 14 + uy * 12:.1f} {cy - uy * 14 - ux * 12:.1f}" fill="none" '
            f'stroke="{BROWN}" stroke-width="5" stroke-linecap="round" stroke-linejoin="round"/>'
        )
    # outs and the score
    for tag, key in (("A", 1), ("B", 4)):
        x, y = pos[key]
        p.append(
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="36" fill="none" stroke="{HOT}" '
            f'stroke-width="6" stroke-dasharray="12 7"/>'
            f'<circle cx="{x + 30:.1f}" cy="{y - 30:.1f}" r="18" fill="{HOT}"/>'
            f'<text x="{x + 30:.1f}" y="{y - 21:.1f}" text-anchor="middle" '
            f'font-family="Big Shoulders Display" font-weight="800" font-size="26" '
            f'fill="{PAPER}">{tag}</text>'
        )
    p.append(
        f'<circle cx="{hx + 4}" cy="{hy - 6}" r="58" fill="none" stroke="{GOLD}" stroke-width="7"/>'
        f'<circle cx="{hx + 4}" cy="{hy - 6}" r="24" fill="{GOLD}" stroke="{BROWN}" '
        f'stroke-width="4"/>'
        f'<text x="{hx + 4}" y="{hy + 5}" text-anchor="middle" font-family="Big Shoulders Display" '
        f'font-weight="800" font-size="32" fill="{INK}">C</text>'
    )
    # the three runners, in the middle of the infield
    rows = (
        (HOT, "A", "OUT at the subject check", "Aaron Judge as Padres HR leader"),
        (HOT, "B", "OUT at the control", "+.024 rebound, +.002 against its control"),
        (GOLD, "C", "SAFE, no real difference", "Chase rate card, posted anyway"),
    )
    y0 = 470
    for k, (col, tag, head, sub) in enumerate(rows):
        y = y0 + k * 88
        p.append(
            f'<circle cx="662" cy="{y - 10}" r="22" fill="{col}" stroke="{BROWN}" '
            f'stroke-width="{4 if col == GOLD else 0}"/>'
            f'<text x="662" y="{y + 1}" text-anchor="middle" font-family="Big Shoulders Display" '
            f'font-weight="800" font-size="30" fill="{PAPER if col == HOT else INK}">{tag}</text>'
            f'<text x="706" y="{y}" font-size="30" font-weight="700" fill="{INK}">{_esc(head)}</text>'
            f'<text x="706" y="{y + 33}" font-size="25" fill="{BROWN}">{_esc(sub)}</text>'
        )
    p.append(_pen(_ML, 252, "an out is the system working.", 42))
    for ly, kind, text in (
        (318, "gate", "gate: must be cleared"),
        (362, "out", "a claim thrown out"),
    ):
        if kind == "gate":
            p.append(
                f'<rect x="{_ML + 6}" y="{ly - 26}" width="26" height="26" fill="{GOLD}" '
                f'stroke="{BROWN}" stroke-width="4" transform="rotate(45 {_ML + 19} {ly - 13})"/>'
            )
        else:
            p.append(f'<circle cx="{_ML + 19}" cy="{ly - 12}" r="14" fill="{HOT}"/>')
        p.append(
            f'<text x="{_ML + 54}" y="{ly}" font-size="28" fill="{INK}" opacity=".85">{text}</text>'
        )
    p.append(_grain(_H))
    return _svg(p, _H, "A claim running the bases through ten stations, four of them gates")


# ------------------------------------------------------------------------ luck reversal

_LH = 900


def compose_luck() -> str:
    """Two bars from zero: the gap cohort's rebound against its control, and the bar a story must clear."""
    p = _head(
        "WHAT THE CONTROL FOUND",
        "THE REBOUND WAS MOSTLY REGRESSION",
        _LH,
        "SOURCE: BASEBALL SAVANT EXPECTED STATS · THE ENGINE'S COMPS STUDY",
    )
    x0, per = 330, 1000 / 0.036
    xs = lambda v: x0 + v * per  # noqa: E731
    top, low = 330, 560
    ay = 690
    rows = (
        (top, f"wOBA ran below xwOBA: {LUCK['hitters']} hitters", f"{LUCK['rose']} of them ({LUCK['rose_pct']}%) rose next season", LUCK["gap"], BROWN),
        (low, "Matched on wOBA, no gap", f"{LUCK['control_pct']}% rose next season", LUCK["control"], "#8A6A4A"),
    )  # fmt: skip
    p.append(
        f'<line x1="{x0}" y1="{ay}" x2="{xs(0.030):.0f}" y2="{ay}" stroke="{INK}" stroke-width="3"/>'
    )
    for v in (0.0, 0.01, 0.02, 0.03):
        p.append(
            f'<line x1="{xs(v):.0f}" y1="{ay}" x2="{xs(v):.0f}" y2="{ay + 12}" stroke="{INK}" '
            f'stroke-width="3"/><text x="{xs(v):.0f}" y="{ay + 46}" text-anchor="middle" '
            f'font-size="28" fill="{INK}">{"0" if v == 0 else _rate(v, True)}</text>'
        )
    p.append(
        f'<text x="{x0}" y="{ay + 90}" font-size="28" fill="{BROWN}">'
        f"Average change in wOBA the next season</text>"
    )
    for cy, head, sub, val, col in rows:
        p.append(
            f'<text x="{_ML}" y="{cy - 78}" font-size="34" font-weight="700" fill="{INK}">{_esc(head)}</text>'
            f'<text x="{_ML}" y="{cy - 38}" font-size="30" fill="{INK}" opacity=".85">{_esc(sub)}</text>'
            f'<rect x="{x0}" y="{cy - 22}" width="{xs(val) - x0:.1f}" height="70" fill="{col}"/>'
            f'<text x="{x0 + 22}" y="{cy + 30}" font-family="Big Shoulders Display" '
            f'font-weight="800" font-size="64" fill="{PAPER}">{_rate(val, True)}</text>'
        )
    # what a story must clear: .010 beyond the control, drawn from where the control ends
    gx0, gx1, gx2 = xs(LUCK["control"]), xs(LUCK["gap"]), xs(LUCK["control"] + LUCK["floor"])
    p.append(
        f'<rect x="{gx0:.1f}" y="{top - 22}" width="{gx2 - gx0:.1f}" height="70" fill="none" '
        f'stroke="{_PEN}" stroke-width="4" stroke-dasharray="12 9"/>'
        f'<rect x="{gx0:.1f}" y="{top - 22}" width="{gx1 - gx0:.1f}" height="70" fill="{GOLD}" '
        f'stroke="{BROWN}" stroke-width="3"/>'
    )
    p.append(_pen(gx0, top - 46, "a story needs", 30))
    p.append(
        f'<text x="{gx0 + 285:.1f}" y="{top - 46}" font-family="Big Shoulders Display" '
        f'font-weight="800" font-size="54" fill="{_PEN}">{_rate(LUCK["floor"], True)}</text>'
    )
    p.append(
        f'<path d="M{(gx0 + gx1) / 2:.1f} {top + 62} V{top + 100}" fill="none" stroke="{_PEN}" '
        f'stroke-width="3.5" stroke-linecap="round"/>'
    )
    p.append(_numeral(gx0 - 60, top + 205, _rate(LUCK["edge"], True), 110, "start"))
    p.append(_pen(gx0 + 215, top + 175, "the real edge", 34))
    p.append(_grain(_LH))
    return _svg(
        p, _LH, "Bars of next-season wOBA change: gap cohort, control, and the small difference"
    )


# ------------------------------------------------------------------------- coverage

_CH = 900
_Y0, _Y1 = 1871, 2026


def compose_coverage() -> str:
    """Four sources on one year axis: each claim is only as old as the source under it."""
    p = _head("COVERAGE WINDOWS", "A CLAIM IS ONLY AS OLD AS ITS SOURCE", _CH,
              "SOURCE: BASEBALL REFERENCE, RETROSHEET, MLB STATS API, BASEBALL SAVANT")  # fmt: skip
    a0, a1 = 110, 1690
    x = lambda yr: a0 + (yr - _Y0) / (_Y1 - _Y0) * (a1 - a0)  # noqa: E731
    rows = (
        (282, "bWAR, Baseball Reference", WINDOWS["bwar"], _Y1, "start", "first Padre ever"),
        (402, "Retrosheet transactions", WINDOWS["retro_from"], WINDOWS["retro_to"], "start", "trade history, to 2009"),
        (522, "MLB Stats API", WINDOWS["api"], _Y1, "end", "since 2010"),
        (642, "Statcast and Savant", WINDOWS["statcast"], _Y1, "end", '"since 2015", full stop'),
    )  # fmt: skip
    pat = (
        f'<pattern id="h" width="14" height="14" patternUnits="userSpaceOnUse" '
        f'patternTransform="rotate(45)"><rect width="14" height="14" fill="{PAPER}"/>'
        f'<line x1="0" y1="0" x2="0" y2="14" stroke="{BROWN}" stroke-width="6"/></pattern>'
    )
    p.append(pat)
    for cy, name, s, e, anchor, note in rows:
        bx0, bx1 = x(s), x(e)
        label_x = bx0 if anchor == "start" else bx1
        fill = "url(#h)" if e < _Y1 else BROWN
        p.append(
            f'<text x="{label_x:.1f}" y="{cy - 20}" text-anchor="{anchor}" font-size="34" '
            f'font-weight="700" fill="{INK}">{_esc(name)} · {s}{" to " + str(e) if e < _Y1 else " on"}</text>'
            f'<rect x="{bx0:.1f}" y="{cy}" width="{bx1 - bx0:.1f}" height="46" fill="{fill}" '
            f'stroke="{BROWN}" stroke-width="3"/>'
        )
        px = bx1 + 18 if e < _Y1 else bx0 - 22 if anchor == "end" else bx0 + 26
        if e < _Y1:
            p.append(_pen(bx1, cy - 18, note, 32, "end"))
        elif anchor == "end":
            p.append(_pen(px, cy + 38, note, 32, "end"))
        else:
            p.append(
                f'<text x="{px:.1f}" y="{cy + 33}" font-family="Rock Salt" font-size="30" '
                f'fill="{PAPER}">{_esc(note)}</text>'
            )
    ay = 760
    p.append(f'<line x1="{a0}" y1="{ay}" x2="{a1}" y2="{ay}" stroke="{INK}" stroke-width="3"/>')
    for yr in range(1880, 2001, 20):
        p.append(
            f'<line x1="{x(yr):.1f}" y1="{ay}" x2="{x(yr):.1f}" y2="{ay + 10}" stroke="{INK}" '
            f'stroke-width="3"/><text x="{x(yr):.1f}" y="{ay + 8 + 24}" text-anchor="middle" '
            f'font-size="24" fill="{INK}">{yr}</text>'
        )
    p.append(
        f'<text x="{a1}" y="{ay + 32}" text-anchor="end" font-size="24" font-weight="700" '
        f'fill="{BROWN}">today</text>'
    )
    p.append(_grain(_CH))
    return _svg(p, _CH, "Four data sources on one year axis, from 1871 to today")


# --------------------------------------------------------------------------- bits

_BH = 800


def compose_bits() -> str:
    """The interest score as a ledger: bits found against bits the search explains."""
    p = _head(
        "INTEREST SCORE · BITS OF SURPRISAL",
        "THE SEARCH CAN OUTCOST THE FIND",
        _BH,
        "WORKED EXAMPLE · detect/interest.py · docs/evaluation.md",
    )
    per = 190
    sx = _ML
    z = sx + BITS["search"] * per
    fx = z + BITS["found"] * per
    cy = 360
    p.append(
        f'<rect x="{sx:.1f}" y="{cy}" width="{z - sx:.1f}" height="120" fill="{BROWN}"/>'
        f'<rect x="{z}" y="{cy}" width="{fx - z:.1f}" height="120" fill="{GOLD}" stroke="{BROWN}" '
        f'stroke-width="4"/>'
        f'<line x1="{z}" y1="{cy - 36}" x2="{z}" y2="{cy + 156}" stroke="{INK}" stroke-width="5"/>'
        f'<text x="{z}" y="{cy + 196}" text-anchor="middle" font-size="28" fill="{INK}">0</text>'
    )
    p.append(
        f'<text x="{z - 30}" y="{cy - 50}" text-anchor="end" font-family="Big Shoulders Display" '
        f'font-weight="800" font-size="100" fill="{BROWN}">&#8722;{BITS["search"]}</text>'
    )
    p.append(_numeral(z + 30, cy - 50, f"+{BITS['found']}", 100))
    p.append(
        f'<text x="{sx}" y="{cy + 176}" font-size="36" font-weight="700" fill="{INK}">'
        f"the search: {BITS['pairs']} family pairs</text>"
        f'<text x="{fx:.1f}" y="{cy + 176}" text-anchor="end" font-size="36" font-weight="700" '
        f'fill="{INK}">the find: a top-10% mark</text>'
        f'<text x="{sx}" y="{cy - 50}" font-size="34" fill="{INK}">bits</text>'
    )
    p.append(
        f'<text x="{sx}" y="{cy + 244}" font-size="32" fill="{INK}" opacity=".85">'
        f"Bits measure surprise: the more bits, the rarer the result.</text>"
    )
    p.append(_pen(sx, cy + 316, "so it ranks low.", 44))
    p.append(_grain(_BH))
    return _svg(p, _BH, "A ledger: 3.3 bits found against 5.2 bits that belong to the search")


# ---------------------------------------------------------------------------- output

LAYOUT_CHECK = f"""() => {{
  const bad = [];
  for (const t of document.querySelectorAll('svg text')) {{
    const b = t.getBoundingClientRect();
    if (b.left < 8 || b.right > {W - 8} || b.top < 4) bad.push('text outside: ' + t.textContent.slice(0, 30));
  }}
  return bad;
}}"""


def _svg(parts: list[str], h: int, label: str) -> str:
    return (
        f'<svg viewBox="0 0 {W} {h}" width="{W}" height="{h}" xmlns="http://www.w3.org/2000/svg" '
        f'font-family="Space Grotesk,sans-serif" role="img" aria-label="{_esc(label)}">'
        + "".join(parts)
        + "</svg>"
    )


def _page(svg: str) -> str:
    return (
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


VISUALS: dict[str, tuple[Callable[[], str], int]] = {
    "gauntlet": (compose_gauntlet, _H),
    "luck_reversal": (compose_luck, _LH),
    "coverage": (compose_coverage, _CH),
    "interest_ledger": (compose_bits, _BH),
}


def render_all(out_dir: Path) -> list[Path]:
    """Draw every README visual into ``out_dir`` and return the PNG paths."""
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for name, (compose, h) in VISUALS.items():
        out = out_dir / f"{name}.png"
        _html_to_png(_page(compose()), out, W, h, check=LAYOUT_CHECK)
        paths.append(out)
    return paths


if __name__ == "__main__":
    for path in render_all(Path("cards")):
        print(path)
