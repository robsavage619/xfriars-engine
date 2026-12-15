"""League-level season draws: one outcome per game, applied to both clubs.

Pregame probabilities are inputs. This module estimates nothing. Ties for first
in a division are counted in an explicit unresolved bucket. The playoff format
(three division winners and three wild cards a league, two byes) is the maintainer's
stated assumption of current MLB rules; the head-to-head tiebreak chain is not
encoded, so ties that matter stay unresolved and no odds are invented.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import dataclass, field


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
    playoffs: dict[int, Counter[str]] = field(default_factory=dict)


WILD_CARDS = 3
BYES = 2


H2H = dict[tuple[int, int], int]


def _h2h_order(group: list[int], h2h: H2H | None) -> list[int] | None:
    """Order tied clubs by combined head-to-head win rate, or None if it cannot split them."""
    if h2h is None:
        return None
    pct: dict[int, float] = {}
    for c in group:
        w = sum(h2h.get((c, o), 0) for o in group if o != c)
        n = w + sum(h2h.get((o, c), 0) for o in group if o != c)
        if n == 0:
            return None
        pct[c] = w / n
    if len(set(pct.values())) < len(group):
        return None
    return sorted(group, key=lambda c: -pct[c])


def _rank(
    clubs: list[int], wins: dict[int, int], h2h: H2H | None
) -> tuple[list[int], list[set[int]]]:
    """Clubs best first, plus the groups of equal-win clubs that head-to-head cannot split."""
    order: list[int] = []
    stuck: list[set[int]] = []
    for w in sorted({wins[c] for c in clubs}, reverse=True):
        group = sorted(c for c in clubs if wins[c] == w)
        if len(group) > 1:
            ordered = _h2h_order(group, h2h)
            if ordered is None:
                stuck.append(set(group))
            else:
                group = ordered
        order.extend(group)
    return order, stuck


def _slots(order: list[int], stuck: list[set[int]], k: int, label: str) -> dict[int, str]:
    """`label` for the first k, `out` for the rest, `unresolved` for a stuck group on the line."""
    out = {c: (label if i < k else "out") for i, c in enumerate(order)}
    for group in stuck:
        spots = [order.index(c) for c in group]
        if min(spots) < k <= max(spots):
            for c in group:
                out[c] = "unresolved"
    return out


def playoff_field(
    wins: dict[int, int],
    division: dict[int, str],
    league: dict[str, str],
    h2h: H2H | None = None,
) -> dict[int, str]:
    """Status of each club under the current MLB format (a stated assumption).

    Per league: each division's leader plus the three best remaining records make
    the field, and the two best division winners take byes. Ties on wins are split
    by combined head-to-head record among the tied clubs when `h2h` (club, club) ->
    wins is given. The later tiebreakers (intradivision record onward) are NOT
    encoded: a tie that head-to-head cannot split and that changes a club's result
    is `unresolved`, never guessed. Statuses: `bye`, `in`, `out`, `unresolved`.
    """
    out: dict[int, str] = {}
    for lg in sorted(set(league.values())):
        clubs = [c for c in wins if league[division[c]] == lg]
        winners: list[int] = []
        shaky: set[int] = set()
        for d in sorted({division[c] for c in clubs}):
            order, stuck = _rank([c for c in clubs if division[c] == d], wins, h2h)
            winners.append(order[0])
            for group in stuck:
                if order[0] in group:
                    shaky |= group
        rest, stuck = _rank([c for c in clubs if c not in winners], wins, h2h)
        wc = _slots(rest, stuck, WILD_CARDS, "in")
        if shaky:
            wc = {c: "unresolved" if v != "out" or wins[c] >= wins[rest[WILD_CARDS - 1]] else v
                  for c, v in wc.items()}  # fmt: skip
        out.update(wc)
        seeds, sstuck = _rank(winners, wins, h2h)
        top = _slots(seeds, sstuck, BYES, "bye")
        out.update({c: "in" if v == "out" else v for c, v in top.items()})
        for c in shaky:
            out[c] = "unresolved"
    return out


def _u(seed: str, draw: int, pk: int) -> float:
    h = hashlib.sha256(f"{seed}/{draw}/{pk}".encode()).digest()
    return int.from_bytes(h[:8], "big") / 2**64


def simulate(
    games: list[Game],
    record: dict[int, tuple[int, int]],
    division: dict[int, str],
    draws: int,
    seed: str,
    league: dict[str, str] | None = None,
    h2h: H2H | None = None,
) -> Result:
    """Draw every remaining game once and tally wins and division leaders.

    Args:
        games: Remaining scheduled games. A duplicate `pk` is refused.
        record: Club to (wins, losses) already completed.
        division: Club to division name. Every club in a game must appear.
        draws: Number of seasons.
        seed: Seed text. Each (seed, draw, game) has its own stream, so game
            and club order cannot change a result.
        league: Division name to league name. When given, tally playoff statuses.
        h2h: Head-to-head wins already played, (club, club) -> wins. Simulated games add to it.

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
    po: dict[int, Counter[str]] = {c: Counter() for c in clubs} if league else {}
    for i in range(draws):
        w = {c: record.get(c, (0, 0))[0] for c in clubs}
        lo = {c: record.get(c, (0, 0))[1] for c in clubs}
        hh = dict(h2h) if h2h is not None else None
        for g in sorted(games, key=lambda x: x.pk):
            home_won = _u(seed, i, g.pk) < g.p_home
            win, lose = (g.home, g.away) if home_won else (g.away, g.home)
            w[win] += 1
            lo[lose] += 1
            if hh is not None:
                hh[(win, lose)] = hh.get((win, lose), 0) + 1
        if sum(w.values()) != sum(lo.values()):
            raise ValueError("league wins differ from league losses")
        for c in clubs:
            wins_hist[c][w[c]] += 1
        if league:
            for c, st in playoff_field(w, division, league, hh).items():
                po[c][st] += 1
        for d in first:
            members = [c for c in clubs if division[c] == d]
            top = max(w[c] for c in members)
            leaders = [c for c in members if w[c] == top]
            first[d]["unresolved_tie" if len(leaders) > 1 else str(leaders[0])] += 1
    for d, counts in first.items():
        if sum(counts.values()) != draws:
            raise ValueError(f"division {d} probabilities do not sum to one")
    for c, counts in po.items():
        if sum(counts.values()) != draws:
            raise ValueError(f"club {c} playoff statuses do not sum to one")
    return Result(draws, wins_hist, first, po)
