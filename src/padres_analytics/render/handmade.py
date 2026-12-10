"""Hand-made imperfection for the paper cards: marker swipes and small, seeded wobbles.

Decoration only. Nothing here moves a data mark or touches a digit, and every
function is deterministic per seed so the same facts always draw the same card.
"""

from __future__ import annotations

import random
from urllib.parse import quote

_YELLOW = "#FFE14D"
_POOL = "#F2C500"
_CREAM = "#F7F3E8"
_CREAM_POOL = "#E4DCC6"
_CREAM_STREAK = "#D8CFB6"


def _edge(rng: random.Random, y: float, n: int, amp: float) -> list[tuple[float, float]]:
    xs = [300 * i / n for i in range(n + 1)]
    return [(x, y + rng.uniform(-amp, amp)) for x in xs]


def _poly(top: list[tuple[float, float]], bot: list[tuple[float, float]]) -> str:
    pts = top + bot[::-1]
    return " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)


def marker_svg(seed: int, cream: bool = False) -> str:
    """One marker swipe: uneven thickness, ragged ends, a second pass, dry streaks.

    `cream=True` draws an opaque paper-colored swipe for use on a gold plate, where a
    yellow highlighter would vanish.
    """
    fill, pool, streak = (_CREAM, _CREAM_POOL, _CREAM_STREAK) if cream else (_YELLOW, _POOL, "#fff")
    rng = random.Random(seed)
    lean = rng.uniform(-2.5, 2.5)
    a_top = _edge(rng, 14 + lean, 14, 3.0)
    a_bot = _edge(rng, 48 - lean, 14, 3.2)
    a_top[0] = (rng.uniform(0, 7), a_top[0][1])
    a_bot[0] = (rng.uniform(0, 9), a_bot[0][1])
    a_top[-1] = (300 - rng.uniform(0, 8), a_top[-1][1])
    a_bot[-1] = (300 - rng.uniform(0, 10), a_bot[-1][1])
    shift = rng.uniform(2, 6)
    b_top = [(x + rng.uniform(4, 14), y + shift) for x, y in _edge(rng, 18, 10, 2.5)]
    b_bot = [(x - rng.uniform(2, 12), y + shift) for x, y in _edge(rng, 44, 10, 2.5)]
    streaks = []
    for _ in range(rng.randint(4, 7)):
        y = rng.uniform(18, 46)
        x0 = rng.uniform(0, 200)
        x1 = x0 + rng.uniform(30, 110)
        streaks.append(
            f'<line x1="{x0:.1f}" y1="{y:.1f}" x2="{x1:.1f}" y2="{y + rng.uniform(-1.2, 1.2):.1f}" '
            f'stroke="{streak}" stroke-width="{rng.uniform(0.8, 2.2):.1f}" '
            f'stroke-linecap="round" opacity="{rng.uniform(0.3, 0.6):.2f}"/>'
        )
    pools = "".join(
        f'<ellipse cx="{cx:.1f}" cy="31" rx="{rng.uniform(4, 8):.1f}" '
        f'ry="{rng.uniform(13, 17):.1f}" fill="{pool}" opacity="{rng.uniform(0.35, 0.6):.2f}"/>'
        for cx in (rng.uniform(4, 12), 300 - rng.uniform(4, 12))
    )
    op_a, op_b = rng.uniform(0.78, 0.92), rng.uniform(0.4, 0.6)
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 60" preserveAspectRatio="none">'
        f'<polygon points="{_poly(a_top, a_bot)}" fill="{fill}" opacity="{op_a:.2f}"/>'
        f'<polygon points="{_poly(b_top, b_bot)}" fill="{fill}" opacity="{op_b:.2f}"/>'
        f"{pools}{''.join(streaks)}</svg>"
    )


def marker_bg(seed: int, cream: bool = False) -> str:
    """CSS `background-image` value for a marker swipe (use with background-size:100% 100%)."""
    return f'url("data:image/svg+xml;utf8,{quote(marker_svg(seed, cream), safe="/:=,; ")}")'


def wobble(seed: int, amp: float) -> float:
    """A small deterministic offset in [-amp, amp] for nudging a decorative element."""
    return random.Random(seed).uniform(-amp, amp)
