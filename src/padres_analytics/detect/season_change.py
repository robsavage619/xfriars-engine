"""Did a hitter's season change? One test that already counts the looking.

Splitting a season wherever it looks best, for every hitter, on every measure, every day,
finds a big gap in nearly any season of shuffled games. So the split, the hitters, the
measures and the days are all inside one bar: ``BAR`` is the size of gap that a club-season
of games in random order reaches 5% of the time, looked at every day from every split.

Calibrated on shuffled 2026 seasons of 14 MLB clubs, in three-game blocks so a hot series
stays together. It assumes a full season of looks, so one look in May is stricter than 5%.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    import duckdb

BAR = 4.3
MIN_BEFORE_PA, MIN_RECENT_PA = 100, 150
MIN_BEFORE_BBE, MIN_RECENT_BBE = 70, 100
# Share of a hitter's game-log plate appearances the pitch table must hold to read strikeouts.
MIN_PITCH_COVERAGE = 0.95


@dataclass(frozen=True)
class Shift:
    """A hitter's recent stretch against all his earlier games this season, on one measure."""

    measure: str
    before: float
    recent: float
    before_n: int
    recent_n: int
    z: float
    half: float
    """Half-width of the interval that covers every split and day searched."""
    series: list[float]
    recent_games: int
    recent_from: date
    recent_to: date

    @property
    def cleared(self) -> bool:
        """Whether the change is larger than a season of shuffled games usually shows."""
        return abs(self.z) >= BAR

    @property
    def p_season(self) -> float:
        """Chance that some hitter on a club shows a gap this large on some day of the season."""
        return min(1.0, 0.05 * math.exp(-4.2 * (abs(self.z) - BAR)))


def strongest_split(
    total: np.ndarray, n: np.ndarray, min_before: int, min_recent: int, squares: np.ndarray | None
) -> tuple[int, float, float] | None:
    """The split of games into earlier and recent with the largest standardized gap.

    Args:
        total: Per-game sum of the measure, in date order.
        n: Per-game chances (plate appearances or batted balls).
        min_before: Chances needed before the split.
        min_recent: Chances needed after it.
        squares: Per-game sum of squares; None for a yes-or-no outcome.

    Returns:
        Games before the split, z (recent minus earlier) and its standard error, or None when
        no split leaves enough on both sides.
    """
    cx, cn = np.cumsum(total), np.cumsum(n)
    x0, n0 = cx[:-1], cn[:-1]
    x1, n1 = cx[-1] - x0, cn[-1] - n0
    ok = np.flatnonzero((n0 >= min_before) & (n1 >= min_recent))
    if not len(ok):
        return None
    mean = cx[-1] / cn[-1]
    var = mean * (1 - mean) if squares is None else squares.sum() / cn[-1] - mean**2
    if var <= 0:
        return None
    se = np.sqrt(var * (1 / n0[ok] + 1 / n1[ok]))
    z = (x1[ok] / n1[ok] - x0[ok] / n0[ok]) / se
    i = int(np.abs(z).argmax())
    return int(ok[i]) + 1, float(z[i]), float(se[i])


def _shift(
    measure: str, rows: list[tuple], min_before: int, min_recent: int, *, spread: bool = False
) -> Shift | None:
    """Build a :class:`Shift` from ``(date, sum, chances[, squares])`` game rows."""
    if not rows:
        return None
    x, n = (np.array([float(r[i]) for r in rows]) for i in (1, 2))
    sq = np.array([float(r[3]) for r in rows]) if spread else None
    split = strongest_split(x, n, min_before, min_recent, sq)
    if split is None:
        return None
    k, z, se = split
    # Trailing 15 games: one game's rate is a coin flip and draws as noise.
    series = [float(x[max(0, i - 14) : i + 1].sum() / n[max(0, i - 14) : i + 1].sum()) for i in range(14, len(x))]  # noqa: E501  # fmt: skip
    return Shift(
        measure=measure,
        before=float(x[:k].sum() / n[:k].sum()),
        recent=float(x[k:].sum() / n[k:].sum()),
        before_n=int(n[:k].sum()),
        recent_n=int(n[k:].sum()),
        z=z,
        half=BAR * se,
        series=series,
        recent_games=len(x) - k,
        recent_from=rows[k][0],
        recent_to=rows[-1][0],
    )


def plate_shifts(
    conn: duckdb.DuckDBPyConnection, player_id: int, season: int, as_of: date
) -> list[Shift]:
    """On-base, walk and strikeout shifts in his games through ``as_of``."""
    log = conn.execute(
        """
        SELECT game_date, hits + bb + hbp, ab + bb + hbp, bb FROM player_game_batting
        WHERE player_id = ? AND season = ? AND game_date <= ? AND (ab + bb + hbp) > 0
        ORDER BY game_date, game_pk
        """,
        [player_id, season, as_of],
    ).fetchall()
    pitches = conn.execute(
        """
        WITH p AS (
          SELECT game_pk, game_date, type, description,
            count(*) FILTER (WHERE type = 'S') OVER (PARTITION BY game_pk, at_bat_number) AS s,
            row_number() OVER (
              PARTITION BY game_pk, at_bat_number ORDER BY pitch_number DESC) AS last
          FROM statcast_batter_pitches
          WHERE batter_id = ? AND season = ? AND game_type = 'R' AND game_date <= ?)
        SELECT min(game_date),
          count(*) FILTER (WHERE type = 'S' AND s >= 3 AND
            description NOT IN ('foul', 'hit_into_play')), count(*)
        FROM p WHERE last = 1 GROUP BY game_pk ORDER BY 1, game_pk
        """,
        [player_id, season, as_of],
    ).fetchall()
    if sum(r[2] for r in pitches) < MIN_PITCH_COVERAGE * sum(r[2] for r in log):
        pitches = []  # a hitter's missing games would read as a change
    found = [
        _shift("on_base", log, MIN_BEFORE_PA, MIN_RECENT_PA),
        _shift("walks", [(r[0], r[3], r[2]) for r in log], MIN_BEFORE_PA, MIN_RECENT_PA),
        _shift("strikeouts", pitches, MIN_BEFORE_PA, MIN_RECENT_PA),
    ]
    return [s for s in found if s is not None]


def contact_shift(
    conn: duckdb.DuckDBPyConnection, player_id: int, season: int, as_of: date
) -> Shift | None:
    """Expected wOBA on contact, from batted balls up to ``as_of``."""
    rows = conn.execute(
        """
        SELECT min(game_date), sum(estimated_woba), count(*), sum(estimated_woba ** 2)
        FROM statcast_batted_balls
        WHERE player_id = ? AND season = ? AND game_type = 'R' AND game_date <= ?
          AND estimated_woba IS NOT NULL
        GROUP BY game_pk ORDER BY 1, game_pk
        """,
        [player_id, season, as_of],
    ).fetchall()
    return _shift("contact", rows, MIN_BEFORE_BBE, MIN_RECENT_BBE, spread=True)
