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
SAME_SHAPE = 1.25  # averages of one pitch before and after a split stay inside this
NEW_DISTANCE = 2.0  # lookalike units; beyond this a pitch is not a drifted old one
NEW_SHAPE_PITCHES = 3  # in an outing; fewer is as likely a slip as a pitch


NAMING_OUTINGS = 5  # his first ones, whose pitch names are taken as given
NEIGHBORS = 15  # of those pitches, that vote on what a later pitch is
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
    ready: np.ndarray  # first outing each feature may be read, known at that outing


def by_shape(kind: np.ndarray, shape: np.ndarray, outing: np.ndarray) -> np.ndarray:
    """Name later pitches after the early ones they are shaped like, whatever they are called.

    A pitch shaped like none of them is "new". Names rest on his first outings only, so a pitch
    keeps its name however the season goes on, and renaming one changes nothing.

    Args:
        kind: Pitch type on file.
        shape: Speed, horizontal and vertical movement.
        outing: Outing number of each pitch, ascending from 0.
    """
    early = outing < NAMING_OUTINGS
    known, votes = np.unique(kind[early], return_inverse=True)
    base, late = shape[early] / LOOKALIKE, np.flatnonzero(~early)
    out = kind.astype(object)
    if not len(late) or not early.any():
        return out.astype(str)
    d = (((shape[late] / LOOKALIKE)[:, None, :] - base[None]) ** 2).sum(axis=2)
    near = np.argsort(d, axis=1, kind="stable")[:, :NEIGHBORS]
    close = np.take_along_axis(d, near, axis=1) <= NEW_DISTANCE**2
    tally = np.stack([(close & (votes[near] == k)).sum(axis=1) for k in range(len(known))])
    out[late] = np.where(close.sum(axis=1) >= LOOKALIKES, known[tally.argmax(axis=0)], "new")
    return out.astype(str)


def filed_too(
    kind: np.ndarray, shape: np.ndarray, outing: np.ndarray,
    name: tuple[str, str], first_new: int, last: int, shift: float,
) -> bool:  # fmt: skip
    """Whether at least half of a pitch's move is there when pitches go by their filed type.

    Naming by shape hides a rename, and it can also file a rare pitch under a common one, which
    then seems to slow down. A move in one pitch counts only when both namings show it. A pitch
    renamed as it really moves has nothing left under its filed name, so that move is held back.

    Args:
        kind: Pitch type on file.
        shape: Speed, horizontal and vertical movement.
        outing: Outing number of each pitch, ascending from 0.
        name: The pitch and the measure, as in ``Table.names``.
        first_new: First outing after the move.
        last: Outing of the look; nothing later is read.
        shift: Size of the move under shape names.
    """
    pitch, what = name
    if pitch == "all":
        return True
    if (
        pitch == "new"
    ):  # may hold two pitches, and then a change of mix looks like a change of shape
        return what == "usage"
    seen, late = outing <= last, outing >= first_new
    mine = kind == pitch
    if what == "usage":
        sides = [mine[seen & side] for side in (~late, late)]
    else:
        value = shape[:, ("speed", "side movement", "rise").index(what)]
        sides = [value[seen & side & mine] for side in (~late, late)]
    if not all(len(s) for s in sides):
        return False
    return bool((sides[1].mean() - sides[0].mean()) * np.sign(shift) >= abs(shift) / 2)


def pitcher_table(
    outing: np.ndarray, kind: np.ndarray, shape: np.ndarray, release: np.ndarray,
    least: int = 40,
) -> Table:  # fmt: skip
    """What each outing looked like: every pitch's shape and share, and one release point.

    Release is read across all his pitches, each against where he released his first few of that
    type, so a different mix cannot pass for a different arm slot. Types go by shape, not name.

    Args:
        outing: Outing number of each pitch, ascending from 0.
        kind: Pitch type.
        shape: Speed in mph, then horizontal and vertical movement in inches.
        release: Horizontal and vertical release point in inches.
        least: Pitches of a type needed before it is read.
    """
    kind = by_shape(kind, shape, outing)
    total = np.bincount(outing)
    games = len(total)
    names: list[tuple[str, str]] = []
    means: list[np.ndarray] = []
    counts: list[np.ndarray] = []
    ready: list[int] = []

    def add(kind_: str, what: str, sums: np.ndarray, n: np.ndarray, floor: int, first: int) -> None:
        names.append((kind_, what))
        means.append(np.divide(sums, n, out=np.full(games, np.nan), where=n > 0))
        counts.append(np.where(n >= floor, n, 0))
        ready.append(first)

    off = np.full((len(outing), 2), np.nan)
    for t in np.unique(kind):
        mine = np.flatnonzero(kind == t)
        if len(mine) > CENTER_PITCHES:
            center = release[mine[:CENTER_PITCHES]].mean(axis=0)
            off[mine[CENTER_PITCHES:]] = release[mine[CENTER_PITCHES:]] - center
        if len(mine) < least:
            continue
        n = np.bincount(outing[mine], minlength=games)
        first = int(outing[mine[least - 1]])
        for j, what in enumerate(("speed", "side movement", "rise")):
            sums = np.bincount(outing[mine], weights=shape[mine, j], minlength=games)
            add(str(t), what, sums, n, 3, first)
        names.append((str(t), "usage"))
        means.append(n / total)
        counts.append(np.where(total >= 8, total, 0))
        ready.append(first)
    has = np.isfinite(off[:, 0])
    n = np.bincount(outing[has], minlength=games)
    for j, what in enumerate(("release side", "release height")):
        add("all", what, np.bincount(outing[has], weights=off[has, j], minlength=games), n, 5, 0)
    spread = np.array([PITCHER_SPREAD[what] for _, what in names])
    return Table(
        names, np.array(means).T, np.array(counts).T, spread[:, 0], spread[:, 1], np.array(ready)
    )


SWING_TYPES = ("SI", "FC", "SL", "ST", "CU", "KC", "CH", "FS")
# Expected bat speed (mph) and swing length (feet) by where the pitch was, whether the pitcher
# threw from his side, and what it was: least squares on 54,300 swings by 60 hitters in 2025.
# Order: 1, x, x^2, z, z^2, xz, same side, then SWING_TYPES against a four-seamer. x is
# mirrored for left-handed hitters.
SWING_EXPECTED = np.array(
    [
        [64.039, -2.834, -2.156, 8.344, -1.96, 0.819, 0.55, 0.042,
         0.688, 0.076, -0.356, -0.318, -0.039, 0.919, 0.565],
        [8.476, -0.196, 0.055, -0.537, -0.025, 0.122, 0.255, -0.139,
         0.19, 0.343, 0.373, 0.337, 0.267, 0.469, 0.427],
    ]
)  # fmt: skip
HITTER_SPREAD = {
    "bat speed": (1.22, 18.9), "swing length": (0.0236, 0.26), "checked swings": (0.0002, 0.033),
}  # fmt: skip
CHECKED_SWING = 50.0  # mph; slower ones are held-up swings, a decision and not a speed


def swing_table(
    game: np.ndarray, kind: np.ndarray, x: np.ndarray, z: np.ndarray, right: np.ndarray,
    same_side: np.ndarray, bat_speed: np.ndarray, length: np.ndarray,
) -> Table:  # fmt: skip
    """How he swung in each game, against what the pitches he swung at usually draw.

    Args:
        game: Game number of each pitch, ascending from 0.
        kind: Pitch type.
        x: Horizontal location in feet, catcher's view.
        z: Height in feet.
        right: Whether he batted right-handed.
        same_side: Whether pitcher and hitter shared a side.
        bat_speed: Miles per hour, NaN where there was no measured swing.
        length: Feet, NaN likewise.
    """
    games = int(game.max()) + 1
    has = np.isfinite(bat_speed) & np.isfinite(length) & np.isfinite(x) & np.isfinite(z)
    full = bat_speed[has] >= CHECKED_SWING
    g, x, z, kind = game[has], np.where(right, x, -x)[has], z[has], kind[has]
    design = np.column_stack(
        [np.ones(len(x)), x, x**2, z, z**2, x * z, same_side[has].astype(float)]
        + [(kind == t).astype(float) for t in SWING_TYPES]
    )
    left = np.column_stack([bat_speed[has], length[has]]) - design @ SWING_EXPECTED.T
    means, counts = [], []
    for value, use in ((left[:, 0], full), (left[:, 1], full), (~full, np.ones(len(g), bool))):
        n = np.bincount(g[use], minlength=games)
        sums = np.bincount(g[use], weights=value[use].astype(float), minlength=games)
        means.append(np.divide(sums, n, out=np.full(games, np.nan), where=n > 0))
        counts.append(np.where(n >= 3, n, 0))
    spread = np.array(list(HITTER_SPREAD.values()))
    return Table([("swing", k) for k in HITTER_SPREAD], np.array(means).T, np.array(counts).T,
                 spread[:, 0], spread[:, 1], np.zeros(3, int))  # fmt: skip


@dataclass(frozen=True)
class Looks:
    """On every look, by feature: the strongest split and what it shows. NaN is too little."""

    z: np.ndarray
    first_new: np.ndarray  # outing where the later stretch starts
    before: np.ndarray
    shift: np.ndarray
    se: np.ndarray


def looks(t: Table, least_before: int, least_after: int) -> Looks:
    """The strongest split of each feature on every look, from the outings up to that look.

    Args:
        t: One player's season.
        least_before: Outings with a value needed before a split.
        least_after: And after it.
    """
    seen = (t.n > 0) & np.isfinite(t.mean)
    w = np.where(seen, 1.0 / (t.between + t.within / np.maximum(t.n, 1)), 0.0)
    y = np.where(seen, t.mean, 0.0)
    pad = np.zeros((1, y.shape[1]))
    count, cw, cy, cyy = (
        np.vstack([pad, np.cumsum(a, axis=0)]) for a in (seen.astype(float), w, w * y, w * y * y)
    )
    out = Looks(*(np.full(y.shape, np.nan) for _ in range(5)))
    cols = np.arange(y.shape[1])
    for e in range(least_before + least_after, len(y) + 1):
        k = np.arange(1, e)
        n0, n1, w0, w1 = count[k], count[e] - count[k], cw[k], cw[e] - cw[k]
        ok = (n0 >= least_before) & (n1 >= least_after)
        with np.errstate(divide="ignore", invalid="ignore"):
            m0, m1 = cy[k] / w0, (cy[e] - cy[k]) / w1
            rss = np.maximum(cyy[e] - w0 * m0**2 - w1 * m1**2, 0)
            scale = (PRIOR_OUTINGS + rss) / (PRIOR_OUTINGS + n0 + n1 - 2)
            se = np.sqrt(scale * (1 / w0 + 1 / w1))
            z = np.where(ok, (m1 - m0) / se, 0.0)
        i = np.abs(z).argmax(axis=0)
        some = ok.any(axis=0) & (t.ready < e)
        for to, value in zip(
            (out.z, out.first_new, out.before, out.shift, out.se),
            (z[i, cols], k[i], m0[i, cols], (m1 - m0)[i, cols], se[i, cols]),
            strict=True,
        ):
            to[e - 1] = np.where(some, value, np.nan)
    return out


def others_shift(
    others: list[tuple[np.ndarray, Table]], what: str, start: Any, end: Any
) -> tuple[float, float, int]:
    """How far the same measurement moved for everyone else between the same two stretches.

    Args:
        others: Each other player's outing dates and season.
        what: The measurement.
        start: First day of the later stretch.
        end: Last day of it; rows after this are not read.

    Returns:
        The typical shift, its variance and how many players stand behind it; zeros for none.
    """
    est, var = [], []
    for days, t in others:
        late = (days >= start) & (days <= end)
        early = days < start
        seen = int((days <= end).sum())
        got, weight = [], []
        for f, (_, name) in enumerate(t.names):
            if name != what or t.ready[f] >= seen:
                continue
            w = np.where(
                t.n[:, f] > 0, 1 / (t.between[f] + t.within[f] / np.maximum(t.n[:, f], 1)), 0
            )
            w0, w1 = w[early].sum(), w[late].sum()
            if (w[early] > 0).sum() < 3 or (w[late] > 0).sum() < 2:
                continue
            y = np.where(w > 0, t.mean[:, f], 0)
            got.append((w * y)[late].sum() / w1 - (w * y)[early].sum() / w0)
            weight.append(1 / (1 / w0 + 1 / w1))
        if got:
            est.append(float(np.average(got, weights=weight)))
            var.append(1 / max(weight))
    if len(est) < 4:
        return 0.0, 0.0, len(est)
    # The median, because one of the others may have changed too.
    spread = float(np.median(np.abs(np.array(est) - np.median(est))) * 1.4826)
    return float(np.median(est)), 1.57 * max(spread**2, min(var)) / len(est), len(est)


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
