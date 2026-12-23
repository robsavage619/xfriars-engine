"""One strike zone for two seasons.

The tracked zone is not the same zone every year. Through 2025 it was set pitch by pitch; in
2026 it is one height per hitter. Rates that split
pitches into strikes and balls cannot be compared across that line as filed.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    import duckdb

HALF_WIDTH = 0.83  # feet, half the plate plus a ball
BALL = 0.121  # feet, radius; with it the filed zone is reproduced on 99.9% of pitches
MIN_LOCATED = 0.95


def beyond_edge(px: np.ndarray, pz: np.ndarray, top: np.ndarray, bot: np.ndarray) -> np.ndarray:
    """Feet a pitch passed outside the strike zone; negative inside it."""
    return np.maximum(np.abs(px) - HALF_WIDTH, np.maximum(pz - top, bot - pz) - BALL)


def chase_under_one_zone(
    conn: duckdb.DuckDBPyConnection, season: int, *, min_outside: int
) -> dict[int, tuple[float, float, int] | None]:
    """Chase rate of ``season`` and of the season before, both read with one zone per hitter.

    The tracked zone was redefined between 2025 and 2026: the same
    swings at the same pitches can count as more or less chasing. Each hitter's average
    zone in ``season`` is applied to both years.

    Returns:
        By hitter with ``min_outside`` pitches outside that zone in both seasons: percent
        before, percent in ``season``, pitches outside in ``season``. None when his zone, or
        the height or side of more than 1 pitch in 20, is missing in either season.
    """
    from padres_analytics.detect.aggregates import _SWING
    from padres_analytics.detect.sql import regular_season_sql, resolve_table

    src = resolve_table(conn, "statcast_batter_pitches")
    rows = conn.execute(
        f"""WITH p AS (SELECT batter_id, season = $season AS now, plate_x, plate_z, sz_top, sz_bot,
              ({_SWING})::INT AS swing, plate_x IS NOT NULL AND plate_z IS NOT NULL AS located
            FROM {src} WHERE season IN ($season - 1, $season) AND {regular_season_sql(conn, src)}),
        his AS (SELECT batter_id, avg(sz_top) FILTER (now) AS top, avg(sz_bot) FILTER (now) AS bot,
              avg(located::INT) FILTER (now) AS now_located,
              avg(located::INT) FILTER (NOT now) AS then_located
            FROM p GROUP BY 1 HAVING count(*) FILTER (now) > 0 AND count(*) FILTER (NOT now) > 0),
        o AS (SELECT p.* FROM p JOIN his USING (batter_id)
            WHERE abs(plate_x) > {HALF_WIDTH} OR plate_z > top + {BALL} OR plate_z < bot - {BALL}),
        n AS (SELECT batter_id, 100 * avg(swing) FILTER (NOT now) AS before,
              100 * avg(swing) FILTER (now) AS after, count(*) FILTER (now) AS n_now,
              count(*) FILTER (NOT now) AS n_then FROM o GROUP BY 1)
        SELECT batter_id, before, after, n_now, n_now >= $least AND n_then >= $least,
          top IS NOT NULL AND bot IS NOT NULL AND least(now_located, then_located) >= {MIN_LOCATED}
        FROM his LEFT JOIN n USING (batter_id)""",
        {"season": season, "least": min_outside},
    ).fetchall()
    return {
        int(b): (float(x), float(y), int(n)) if known else None
        for b, x, y, n, enough, known in rows
        if enough or not known
    }
