"""Pocket-fold creases for the paper cards: a few irregular folds, kept subtle.

Pure decoration, seeded so a card always renders the same way. Nothing here
touches facts or digits.
"""

from __future__ import annotations

import math
import random

_INK = "#1c1714"
_PAPER_LIGHT = "#fffdf7"


def _wobble(
    rng: random.Random, x0: float, y0: float, x1: float, y1: float
) -> list[tuple[float, float]]:
    """Points along a segment with small sideways jitter, so a fold is not ruler-straight."""
    length = math.hypot(x1 - x0, y1 - y0)
    steps = max(3, int(length // 45))
    nx, ny = -(y1 - y0) / length, (x1 - x0) / length
    pts = []
    for i in range(steps + 1):
        t = i / steps
        j = 0.0 if i in (0, steps) else rng.uniform(-1.6, 1.6)
        pts.append((x0 + (x1 - x0) * t + nx * j, y0 + (y1 - y0) * t + ny * j))
    return pts


def _blur(name: str, std: float) -> str:
    return (
        f'<filter id="{name}" x="-5%" y="-5%" width="110%" height="110%">'
        f'<feGaussianBlur stdDeviation="{std}"/></filter>'
    )


def _path(pts: list[tuple[float, float]], dx: float = 0.0, dy: float = 0.0) -> str:
    head, *rest = pts
    d = f"M{head[0] + dx:.1f},{head[1] + dy:.1f}" + "".join(
        f"L{x + dx:.1f},{y + dy:.1f}" for x, y in rest
    )
    return f'<path d="{d}" fill="none" stroke-linecap="round" stroke-linejoin="round"'


def _creases(
    rng: random.Random, width: int, height: int
) -> list[tuple[list[tuple[float, float]], float]]:
    """One near-vertical and one near-horizontal fold, plus a few short crinkles."""
    out: list[tuple[list[tuple[float, float]], float]] = []
    x = rng.uniform(0.3, 0.7) * width
    tilt = rng.uniform(-0.06, 0.06) * height
    out.append((_wobble(rng, x - tilt, -10, x + tilt, height + 10), 1.0))
    y = rng.uniform(0.3, 0.7) * height
    tilt = rng.uniform(-0.05, 0.05) * width
    out.append((_wobble(rng, -10, y - tilt, width + 10, y + tilt), 1.0))
    for _ in range(rng.randint(3, 4)):
        cx, cy = rng.uniform(0.08, 0.92) * width, rng.uniform(0.08, 0.92) * height
        ang = rng.uniform(0, math.pi)
        half = rng.uniform(30, 80)
        out.append(
            (
                _wobble(
                    rng,
                    cx - half * math.cos(ang),
                    cy - half * math.sin(ang),
                    cx + half * math.cos(ang),
                    cy + half * math.sin(ang),
                ),
                0.55,
            )
        )
    return out


def crease_svg(seed: int, width: int = 540, height: int = 675) -> str:
    """Two full-card overlays (multiply for the fold shadow, screen for its lit edge).

    Args:
        seed: Any int; the same seed always draws the same folds.
        width: Card width in CSS px.
        height: Card height in CSS px.

    Returns:
        Inline SVG markup to drop inside the card, above the content.
    """
    rng = random.Random(seed)
    folds = _creases(rng, width, height)
    shade, dark, light = [], [], []
    for pts, k in folds:
        shade.append(f'{_path(pts)} stroke="{_INK}" stroke-width="16" opacity="{0.05 * k:.3f}"/>')
        dark.append(f'{_path(pts)} stroke="{_INK}" stroke-width="1.3" opacity="{0.15 * k:.3f}"/>')
        light.append(
            f'{_path(pts, 1.4, 1.4)} stroke="{_PAPER_LIGHT}" stroke-width="1.3" '
            f'opacity="{0.55 * k:.3f}"/>'
        )
    base = (
        f'viewBox="0 0 {width} {height}" preserveAspectRatio="none" aria-hidden="true" '
        'style="position:absolute;inset:0;width:100%;height:100%;'
        "pointer-events:none;z-index:-1;"
    )
    soft = _blur("cf-soft", 6)
    hair = _blur("cf-hair", 0.5)
    multiply = (
        f'<svg class="crease crease-m" {base}mix-blend-mode:multiply" '
        'xmlns="http://www.w3.org/2000/svg">'
        f"<defs>{soft}{hair}</defs>"
        f'<g filter="url(#cf-soft)">{"".join(shade)}</g>'
        f'<g filter="url(#cf-hair)">{"".join(dark)}</g></svg>'
    )
    screen = (
        f'<svg class="crease crease-s" {base}mix-blend-mode:screen" '
        'xmlns="http://www.w3.org/2000/svg">'
        f'<defs>{hair}</defs><g filter="url(#cf-hair)">{"".join(light)}</g></svg>'
    )
    return multiply + screen
