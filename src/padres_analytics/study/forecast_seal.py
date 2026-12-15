"""Frozen top-ten lists per forecast arm, scored later as binary hits.

Lists are built only from rows dated on or before the cutoff and ranked with a
fixed tiebreak, so a later table cannot move them. Scoring a success needs
verified outcomes: an unknown outcome blocks, a verified low-exposure outcome is
a missed slot. No threshold, capacity or approval is set here.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from dataclasses import dataclass

SLOTS = 10
MIN_POOL = 10
MIN_PA = 60
PRIOR_PA = 660
YEAR_WEIGHTS = (1, 2, 3)


@dataclass(frozen=True)
class Hitter:
    """Values known at the cutoff.

    `history` is (denominator, rate, league_rate) for seasons t-2, t-1 and t
    through the cutoff, oldest first. A verified absence is a zero denominator.
    """

    id: int
    actual: float
    expected: float
    trailing_pa: float
    history: tuple[tuple[float, float, float], ...]


def multiyear(h: Hitter, league_actual: float) -> float:
    """League + sum(w*D*(rate-league_y)) / (660 + sum(w*D)).

    Raises:
        ValueError: If any of the three seasons is missing. Missing history blocks.
    """
    if len(h.history) != len(YEAR_WEIGHTS):
        raise ValueError(f"hitter {h.id} lacks verified history for all three seasons")
    num = den = 0.0
    for w, (d, rate, lg) in zip(YEAR_WEIGHTS, h.history, strict=True):
        num += w * d * (rate - lg)
        den += w * d
    return league_actual + num / (PRIOR_PA + den)


def lists(pool: list[Hitter], league_actual: float) -> dict[str, list[int]] | None:
    """Ten names per arm among hitters below the league mean, or None if the pool is small."""
    below = [h for h in pool if h.actual < league_actual]
    if len(below) < MIN_POOL:
        return None
    arms = {
        "actual": lambda h: h.actual,
        "expected": lambda h: h.expected,
        "trailing_pa": lambda h: h.trailing_pa,
        "multiyear": lambda h: multiyear(h, league_actual),
    }
    return {
        a: [h.id for h in sorted(below, key=lambda h: (-f(h), h.id))[:SLOTS]]
        for a, f in arms.items()
    }


def seal(cutoff: str, arms: dict[str, list[int]]) -> str:
    """Digest of the cutoff and the ordered lists."""
    blob = json.dumps({"cutoff": cutoff, "arms": arms}, sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()


def hits(
    names: list[int],
    outcome: Mapping[int, tuple[float | None, float | None]],
    league_woba: float,
) -> int:
    """Count successes: at least 60 PA and actual wOBA above the window's league wOBA.

    `outcome` maps id to (PA, wOBA). A verified PA below 60, zero included, is a missed
    slot whatever the wOBA. Unknown stays unknown: a name with no entry, a missing or
    nonfinite PA, or a missing or nonfinite wOBA at 60 PA or more blocks the count.

    Raises:
        ValueError: On a repeated name, or a hitter without a verified outcome.
    """
    if len(set(names)) != len(names):
        raise ValueError("repeated name in a frozen list")
    total = 0
    for i in names:
        if i not in outcome:
            raise ValueError(f"no verified outcome for {i}")
        pa, woba = outcome[i]
        if pa is None or not math.isfinite(pa):
            raise ValueError(f"unverified outcome for {i}: PA unknown")
        if pa < MIN_PA:
            continue
        if woba is None or not math.isfinite(woba):
            raise ValueError(f"unverified outcome for {i}: wOBA unknown at {pa:g} PA")
        total += woba > league_woba
    return total


def comparison(cand: list[int], base: list[int]) -> dict[str, list[int]]:
    """Shared, gained and displaced names between two lists."""
    c, b = set(cand), set(base)
    return {"shared": sorted(c & b), "gained": sorted(c - b), "displaced": sorted(b - c)}


def mean_gain(per_cutoff: list[tuple[int, int]]) -> float:
    """Average over cutoffs of candidate hits minus comparator hits, equal weight."""
    if not per_cutoff:
        raise ValueError("no cutoffs")
    return sum(c - b for c, b in per_cutoff) / len(per_cutoff)
