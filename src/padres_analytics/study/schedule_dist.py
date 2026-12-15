"""Exact win distributions for independent games and persistent-shift mixtures."""

from __future__ import annotations

import math
from collections.abc import Sequence

TOL = 1e-10


def _check(probs: Sequence[float]) -> None:
    if any(not (0.0 <= p <= 1.0) or not math.isfinite(p) for p in probs):
        raise ValueError("game probabilities must lie in [0, 1]")


def win_distribution(probs: Sequence[float]) -> list[float]:
    """P(k wins) for independent games, k = 0..n, by f_i(k) = (1-p)f(k) + p f(k-1)."""
    _check(probs)
    f = [1.0]
    for p in probs:
        nxt = [0.0] * (len(f) + 1)
        for k, mass in enumerate(f):
            nxt[k] += (1 - p) * mass
            nxt[k + 1] += p * mass
        f = nxt
    return f


def moments(dist: Sequence[float]) -> tuple[float, float]:
    """Mean and variance of a distribution over 0..n."""
    mean = sum(k * m for k, m in enumerate(dist))
    return mean, sum((k - mean) ** 2 * m for k, m in enumerate(dist))


def tail(dist: Sequence[float], wins: int, completed: int = 0) -> float:
    """P(completed + remaining wins >= wins)."""
    need = max(0, wins - completed)
    return sum(dist[need:])


def shifted_mixture(
    probs: Sequence[float], shifts: Sequence[float], weights: Sequence[float]
) -> list[float]:
    """Mix distributions where one persistent shift is added to every game.

    The shift is drawn once for the whole schedule, so games become dependent
    while each game's marginal probability under equal weights is unchanged.

    Raises:
        ValueError: If weights do not sum to one or a shifted probability leaves [0, 1].
    """
    if len(shifts) != len(weights) or abs(sum(weights) - 1.0) > TOL:
        raise ValueError("weights must match shifts and sum to one")
    out = [0.0] * (len(probs) + 1)
    for s, w in zip(shifts, weights, strict=True):
        for k, m in enumerate(win_distribution([p + s for p in probs])):
            out[k] += w * m
    return out


def series_win_probability(probs: Sequence[float], need: int) -> float:
    """P(win `need` games first) when game i is won with probs[i], in actual order.

    Raises:
        ValueError: If the schedule is too short for either side to reach `need`.
    """
    _check(probs)
    if len(probs) < 2 * need - 1:
        raise ValueError("series is shorter than 2*need-1 games")
    state = {(0, 0): 1.0}
    won = 0.0
    for p in probs:
        nxt: dict[tuple[int, int], float] = {}
        for (w, lo), m in state.items():
            for dw, dl, q in ((1, 0, p), (0, 1, 1 - p)):
                a, b = w + dw, lo + dl
                if a == need:
                    won += m * q
                elif b == need:
                    continue
                else:
                    nxt[(a, b)] = nxt.get((a, b), 0.0) + m * q
        state = nxt
    return won
