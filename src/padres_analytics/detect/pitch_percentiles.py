"""League percentiles for pitcher fastball velocity and whiff rate (stored, SQL-only).

The ranking population is the league sample (``league_pitcher_sample``) plus the
Padres staff, aggregated from ``statcast_pitches``. A pitcher on both sides
counts once, from the full pitch rows. Percentiles are ``PERCENT_RANK`` over that
population; the population size is stored beside every row so a card can say
"of N sampled pitchers" and never "of MLB".
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from padres_analytics.detect.aggregates import _SWING, _WHIFF

if TYPE_CHECKING:
    import duckdb

logger = logging.getLogger(__name__)

STATCAST_FIRST_SEASON = 2015
FASTBALL_TYPES = ("FF", "SI")
MIN_FASTBALLS = 150
MIN_SWINGS = 100
MIN_POPULATION = 30

_FB_IN = ", ".join(f"'{t}'" for t in FASTBALL_TYPES)

_POPULATION_SQL = f"""
    WITH padre AS (
        SELECT pitcher_id,
               ANY_VALUE(pitcher_name) AS pitcher_name,
               COUNT(*) FILTER (WHERE pitch_type IN ({_FB_IN})) AS fb_pitches,
               AVG(release_speed) FILTER (WHERE pitch_type IN ({_FB_IN})) AS fb_velo,
               COUNT(*) FILTER (WHERE {_SWING}) AS swings,
               COUNT(*) FILTER (WHERE {_WHIFF}) AS whiffs
        FROM statcast_pitches
        WHERE season = ?
          AND COALESCE(game_type, 'R') = 'R'
          AND EXTRACT(YEAR FROM game_date) >= {STATCAST_FIRST_SEASON}
        GROUP BY pitcher_id
    ),
    pop AS (
        SELECT pitcher_id, pitcher_name, fb_pitches, fb_velo, swings, whiffs, TRUE AS is_padre
        FROM padre
        UNION ALL
        SELECT pitcher_id, pitcher_name, fb_pitches, fb_velo, swings, whiffs, FALSE
        FROM league_pitcher_sample
        WHERE season = ?
          AND season >= {STATCAST_FIRST_SEASON}
          AND pitcher_id NOT IN (SELECT pitcher_id FROM padre)
    ),
    metrics AS (
        SELECT pitcher_id, pitcher_name, 'fb_velo' AS metric, fb_velo AS value,
               fb_pitches AS sample_n, is_padre
        FROM pop WHERE fb_pitches >= {MIN_FASTBALLS} AND fb_velo IS NOT NULL
        UNION ALL
        SELECT pitcher_id, pitcher_name, 'whiff_rate', 100.0 * whiffs / swings,
               swings, is_padre
        FROM pop WHERE swings >= {MIN_SWINGS}
    )
    SELECT ? AS season, pitcher_id, pitcher_name, metric, value, sample_n,
           100.0 * PERCENT_RANK() OVER (PARTITION BY metric ORDER BY value) AS percentile,
           COUNT(*) OVER (PARTITION BY metric) AS population,
           is_padre, CAST(now() AS TIMESTAMP) AS computed_at
    FROM metrics
"""


def compute_pitch_percentiles(conn: duckdb.DuckDBPyConnection, season: int) -> int:
    """Rank every pitcher in the population on fastball velocity and whiff rate.

    Replaces the season's stored rows. Writes nothing when a metric's population
    is below ``MIN_POPULATION``: a percentile off a handful of pitchers reads as
    a league rank and is not one.

    Args:
        conn: Write-mode padres.db connection.
        season: Season year (coverage starts at 2015).

    Returns:
        Rows stored.
    """
    if season < STATCAST_FIRST_SEASON:
        logger.warning("pitch percentiles: %d is before Statcast coverage, skipped", season)
        return 0

    rows = conn.execute(_POPULATION_SQL, [season, season, season]).fetchall()
    sizes = {r[3]: r[7] for r in rows}
    thin = [m for m, n in sizes.items() if n < MIN_POPULATION]
    if thin or not rows:
        logger.warning(
            "pitch percentiles: season %d population too thin for %s (floor %d), nothing stored",
            season,
            ", ".join(thin) or "any metric",
            MIN_POPULATION,
        )
        conn.execute("DELETE FROM pitch_league_percentiles WHERE season = ?", [season])
        return 0

    conn.execute("DELETE FROM pitch_league_percentiles WHERE season = ?", [season])
    conn.execute(
        "INSERT INTO pitch_league_percentiles "
        "(season, pitcher_id, pitcher_name, metric, value, sample_n, percentile, "
        "population, is_padre, computed_at) " + _POPULATION_SQL,
        [season, season, season],
    )
    logger.info("pitch percentiles: season %d stored %d rows (%s)", season, len(rows), sizes)
    return len(rows)
