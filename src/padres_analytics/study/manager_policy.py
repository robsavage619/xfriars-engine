"""Visible-state game-management policies and workload that propagates by date.

A policy sees only what happened before the current game. Each pitcher's use is
recorded once per game, and the next date's streak comes from that one ledger,
so a decision on day one reaches day two exactly once. Deterministic: workload
exposure here is a count of prior consecutive dates, not a fatigue estimate.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

from padres_analytics.study.series import _prior_streak


@dataclass(frozen=True)
class GameNeed:
    """One game: its date and the outs the pitching staff must record."""

    day: str
    outs: int


@dataclass(frozen=True)
class Visible:
    """Everything a policy may read: no later game, no later usage."""

    index: int
    day: str
    outs_needed: int
    streak: dict[str, int]
    used_today: frozenset[str]
    max_outs: dict[str, int]


@dataclass(frozen=True)
class Policy:
    """A named action rule from visible state."""

    name: str
    starter_outs: Callable[[Visible], int]
    relief_order: Callable[[Visible, list[str]], list[str]]


def hold(starter_outs: int = 18) -> Policy:
    """Status quo: the starter goes a fixed number of outs, relievers by lowest streak."""
    return Policy(
        "hold",
        lambda v: min(v.outs_needed, starter_outs),
        lambda v, ids: sorted(ids, key=lambda p: (v.streak.get(p, 0), p)),
    )


def longer_start(extra: int, starter_outs: int = 18) -> Policy:
    """The starter goes `extra` more outs than hold."""
    return Policy(
        f"longer_start_{extra}",
        lambda v: min(v.outs_needed, starter_outs + extra),
        hold(starter_outs).relief_order,
    )


def play(
    games: list[GameNeed],
    policy: Policy,
    starter: dict[str, int],
    relievers: dict[str, int],
    start_streak: dict[str, int] | None = None,
    last_day: str | None = None,
) -> list[tuple[int, str, int]]:
    """Run a series under a policy and return the usage ledger.

    Args:
        games: Games in order. Doubleheaders share a `day`.
        policy: The rule under test.
        starter: Starter ID to outs he can record in a game. One per game, in
            order, cycling.
        relievers: Reliever ID to outs he can record in a game.
        start_streak: Consecutive prior dates each pitcher has appeared, as of
            `last_day`.
        last_day: Date of the last appearance behind `start_streak`.

    Returns:
        (game index, pitcher, outs) rows, each pitcher at most once per game.

    Raises:
        ValueError: UNALLOCATED when outs cannot be placed.
    """
    ids = list(starter) + list(relievers)
    streak = dict.fromkeys(ids, 0) | (start_streak or {})
    last: dict[str, str | None] = {p: (last_day if streak[p] else None) for p in ids}
    cap = starter | relievers
    ledger: list[tuple[int, str, int]] = []
    sp = list(starter)
    for i, g in enumerate(games):
        day = date.fromisoformat(g.day)
        prior = {p: _prior_streak(last[p], streak[p], day) for p in ids}
        vis = Visible(i, g.day, g.outs, prior, frozenset(), cap)
        s = sp[i % len(sp)]
        take = max(0, min(policy.starter_outs(vis), cap[s], g.outs))
        row = {s: take} if take else {}
        left = g.outs - take
        for p in policy.relief_order(vis, list(relievers)):
            if left == 0:
                break
            if p in row:
                continue
            n = min(left, cap[p])
            row[p] = n
            left -= n
        if left:
            raise ValueError(f"UNALLOCATED/{policy.name}/game {i}")
        for p, n in row.items():
            ledger.append((i, p, n))
            if last[p] != g.day:
                streak[p] = prior[p] + 1
                last[p] = g.day
    return ledger


def exposure(ledger: list[tuple[int, str, int]], games: list[GameNeed], pitchers: set[str]) -> int:
    """Sum of prior consecutive dates over every appearance by the named pitchers."""
    streak: dict[str, int] = {}
    last: dict[str, str | None] = {}
    total = 0
    for i, g in enumerate(games):
        day = date.fromisoformat(g.day)
        for p in sorted({p for gi, p, _ in ledger if gi == i} & pitchers):
            prior = _prior_streak(last.get(p), streak.get(p, 0), day)
            total += prior
            if last.get(p) != g.day:
                streak[p] = prior + 1
                last[p] = g.day
    return total


def removal_legal(batters_faced: int, half_inning_over: bool, injured: bool = False) -> bool:
    """Three-batter minimum with its injury exception; other exceptions are not encoded."""
    return batters_faced >= 3 or half_inning_over or injured


def assignment_accuracy(predicted: dict[str, str], actual: dict[str, str]) -> float:
    """Share of actual game assignments predicted exactly; a missing prediction is wrong."""
    if not actual:
        raise ValueError("no actual assignments")
    return sum(predicted.get(g) == p for g, p in actual.items()) / len(actual)


def placebo_assignments(eligible: dict[str, list[str]], seed: str) -> dict[str, str]:
    """A deterministic random pick among eligible pitchers, independent of any policy."""
    out: dict[str, str] = {}
    for game in sorted(eligible):
        pool = sorted(eligible[game])
        if not pool:
            raise ValueError(f"no eligible pitcher for {game}")
        h = int.from_bytes(hashlib.sha256(f"{seed}/{game}".encode()).digest()[:8], "big")
        out[game] = pool[h % len(pool)]
    return out
