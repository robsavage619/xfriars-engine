"""Did he change, or did everyone around him?

A player's measured shift is set against what other players' numbers did in the very games he
played: same park, same nights, same tracking. He is never part of his own comparison.

The others drift on their own account too. Across 529 pairs of 30-game spans in 2026 a hitter's
bat speed followed theirs only .6 for 1, so only the part of their shift that stands clear of
its own error is taken away from his.
"""

from __future__ import annotations

from dataclasses import dataclass, fields

import numpy as np

MIN_OTHERS = 10
FOLDS = 10
ROUNDS = 40
MIN_KNOWN = 0.8  # share of his span in games where someone else was measured


@dataclass(frozen=True)
class Games:
    """One line per player and game. ``club`` is the side he played for, ``value`` his mean."""

    player: np.ndarray
    game: np.ndarray
    day: np.ndarray
    club: np.ndarray
    away: np.ndarray
    value: np.ndarray
    n: np.ndarray

    def only(self, keep: np.ndarray) -> Games:
        """The lines ``keep`` marks."""
        return Games(*(getattr(self, f.name)[keep] for f in fields(self)))


@dataclass(frozen=True)
class Comparison:
    """A shift, the same shift in other players, and what is left. None = cannot be known.

    ``share_used`` is the part of ``others`` taken away: 0 when their shift is all noise.
    """

    shift: float
    others: float | None
    teammates: float | None
    opponents: float | None
    share_used: float | None
    adjusted: float | None
    lo: float | None
    hi: float | None
    adjusted_away: float | None
    other_players: float
    games_before: int
    games_after: int
    warnings: tuple[str, ...]


def _nights(g: Games, group: np.ndarray, size: int) -> np.ndarray:
    """What each game did to the players in it, against their own norms; NaN where nobody was."""
    _, who = np.unique(g.player, return_inverse=True)
    his, theirs = np.bincount(who, g.n), np.bincount(group, g.n, size)
    left, effect = g.value.astype(float), np.zeros(size)
    for _ in range(ROUNDS):
        left = left - (np.bincount(who, g.n * left) / his)[who]
        step = np.bincount(group, g.n * left, size) / np.maximum(theirs, 1e-12)
        effect, left = effect + step, left - step[group]
    return np.where(theirs > 0, effect, np.nan)


def _step(night: np.ndarray, weight: np.ndarray, late: np.ndarray) -> float | None:
    """After minus before, over the games someone else can speak for; None if too few are."""
    w = np.where(np.isfinite(night), np.abs(weight), 0.0)
    if min(w[late].sum(), w[~late].sum()) < MIN_KNOWN:
        return None
    x = np.nan_to_num(night)
    return float(w[late] @ x[late] / w[late].sum() - w[~late] @ x[~late] / w[~late].sum())


def _spread(values: list[float | None]) -> float:
    """Standard error from leaving out one fold at a time; infinite when folds are missing."""
    known = [v for v in values if v is not None]
    return float(np.sqrt((len(known) - 1) * np.var(known))) if len(known) == FOLDS else np.inf


def compare(
    games: Games, target: int, before: tuple[int, int], after: tuple[int, int]
) -> Comparison:
    """Set a player's shift against everyone else's in the same games.

    Args:
        games: Player-games of the target and of others, at least all those in his games.
        target: The player whose shift is in question.
        before: First and last day of the earlier span.
        after: First and last day of the later span. Nothing past it is read.

    Returns:
        The comparison. ``adjusted`` has a 95% interval from his own game-to-game spread and
        from leaving out other players in turn.

    Raises:
        ValueError: If the spans overlap or he has under two games in either.
    """
    if not before[0] <= before[1] < after[0] <= after[1]:
        raise ValueError("the spans must be in order and apart")
    games = games.only((games.day <= after[1]) & (games.n > 0) & np.isfinite(games.value))
    own = games.only(games.player == target)
    own = own.only((own.day >= after[0]) | ((own.day >= before[0]) & (own.day <= before[1])))
    late = own.day >= after[0]
    n0, n1 = int((~late).sum()), int(late.sum())
    if min(n0, n1) < 2:
        raise ValueError("he needs two games in each span")
    weight = np.where(late, own.n / own.n[late].sum(), -own.n / own.n[~late].sum())
    shift = float(weight @ own.value)

    rest = games.only(games.player != target)
    ids = np.unique(games.game)
    at, group = np.searchsorted(ids, own.game), np.searchsorted(ids, rest.game)
    side = np.full(len(ids), -1)
    side[at] = own.club
    shared = side[group] != -1
    mate = side[group] == rest.club
    fold = np.unique(rest.player, return_inverse=True)[1] % FOLDS

    def night(keep: np.ndarray) -> np.ndarray:
        return _nights(rest.only(keep), group[keep], len(ids))[at]

    def club_gap(keep: np.ndarray) -> tuple[float | None, float | None]:
        return (
            _step(night(keep & (mate | ~shared)), weight, late),
            _step(night(keep & ~mate), weight, late),
        )

    everyone = np.ones(len(fold), bool)
    nights = night(everyone)
    others = _step(nights, weight, late)
    mates, foes = club_gap(everyone)
    seen = np.unique(rest.player[shared], return_inverse=True)[1]
    seen = np.bincount(seen, rest.n[shared]) if len(seen) else np.zeros(1)
    behind = float(seen.sum() ** 2 / max((seen**2).sum(), 1e-12))
    if others is None or behind < MIN_OTHERS:
        note = (
            f"only about {behind:.0f} other players stand behind the comparison: a change in "
            "the park or the tracking cannot be told from his own"
        )
        return Comparison(
            shift, others, mates, foes, None, None, None, None, None, behind, n0, n1, (note,)
        )

    var = _spread([_step(night(fold != k), weight, late) for k in range(FOLDS)]) ** 2
    solid = abs(others) > 1.96 * np.sqrt(var)
    used = max(0.0, 1 - var / others**2) if others else 0.0
    left = own.value - used * np.nan_to_num(nights)
    for part in (late, ~late):
        w = np.abs(weight[part])
        var += float((w**2 * (left[part] - w @ left[part]) ** 2).sum()) * len(w) / (len(w) - 1)
    half = 1.96 * float(np.sqrt(var))
    adjusted = shift - used * others
    road = None
    away = own.away.astype(bool) & np.isfinite(nights)
    if min((away & late).sum(), (away & ~late).sum()) >= 2:
        road = float(
            np.average(left[away & late], weights=own.n[away & late])
            - np.average(left[away & ~late], weights=own.n[away & ~late])
        )

    notes = []
    if solid and abs(others) >= abs(shift) / 3:
        notes.append("the other players in his games moved too, by a third of his shift or more")
    if mates is not None and foes is not None:
        folds = [club_gap(fold != k) for k in range(FOLDS)]
        se = _spread([None if a is None or b is None else a - b for a, b in folds])
        if abs(mates - foes) > 2.5 * se:
            notes.append(
                "his club moved and its opponents did not: a club-wide change, or the pitchers "
                "they all faced, rather than the tracking"
            )
    return Comparison(
        shift, others, mates, foes, used, adjusted, adjusted - half, adjusted + half, road,
        behind, n0, n1, tuple(notes),
    )  # fmt: skip
