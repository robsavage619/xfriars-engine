"""Render the ball ledger's lead figure to a 1200x630 share card: a scatter of similar hitters.

Across is a hitter's balls rated under the cut, up is his hits on them; the subject is the
gold dot. Every number and name is in the exported ledger record.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from padres_analytics.render.chase_card import _ML, _PEN, H, W
from padres_analytics.render.og_card import month_day, render_svg
from padres_analytics.render.story_infographic import _esc, xfriars_logo_uri
from padres_analytics.render.tokens import BROWN, GOLD, INK, PAPER, TEXT_MUTED

if TYPE_CHECKING:
    from padres_analytics.export.ledger import Ledger, Peers

_AX0, _AX1 = 96, 1090
_Y0, _Y1 = 214, 470


def _cut(rec: Ledger) -> str:
    return f"{rec.weak_xwoba:.3f}".removeprefix("0")


def _peers(rec: Ledger) -> Peers:
    if rec.peers is None:
        raise ValueError("ledger card needs the peer comparison")
    return rec.peers


def _tick_values(lo: int, hi: int, step: int) -> list[int]:
    return list(range(-(-lo // step) * step, hi + 1, step))


def _axes(rec: Ledger) -> tuple[int, int, int]:
    peers = _peers(rec)
    bs = [rec.weak_balls, *peers.peer_weak_balls]
    hs = [peers.weak_hits, *peers.peer_weak_hits]
    return (min(bs) // 10 * 10 - 10, -(-max(bs) // 10) * 10 + 10, -(-max(hs) // 5) * 5)


def facts_of(rec: Ledger) -> dict[str, Any]:
    """The record plus the strings the card prints from its stored values."""
    peers = _peers(rec)
    b_lo, b_hi, h_hi = _axes(rec)
    shown = [_cut(rec), str(peers.peer_band_percent)]
    shown += [str(v) for v in _tick_values(b_lo, b_hi, 50)] + [
        str(v) for v in range(0, h_hi + 1, 10)
    ]
    return {**rec.model_dump(mode="json"), "shown": shown}


def _more(rec: Ledger) -> str:
    """The page's wording for how many similar hitters had more hits."""
    peers = _peers(rec)
    k = peers.peers_with_more_hits
    if k == 0:
        return f"Of {peers.peers} similar hitters, none had more."
    if k == 1:
        who = peers.peer_names[peers.peer_weak_hits.index(max(peers.peer_weak_hits))]
        return f"Of {peers.peers} similar hitters, only {who} had more."
    return f"Of {peers.peers} similar hitters, {k} had more."


def compose(rec: Ledger) -> str:
    """Compose the card SVG from an exported ledger record."""
    peers = _peers(rec)
    cut = _cut(rec)
    surname = rec.name.split()[-1]
    b_lo, b_hi, h_hi = _axes(rec)

    def x(b: float) -> float:
        return _AX0 + (b - b_lo) / (b_hi - b_lo) * (_AX1 - _AX0)

    def y(h: float) -> float:
        return _Y1 - h / h_hi * (_Y1 - _Y0)

    mx, my = x(rec.weak_balls), y(peers.weak_hits)
    p = [
        f'<rect width="{W}" height="{H}" fill="{PAPER}"/>',
        f'<rect width="{W}" height="8" fill="{BROWN}"/>',
        f'<text x="{_ML}" y="54" font-size="17" font-weight="700" letter-spacing="3" '
        f'fill="{BROWN}">{_esc(rec.name.upper())} · {rec.season} · '
        f"BALLS UNDER {cut} EXPECTED wOBA</text>",
        f'<image href="{xfriars_logo_uri()}" x="{W - _ML - 150}" y="26" width="150" '
        f'height="{150 * 334 / 1414:.1f}"/>',
        f'<text x="{_ML - 2}" y="112" font-family="Big Shoulders Display" font-weight="800" '
        f'font-size="52" fill="{INK}">{peers.weak_hits} HITS ON WEAKLY HIT BALLS.</text>',
        f'<text x="{_ML}" y="152" font-size="22" fill="{INK}">{_esc(_more(rec))}</text>',
    ]
    for v in range(0, h_hi + 1, 10):
        p.append(
            f'<line x1="{_AX0}" y1="{y(v):.1f}" x2="{_AX1}" y2="{y(v):.1f}" '
            f'stroke="rgba(28,23,20,.18)"/><text x="{_AX0 - 10}" y="{y(v) + 5:.1f}" '
            f'text-anchor="end" font-size="18" fill="{TEXT_MUTED}">{v}</text>'
        )
    for v in _tick_values(b_lo, b_hi, 50):
        p.append(
            f'<text x="{x(v):.1f}" y="{_Y1 + 28}" text-anchor="middle" font-size="18" '
            f'fill="{TEXT_MUTED}">{v}</text>'
        )
    p.append(
        f'<text x="{_AX0}" y="{_Y0 - 14}" font-size="20" font-weight="600" '
        f'fill="{BROWN}">hits on them ↑</text>'
        f'<text x="{_AX1}" y="{_Y1 + 56}" text-anchor="end" font-size="20" font-weight="600" '
        f'fill="{BROWN}">weakly hit balls →</text>'
    )
    for b, h in zip(peers.peer_weak_balls, peers.peer_weak_hits, strict=True):
        p.append(
            f'<circle cx="{x(b):.1f}" cy="{y(h):.1f}" r="5" fill="#857868" fill-opacity="0.8"/>'
        )
    p.append(
        f'<circle cx="{mx:.1f}" cy="{my:.1f}" r="10" fill="{PAPER}"/>'
        f'<circle cx="{mx:.1f}" cy="{my:.1f}" r="8" fill="{GOLD}" stroke="{INK}" '
        f'stroke-width="2.5"/>'
        f'<text x="{mx - 20:.1f}" y="{my + 8:.1f}" text-anchor="end" '
        f'font-family="Big Shoulders Display" font-weight="800" font-size="30" '
        f'fill="{INK}">{_esc(surname)}: {peers.weak_hits} hits on {rec.weak_balls} '
        f"weak balls</text>"
    )
    if peers.peers_with_more_hits == 1:
        i = peers.peer_weak_hits.index(max(peers.peer_weak_hits))
        name, tx, ty = peers.peer_names[i], x(peers.peer_weak_balls[i]), y(peers.peer_weak_hits[i])
        p.append(
            f'<text x="{tx + 14:.1f}" y="{ty + 7:.1f}" font-size="20" font-weight="700" '
            f'fill="{INK}">{_esc(name)} {peers.peer_weak_hits[i]}</text>'
            f'<text x="{tx - 40:.1f}" y="{ty - 30:.1f}" text-anchor="end" '
            f'font-family="Rock Salt" font-size="18" fill="{_PEN}">'
            f"only {_esc(name.split()[-1])} is higher</text>"
            f'<path d="M{tx - 32:.1f} {ty - 34:.1f} C {tx - 18:.1f} {ty - 30:.1f}, '
            f'{tx - 10:.1f} {ty - 24:.1f}, {tx - 5:.1f} {ty - 13:.1f}" fill="none" '
            f'stroke="{_PEN}" stroke-width="2.5" stroke-linecap="round"/>'
        )
    p.append(
        f'<text x="{_ML}" y="548" font-size="16" fill="{INK}" opacity="0.8">'
        f"Each dot is a hitter within {peers.peer_band_percent} percent of his balls in play. "
        f"Contact quality only. The data does not say why.</text>"
        f'<line x1="{_ML}" y1="568" x2="{W - _ML}" y2="568" stroke="rgba(28,23,20,.18)"/>'
        f'<text x="{_ML}" y="596" font-size="13" letter-spacing="0.8" fill="{TEXT_MUTED}">'
        f"SOURCE: {_esc(rec.sources[0].upper())} · THROUGH {month_day(rec.through).upper()}</text>"
        f'<text x="{W - _ML}" y="596" text-anchor="end" font-size="14" fill="{TEXT_MUTED}">'
        f'<tspan fill="{BROWN}" font-weight="700">@xFriars</tspan>'
        " · SD BASEBALL INTELLIGENCE</text>"
    )
    return (
        f'<svg viewBox="0 0 {W} {H}" width="{W}" height="{H}" xmlns="http://www.w3.org/2000/svg" '
        f'font-family="Space Grotesk,sans-serif" role="img" '
        f'aria-label="{_esc(rec.name)} hits on weakly hit balls against similar hitters">'
        + "".join(p)
        + "</svg>"
    )


def alt_text(rec: Ledger) -> str:
    """Alt text built only from numbers in the record."""
    peers = _peers(rec)
    return (
        f"A scatter of {rec.season} hitters: balls rated under {_cut(rec)} across, hits on them "
        f"up. {rec.name} is the gold dot at {peers.weak_hits} hits on {rec.weak_balls} such "
        f"balls. {_more(rec)}"
    )


def render_ledger_card(rec: Ledger, out: Path) -> Path:
    """Render the card to ``out`` (a .png path) after auditing every drawn number."""
    return render_svg(compose(rec), facts_of(rec), out)
