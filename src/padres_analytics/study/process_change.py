"""When did a player's own measurements move, whatever his results did.

One value per outing and feature. Each look compares his latest outings with everything before
them, at the split where they differ most, and is allowed only rows up to that day. A bar holds
for a whole club, every day it looks and every feature it reads, so a day's answer needs no
further correction. The rule says a measurement moved. It cannot say why, or whether it helped.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

PRIOR_OUTINGS = 12  # how many outings of a typical player his own spread is averaged with
# Two pitches look alike inside one unit of this distance: mph, then inches of movement.
LOOKALIKE = np.array([2.5, 5.0, 5.0])
LOOKALIKES = 3  # earlier pitches needed before a shape counts as one he already threw
NEW_SHAPE_PITCHES = 3  # in an outing; fewer is as likely a slip as a pitch


CENTER_PITCHES = 15  # of a pitch, his first ones, that set where he releases it from
# Typical pitcher: variance from outing to outing, and from pitch to pitch (mph, inches, share).
PITCHER_SPREAD = {
    "speed": (0.448, 0.757), "side movement": (1.479, 3.138), "rise": (1.66, 3.922),
    "release side": (2.446, 1.928), "release height": (0.847, 0.718), "usage": (0.0042, 0.177),
}  # fmt: skip


@dataclass(frozen=True)
class Table:
    """One player's season, outings by features."""

    names: list[tuple[str, str]]
    mean: np.ndarray
    n: np.ndarray
    between: np.ndarray
    within: np.ndarray


def pitcher_table(
    outing: np.ndarray, kind: np.ndarray, shape: np.ndarray, release: np.ndarray,
    least: int = 40,
) -> Table:  # fmt: skip
    """What each outing looked like: every pitch's shape and share, and one release point.

    Release is read across all his pitches, each against where he released his first few of that
    type, so a different mix cannot pass for a different arm slot.

    Args:
        outing: Outing number of each pitch, ascending from 0.
        kind: Pitch type.
        shape: Speed in mph, then horizontal and vertical movement in inches.
        release: Horizontal and vertical release point in inches.
        least: Pitches of a type needed before it is read.
    """
    total = np.bincount(outing)
    games = len(total)
    names: list[tuple[str, str]] = []
    means: list[np.ndarray] = []
    counts: list[np.ndarray] = []

    def add(kind_: str, what: str, sums: np.ndarray, n: np.ndarray, floor: int) -> None:
        names.append((kind_, what))
        means.append(np.divide(sums, n, out=np.full(games, np.nan), where=n > 0))
        counts.append(np.where(n >= floor, n, 0))

    off = np.full((len(outing), 2), np.nan)
    for t in np.unique(kind):
        mine = np.flatnonzero(kind == t)
        if len(mine) > CENTER_PITCHES:
            center = release[mine[:CENTER_PITCHES]].mean(axis=0)
            off[mine[CENTER_PITCHES:]] = release[mine[CENTER_PITCHES:]] - center
        if len(mine) < least:
            continue
        n = np.bincount(outing[mine], minlength=games)
        for j, what in enumerate(("speed", "side movement", "rise")):
            sums = np.bincount(outing[mine], weights=shape[mine, j], minlength=games)
            add(str(t), what, sums, n, 3)
        names.append((str(t), "usage"))
        means.append(n / total)
        counts.append(np.where(total >= 8, total, 0))
    has = np.isfinite(off[:, 0])
    n = np.bincount(outing[has], minlength=games)
    for j, what in enumerate(("release side", "release height")):
        add("all", what, np.bincount(outing[has], weights=off[has, j], minlength=games), n, 5)
    spread = np.array([PITCHER_SPREAD[what] for _, what in names])
    return Table(names, np.array(means).T, np.array(counts).T, spread[:, 0], spread[:, 1])


@dataclass(frozen=True)
class Split:
    """The strongest before-and-after difference on one look."""

    feature: int
    first_new: int
    last: int
    z: float
    before: float
    shift: float
    se: float


def daily_splits(
    mean: np.ndarray, n: np.ndarray, between: np.ndarray, within: np.ndarray,
    least_before: int, least_after: int,
) -> list[Split | None]:  # fmt: skip
    """The strongest split on every look of a season, each from the outings up to it.

    Args:
        mean: Outings by features, oldest first; NaN where he had no such pitch or swing.
        n: Pitches or swings behind each mean, 0 where missing.
        between: A typical player's outing-to-outing variance, by feature.
        within: A typical player's pitch-to-pitch variance, by feature.
        least_before: Outings with a value needed before a split.
        least_after: And after it.

    Returns:
        One entry per outing: the split seen that day, or None when there was too little.
    """
    seen = (n > 0) & np.isfinite(mean)
    w = np.where(seen, 1.0 / (between + within / np.maximum(n, 1)), 0.0)
    y = np.where(seen, mean, 0.0)
    pad = np.zeros((1, mean.shape[1]))
    count, cw, cy, cyy = (
        np.vstack([pad, np.cumsum(a, axis=0)]) for a in (seen.astype(float), w, w * y, w * y * y)
    )
    out: list[Split | None] = []
    for e in range(1, len(mean) + 1):
        k = np.arange(1, e)
        n0, n1 = count[k], count[e] - count[k]
        w0, w1 = cw[k], cw[e] - cw[k]
        ok = (n0 >= least_before) & (n1 >= least_after)
        if not ok.any():
            out.append(None)
            continue
        with np.errstate(divide="ignore", invalid="ignore"):
            m0, m1 = cy[k] / w0, (cy[e] - cy[k]) / w1
            rss = np.maximum(cyy[e] - w0 * m0**2 - w1 * m1**2, 0)
            scale = (PRIOR_OUTINGS + rss) / (PRIOR_OUTINGS + n0 + n1 - 2)
            se = np.sqrt(scale * (1 / w0 + 1 / w1))
            z = np.where(ok, (m1 - m0) / se, 0.0)
        i, f = np.unravel_index(np.abs(z).argmax(), z.shape)
        out.append(
            Split(int(f), int(k[i]), e - 1, float(z[i, f]), float(m0[i, f]),
                  float(m1[i, f] - m0[i, f]), float(se[i, f]))
        )  # fmt: skip
    return out


def first_lookalike(shape: np.ndarray, outing: np.ndarray) -> np.ndarray:
    """The outing by which he had thrown ``LOOKALIKES`` other pitches shaped like each one.

    Labels are ignored, so renaming a pitch neither makes a new one nor hides one.

    Args:
        shape: Pitches by speed, horizontal and vertical movement.
        outing: Outing number of each pitch, ascending.
    """
    never = np.iinfo(np.int64).max
    out = np.full(len(shape), never)
    scaled = shape / LOOKALIKE
    for i, p in enumerate(scaled):
        near = np.flatnonzero(((scaled - p) ** 2).sum(axis=1) <= 1)
        near = near[near != i]
        if len(near) >= LOOKALIKES:
            out[i] = outing[near[LOOKALIKES - 1]]
    return out


def new_shape_outings(
    shape: np.ndarray, outing: np.ndarray, least_before: int
) -> list[tuple[int, int, int]]:
    """On each look, where outings with a never-seen shape are most one-sided.

    Returns:
        Per outing: outings before the split, outings since that used a new shape, outings since.
    """
    last, first = int(outing.max()) + 1, first_lookalike(shape, outing)
    out = []
    for e in range(1, last + 1):
        best = (0, 0, 0)
        for k in range(least_before, e):
            fresh = np.bincount(
                outing[(outing >= k) & (outing < e) & (first >= k)] - k, minlength=e - k
            )
            used = int((fresh >= NEW_SHAPE_PITCHES).sum())
            if used > best[1]:
                best = (k, used, e - k)
        out.append(best)
    return out


def shared_by_all(shifts: dict[str, tuple[float, float]]) -> dict[str, Any] | None:
    """Whether every pitch type moved alike, as when the instrument moves and not the arm.

    Args:
        shifts: Per pitch type, the shift in one measurement and its standard error.

    Returns:
        The common shift and how far the types disagree, or None with fewer than two types.
    """
    if len(shifts) < 2:
        return None
    est, se = np.array(list(shifts.values())).T
    w = 1 / se**2
    common = float((w * est).sum() / w.sum())
    disagree = float((w * (est - common) ** 2).sum() / (len(est) - 1))
    moved = abs(common) / float(w.sum() ** -0.5)
    return {
        "common": common,
        "disagreement": disagree,
        "shared": moved > 3 and disagree < 2 and bool((np.sign(est) == np.sign(common)).all()),
    }
