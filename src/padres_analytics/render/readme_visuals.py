"""Two explanatory visuals, drawn in the paper house style.

Every figure printed here is one the repo already states (DECISIONS.md, docs/evaluation.md,
the coverage windows in CLAUDE.md). They are constants, not data, so each is asserted
against its source text in ``tests/test_readme_visuals.py``. Decoration is seeded, so the
same constants always draw the same picture. Run ``python -m padres_analytics.render.readme_visuals``
to redraw both into ``cards/``.
"""

# ruff: noqa: E501

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from padres_analytics.render.cards import _html_to_png
from padres_analytics.render.story_infographic import _esc, xfriars_logo_uri
from padres_analytics.render.tokens import (
    BIG_SHOULDERS_TTF,
    BROWN,
    BROWN_DIM,
    GOLD,
    INK,
    PAPER,
    ROCK_SALT_TTF,
    SPACE_GROTESK_TTF,
)

W = 1800
_PEN = "#7A5206"
_ML = 90

# Facts, each checked against docs/evaluation.md or CLAUDE.md by the tests.
BITS = {"found": 3.3, "search": 5.2, "pairs": 36}
WINDOWS = {"bwar": 1871, "retro_from": 1880, "retro_to": 2009, "api": 2010, "statcast": 2015}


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
    "coverage": (compose_coverage, _CH),
    "interest_ledger": (compose_bits, _BH),
}


def render_all(out_dir: Path) -> list[Path]:
    """Draw every visual into ``out_dir`` and return the PNG paths."""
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
