"""Pitch ingest for the whole Padres staff and a league sample for benchmarks.

``ingest_roster_events`` only fetches pitchers whose roster status is Active, so
a pitcher on the injured list or just acquired is silently absent. The staff here
is every pitcher Padres-attached that season (any roster status, or a Padres
season line), and the result names each pitcher that returned no rows.

The league sample stores one aggregate row per pitcher (``league_pitcher_sample``),
not raw pitches, so Padres-scoped pitch queries stay Padres-only. Run with
``uv run python -m padres_analytics.ingest.pitch_staff <season> [staff|league|all]``.
"""

from __future__ import annotations

import logging
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from padres_analytics.config import PADRES_TEAM_ID
from padres_analytics.detect.aggregates import _SWING, _WHIFF
from padres_analytics.detect.pitch_percentiles import FASTBALL_TYPES, STATCAST_FIRST_SEASON
from padres_analytics.ingest.runs import record_run, refuse_short
from padres_analytics.ingest.statcast_events import ingest_pitches_for

if TYPE_CHECKING:
    import duckdb

logger = logging.getLogger(__name__)

Fetch = Callable[[str, str, int], Any]

_OUTS_SQL = (
    "SUM(CAST(split_part(ip, '.', 1) AS INTEGER) * 3 "
    "+ COALESCE(TRY_CAST(split_part(ip, '.', 2) AS INTEGER), 0))"
)
_FB_IN = ", ".join(f"'{t}'" for t in FASTBALL_TYPES)


def staff_pitcher_ids(conn: duckdb.DuckDBPyConnection, season: int) -> list[tuple[int, str | None]]:
    """Every pitcher attached to the Padres that season, whatever his roster status."""
    rows = conn.execute(
        """
        SELECT player_id, ANY_VALUE(player_name) FROM (
            SELECT player_id, player_name FROM team_rosters
            WHERE season = ? AND team_id = ? AND position_code = 'P'
            UNION ALL
            SELECT player_id, player_name FROM player_season_pitching
            WHERE season = ? AND team_id = ?
        ) GROUP BY player_id ORDER BY 2
        """,
        [season, PADRES_TEAM_ID, season, PADRES_TEAM_ID],
    ).fetchall()
    return [(int(pid), name) for pid, name in rows]


def ingest_staff_pitches(conn: duckdb.DuckDBPyConnection, season: int) -> dict[str, int]:
    """Ingest the whole staff and report, loudly, who returned nothing."""
    staff = staff_pitcher_ids(conn, season)
    if not staff:
        raise RuntimeError(
            f"no Padres pitchers found for {season} in team_rosters or player_season_pitching; "
            "run `pad ingest roster` / pitcher seasons first"
        )
    results = ingest_pitches_for(conn, season, staff, track_source="pitch_staff")
    empty = sorted(name for name, n in results.items() if n == 0)
    if empty:
        logger.warning("staff pitches: %d of %d returned 0 rows: %s", len(empty), len(staff), empty)
    return results


def league_sample_ids(
    conn: duckdb.DuckDBPyConnection, season: int, starters: int = 60, relievers: int = 60
) -> list[tuple[int, str | None]]:
    """Non-Padres pitchers: top starters by innings plus top relievers by innings.

    Stratified because relievers throw harder; sampling innings leaders alone
    would rank every reliever's velocity against starters.
    """
    base = f"""
        SELECT player_id, ANY_VALUE(player_name) AS name, {_OUTS_SQL} AS outs,
               SUM(gs) AS gs, SUM(games) AS games
        FROM player_season_pitching
        WHERE season = ?
        GROUP BY player_id
        HAVING bool_and(team_id <> {int(PADRES_TEAM_ID)})
    """
    out: list[tuple[int, str | None]] = []
    for cond, n in (("gs >= 10", starters), ("gs < 5 AND games >= 25", relievers)):
        rows = conn.execute(
            f"SELECT player_id, name FROM ({base}) WHERE {cond} ORDER BY outs DESC LIMIT {int(n)}",
            [season],
        ).fetchall()
        out.extend((int(p), nm) for p, nm in rows)
    return out


def _default_fetch(start: str, end: str, pitcher_id: int) -> Any:
    import pybaseball

    return pybaseball.statcast_pitcher(start, end, pitcher_id)


def ingest_league_sample(
    conn: duckdb.DuckDBPyConnection,
    season: int,
    pitchers: list[tuple[int, str | None]],
    *,
    fetch: Fetch = _default_fetch,
    delay_seconds: float = 0.5,
) -> dict[str, int]:
    """Fetch each sampled pitcher and store his season aggregate (regular season only).

    Args:
        conn: Write-mode padres.db connection.
        season: Season year; must be inside Statcast coverage (2015+).
        pitchers: ``(id, name)`` pairs from :func:`league_sample_ids`.
        fetch: ``(start, end, pitcher_id) -> DataFrame``; injectable for offline tests.
        delay_seconds: Pause between pitchers.

    Returns:
        Pitches counted per pitcher; failures and empties are 0 and logged.
    """
    if season < STATCAST_FIRST_SEASON:
        raise ValueError(f"league sample needs Statcast coverage (2015+), got {season}")
    results: dict[str, int] = {}
    now = datetime.now(UTC).replace(tzinfo=None)
    for pid, name in pitchers:
        key = name or str(pid)
        try:
            with record_run(conn, f"baseball-savant/league-sample/{season}/{pid}") as run:
                df = fetch(f"{season}-03-01", f"{season}-11-30", pid)
                n = _store_aggregate(conn, season, pid, name, df, now)
                run["rows_written"] = n
                results[key] = n
        except Exception as exc:
            logger.error("league sample failed for pitcher=%d: %s", pid, exc)
            results[key] = 0
        time.sleep(delay_seconds)
    empty = sorted(k for k, n in results.items() if n == 0)
    if empty:
        logger.warning("league sample: %d of %d empty/failed: %s", len(empty), len(results), empty)
    return results


def _store_aggregate(
    conn: duckdb.DuckDBPyConnection,
    season: int,
    pitcher_id: int,
    name: str | None,
    df: Any,
    now: datetime,
) -> int:
    refuse_short(
        conn,
        "league_pitcher_sample",
        "pitcher_id = ? AND season = ?",
        [pitcher_id, season],
        0 if df is None or len(df) == 0 else 1,
    )
    conn.execute(
        "DELETE FROM league_pitcher_sample WHERE pitcher_id = ? AND season = ?",
        [pitcher_id, season],
    )
    if df is None or len(df) == 0:
        return 0
    conn.register("_lg_pitches", df)
    try:
        row = conn.execute(
            f"""
            SELECT COUNT(*),
                   COUNT(*) FILTER (WHERE pitch_type IN ({_FB_IN})),
                   AVG(release_speed) FILTER (WHERE pitch_type IN ({_FB_IN})),
                   COUNT(*) FILTER (WHERE {_SWING}),
                   COUNT(*) FILTER (WHERE {_WHIFF})
            FROM _lg_pitches
            WHERE pitch_type IS NOT NULL AND COALESCE(game_type, 'R') = 'R'
            """
        ).fetchone()
    finally:
        conn.unregister("_lg_pitches")
    if row is None or not row[0]:
        return 0
    conn.execute(
        "INSERT INTO league_pitcher_sample VALUES (?,?,?,?,?,?,?,?,?)",
        [pitcher_id, name, season, *row, now],
    )
    return int(row[0])


def main(argv: list[str]) -> int:
    """CLI entry: ``<season> [staff|league|all]``. Computes percentiles after league."""
    from padres_analytics.detect.pitch_percentiles import compute_pitch_percentiles
    from padres_analytics.storage.db import connect
    from padres_analytics.storage.schemas import initialize

    logging.basicConfig(level=logging.INFO)
    season = int(argv[0])
    what = argv[1] if len(argv) > 1 else "all"
    with connect(migrate=True) as conn:
        initialize(conn)
        if what in ("staff", "all"):
            ingest_staff_pitches(conn, season)
        if what in ("league", "all"):
            ingest_league_sample(conn, season, league_sample_ids(conn, season))
        print(f"percentile rows: {compute_pitch_percentiles(conn, season)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
