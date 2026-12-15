"""League-level season draws: one outcome per game, applied to both clubs.

Pregame probabilities are inputs. This module estimates nothing. Ties for first
in a division are counted in an explicit unresolved bucket, because the
tiebreaker rules are not encoded here, so no division odds are invented.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import dataclass


@dataclass(frozen=True)
class Game:
    """A scheduled, unplayed game."""

    pk: int
    home: int
    away: int
    p_home: float


@dataclass(frozen=True)
class Result:
    """Draw count, per-club win histograms and per-division first-place counts."""

    draws: int
    wins: dict[int, Counter[int]]
    division_first: dict[str, Counter[str]]


def _u(seed: str, draw: int, pk: int) -> float:
    h = hashlib.sha256(f"{seed}/{draw}/{pk}".encode()).digest()
    return int.from_bytes(h[:8], "big") / 2**64


def simulate(
    games: list[Game],
    record: dict[int, tuple[int, int]],
    division: dict[int, str],
    draws: int,
    seed: str,
) -> Result:
    """Draw every remaining game once and tally wins and division leaders.

    Args:
        games: Remaining scheduled games. A duplicate `pk` is refused.
        record: Club to (wins, losses) already completed.
        division: Club to division name. Every club in a game must appear.
        draws: Number of seasons.
        seed: Seed text. Each (seed, draw, game) has its own stream, so game
            and club order cannot change a result.

    Returns:
        Win counts per club, division-first counts with an `unresolved_tie`
        bucket, and the draw count.

    Raises:
        ValueError: On a duplicate game, an unknown club, a probability outside
            [0, 1] or a failed conservation check.
    """
    pks = [g.pk for g in games]
    if len(set(pks)) != len(pks):
        raise ValueError("duplicate game pk")
    clubs = set(record) | {c for g in games for c in (g.home, g.away)}
    if any(c not in division for c in clubs):
        raise ValueError("club missing from the division map")
    if any(not 0.0 <= g.p_home <= 1.0 or g.home == g.away for g in games):
        raise ValueError("bad game")
    wins_hist: dict[int, Counter[int]] = {c: Counter() for c in clubs}
    first: dict[str, Counter[str]] = {d: Counter() for d in set(division.values())}
    for i in range(draws):
        w = {c: record.get(c, (0, 0))[0] for c in clubs}
        lo = {c: record.get(c, (0, 0))[1] for c in clubs}
        for g in sorted(games, key=lambda x: x.pk):
            if _u(seed, i, g.pk) < g.p_home:
                w[g.home] += 1
                lo[g.away] += 1
            else:
                w[g.away] += 1
                lo[g.home] += 1
        if sum(w.values()) != sum(lo.values()):
            raise ValueError("league wins differ from league losses")
        for c in clubs:
            wins_hist[c][w[c]] += 1
        for d in first:
            members = [c for c in clubs if division[c] == d]
            top = max(w[c] for c in members)
            leaders = [c for c in members if w[c] == top]
            first[d]["unresolved_tie" if len(leaders) > 1 else str(leaders[0])] += 1
    for d, counts in first.items():
        if sum(counts.values()) != draws:
            raise ValueError(f"division {d} probabilities do not sum to one")
    return Result(draws, wins_hist, first)
