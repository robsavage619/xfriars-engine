"""Rotation innings allocation: each scheduled inning goes to exactly one pitcher."""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class Arm:
    """One pitcher's runs allowed per nine and the innings he can actually give."""

    name: str
    ra9: float
    available: float


def _check(scheduled: float, arms: list[Arm], fallback_ra9: float) -> None:
    values = [scheduled, fallback_ra9, *(v for a in arms for v in (a.ra9, a.available))]
    if not all(math.isfinite(v) for v in values):
        raise ValueError("inputs must be finite")
    if scheduled < 0 or fallback_ra9 < 0 or any(a.ra9 < 0 or a.available < 0 for a in arms):
        raise ValueError("innings and rates cannot be negative")


def allocate(scheduled: float, arms: list[Arm], fallback_ra9: float) -> tuple[list[float], float]:
    """Give innings to the best arms first; the rest goes to the fallback pool.

    An arm worse than the fallback takes no innings, since the fallback is always
    available at its own rate.

    Args:
        scheduled: Innings the rotation slot must cover.
        arms: Candidates, each capped at its available innings.
        fallback_ra9: Rate charged for innings no arm covers.

    Returns:
        Innings per arm, in the order given, and the innings left for the fallback.

    Raises:
        ValueError: If any input is negative or not finite.
    """
    _check(scheduled, arms, fallback_ra9)
    left = scheduled
    given = [0.0] * len(arms)
    order = sorted(range(len(arms)), key=lambda i: arms[i].ra9)
    for i in order:
        if arms[i].ra9 >= fallback_ra9:
            break
        given[i] = min(left, arms[i].available)
        left -= given[i]
    return given, left


def runs_allowed(scheduled: float, arms: list[Arm], fallback_ra9: float) -> float:
    """Runs allowed over the scheduled innings under the best allocation."""
    given, rest = allocate(scheduled, arms, fallback_ra9)
    return (sum(g * a.ra9 for g, a in zip(given, arms, strict=True)) + rest * fallback_ra9) / 9


def runs_saved(scheduled: float, base: list[Arm], target: Arm, fallback_ra9: float) -> float:
    """Runs saved by adding the target to the staff; zero if he adds no work."""
    return runs_allowed(scheduled, base, fallback_ra9) - runs_allowed(
        scheduled, [*base, target], fallback_ra9
    )
