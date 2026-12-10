"""Render the ball ledger's lead figure to a 1200x630 share card: one dot per hitter.

Each dot is a hitter, placed by how many hits he had on balls the model rated under the cut;
the subject is the gold dot. Every number is in the exported ledger record.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from padres_analytics.render.chase_card import _ML, _PEN, H, W
from padres_analytics.render.og_card import month_day, numeral, render_svg
from padres_analytics.render.story_infographic import _esc, xfriars_logo_uri
from padres_analytics.render.tokens import BROWN, GOLD, INK, PAPER, TEXT_MUTED

if TYPE_CHECKING:
    from padres_analytics.export.ledger import Ledger

_AX0, _AX1 = 96, 716
_RAIL = 466
_TOP = 196
_RX = 790


def _cut(rec: Ledger) -> str:
    return f"{rec.weak_xwoba:.3f}".removeprefix("0")


def facts_of(rec: Ledger) -> dict[str, Any]:
    """The record plus the strings the card prints from its stored values and constants."""
    peers = rec.peers
    shown = [_cut(rec)]
    if peers:
        shown.append(str(peers.peer_band_percent))
        top = max([*peers.peer_weak_hits, peers.weak_hits])
        shown += [str(c) for c in range(0, top + 1, 5)]
    return {**rec.model_dump(mode="json"), "shown": shown}


def _dek(rec: Ledger) -> str:
    peers = rec.peers
    assert peers is not None
    k = peers.peers_with_as_many_hits
    base = f"{peers.peers} other hitters with a similar number of balls in play"
    if k == 0:
        return f"None of {base} had as many."
    return f"Only {'one' if k == 1 else k} of {base} had as many."


def compose(rec: Ledger) -> str:
    """Compose the card SVG from an exported ledger record."""
    peers = rec.peers
    if peers is None:
        raise ValueError("ledger card needs the peer comparison")
    surname = rec.name.split()[-1]
    cut, pct = _cut(rec), peers.peer_band_percent
    counts = sorted([*peers.peer_weak_hits, peers.weak_hits])
    top = counts[-1]
    stack: dict[int, int] = {}
    levels = []
    for c in counts:
        levels.append(stack.get(c, 0))
        stack[c] = stack.get(c, 0) + 1
    r = min(8.0, ((_RAIL - _TOP) / max(stack.values()) - 1) / 2)

    def x(c: int) -> float:
        return _AX0 + c / top * (_AX1 - _AX0)

    me = max(i for i, c in enumerate(counts) if c == peers.weak_hits)
    p = [
        f'<rect width="{W}" height="{H}" fill="{PAPER}"/>',
        f'<rect width="{W}" height="8" fill="{BROWN}"/>',
        f'<text x="{_ML}" y="54" font-size="17" font-weight="700" letter-spacing="3" '
        f'fill="{BROWN}">{_esc(rec.name.upper())} · {rec.season} · HITS ON WEAK CONTACT</text>',
        f'<image href="{xfriars_logo_uri()}" x="{W - _ML - 150}" y="26" width="150" '
        f'height="{150 * 334 / 1414:.1f}"/>',
        f'<text x="{_ML - 2}" y="112" font-family="Big Shoulders Display" font-weight="800" '
        f'font-size="52" fill="{INK}">{_esc(surname.upper())} HAD {peers.weak_hits} HITS ON '
        f"BALLS RATED UNDER {cut}.</text>",
        f'<text x="{_ML}" y="152" font-size="22" fill="{INK}">{_esc(_dek(rec))}</text>',
        f'<line x1="{_AX0}" y1="{_RAIL}" x2="{_AX1}" y2="{_RAIL}" stroke="{INK}"/>',
    ]
    for c in range(0, top + 1, 5):
        p.append(
            f'<line x1="{x(c):.1f}" y1="{_RAIL}" x2="{x(c):.1f}" y2="{_RAIL + 6}" stroke="{INK}"/>'
            f'<text x="{x(c):.1f}" y="{_RAIL + 24}" text-anchor="middle" font-size="14" '
            f'fill="{INK}">{c}</text>'
        )
    p.append(
        f'<text x="{_AX0}" y="{_RAIL + 48}" font-size="13" fill="{TEXT_MUTED}">'
        f"Hits on balls rated under {cut}, {rec.season} regular season. "
        f"Each dot is one hitter.</text>"
    )
    for i, (c, lv) in enumerate(zip(counts, levels, strict=True)):
        cy = _RAIL - r - 1 - lv * (2 * r + 1)
        if i == me:
            p.append(
                f'<circle cx="{x(c):.1f}" cy="{cy:.1f}" r="{r + 3:.1f}" fill="{GOLD}" '
                f'stroke="{INK}" stroke-width="2.5"/>'
            )
        else:
            p.append(f'<circle cx="{x(c):.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="#857868"/>')
    mx = x(peers.weak_hits)
    my = _RAIL - r - 1 - levels[me] * (2 * r + 1)
    p.append(
        f'<text x="{mx - 14:.1f}" y="{my - 44:.1f}" text-anchor="end" font-family="Rock Salt" '
        f'font-size="20" fill="{_PEN}">{_esc(surname)}</text>'
        f'<path d="M{mx - 10:.1f} {my - 40:.1f} C {mx - 2:.1f} {my - 32:.1f}, {mx:.1f} '
        f'{my - 24:.1f}, {mx:.1f} {my - r - 8:.1f}" fill="none" stroke="{_PEN}" '
        f'stroke-width="2.5" stroke-linecap="round"/>'
    )
    p.append(
        f'<text x="{_RX}" y="224" font-size="14" font-weight="700" letter-spacing="1.6" '
        f'fill="{BROWN}">HITS UNDER {cut}</text>'
    )
    p.append(numeral(_RX, 290, str(peers.weak_hits), 68))
    p.append(
        f'<text x="{_RX}" y="342" font-size="14" font-weight="700" letter-spacing="1.6" '
        f'fill="{BROWN}">OTHER HITTERS WHO MATCHED HIM</text>'
    )
    p.append(numeral(_RX, 408, f"{peers.peers_with_as_many_hits} of {peers.peers}", 68))
    p.append(
        f'<text x="{_RX}" y="452" font-size="16" font-weight="600" fill="{BROWN}">'
        f"Contact quality only.</text>"
        f'<text x="{_RX}" y="476" font-size="16" font-weight="600" fill="{BROWN}">'
        f"The data does not say why.</text>"
    )
    p.append(
        f'<text x="{_ML}" y="560" font-size="16" fill="{INK}" opacity="0.8">'
        f"Under {cut} on Baseball Savant's expected wOBA is a weakly hit ball. The others are "
        f"hitters within {pct} percent of his balls in play.</text>"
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
        f'aria-label="{_esc(rec.name)} hits on weakly hit balls against other hitters">'
        + "".join(p)
        + "</svg>"
    )


def alt_text(rec: Ledger) -> str:
    """Alt text built only from numbers in the record."""
    peers = rec.peers
    assert peers is not None
    cut = _cut(rec)
    return (
        f"A dot for each hitter, placed by hits on balls rated under "
        f"{cut} in {rec.season}. {rec.name} is the gold dot at {peers.weak_hits}. "
        f"{peers.peers_with_as_many_hits} of the other {peers.peers} had as many."
    )


def render_ledger_card(rec: Ledger, out: Path) -> Path:
    """Render the card to ``out`` (a .png path) after auditing every drawn number."""
    return render_svg(compose(rec), facts_of(rec), out)
