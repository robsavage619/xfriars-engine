"""Section 13.1 reproduction: a club's remaining-game win probabilities and exact tails.

Rebuilds the audit's conditional calculation from schedule rows with this repo's own
exact distribution code. The probability model is the audit's demonstration choice
(a 50-game prior, home share on logit scale), not an estimate of true strength.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from padres_analytics.study import schedule_dist as sd

PRIOR_GAMES = 50
FINAL = "F"


@dataclass(frozen=True)
class Audit:
    """Record to the cutoff, per-game probabilities for the club, and the exact numbers."""

    home_rate: float
    wins: int
    games: int
    probs: tuple[float, ...]
    expected_wins: float
    p_at_least: float
    games_seen: int


def _logit(x: float) -> float:
    return math.log(x / (1 - x))


def audit(
    rows: Sequence[tuple[str, int, int, int | None, int | None, str]],
    club: int,
    cutoff: str,
    threshold: int,
) -> Audit:
    """Rows are (date, home_id, away_id, home_score, away_score, status).

    Games dated through `cutoff` must be final and set the record and home share.
    Every later game of `club` must be unplayed or final; its probability uses only
    the cutoff record.

    Raises:
        ValueError: On a tied final, a nonfinal game on or before the cutoff, or no
            completed games.
    """
    record: Counter[int] = Counter()
    wins: Counter[int] = Counter()
    home = 0
    for date, h, a, hs, as_, status in rows:
        if date > cutoff:
            continue
        if status != FINAL or hs is None or as_ is None or hs == as_:
            raise ValueError(f"game on {date} is not a usable final")
        record.update([h, a])
        wins[h if hs > as_ else a] += 1
        home += int(hs > as_)
    seen = sum(record.values()) // 2
    if seen == 0:
        raise ValueError("no completed games")
    h0 = home / seen

    def skill(team: int) -> float:
        return _logit((wins[team] + PRIOR_GAMES / 2) / (record[team] + PRIOR_GAMES))

    def p_home(h: int, a: int) -> float:
        return 1 / (1 + math.exp(-(_logit(h0) + skill(h) - skill(a))))

    probs = tuple(
        p_home(h, a) if h == club else 1 - p_home(h, a)
        for date, h, a, _, _, _ in rows
        if date > cutoff and club in (h, a)
    )
    dist = sd.win_distribution(list(probs))
    mean, _ = sd.moments(dist)
    return Audit(
        h0, wins[club], record[club], probs, wins[club] + mean,
        sd.tail(dist, threshold, wins[club]), seen,
    )  # fmt: skip
