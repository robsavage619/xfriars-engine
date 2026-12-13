"""Team-level DB refresh — the one pull that keeps the engine current.

Shared by ``pad sync`` and the app's Sync button so they never drift. Each step
is fault-isolated: a failure is recorded and the remaining steps still run, so a
flaky single source can't abort the whole refresh.
"""

from __future__ import annotations

import logging
from datetime import date
from typing import TYPE_CHECKING, NamedTuple

from padres_analytics.config import PADRES_TEAM_ID

if TYPE_CHECKING:
    import duckdb

logger = logging.getLogger(__name__)


class StepResult(NamedTuple):
    """Outcome of one ingest step."""

    name: str
    ok: bool
    detail: str


MOVES_STEPS = frozenset({"roster", "current-roster", "transactions"})


def run_sync(
    conn: duckdb.DuckDBPyConnection, season: int, only: frozenset[str] | None = None
) -> list[StepResult]:
    """Refresh every table the engine reads, so they all reach the same date.

    Order matters: seasons are pulled before game logs and events (both read the
    season's player list), the league pitch append before the per-player ingests (after
    cutover they only record who is tracked), and team events before the league fill, which
    then skips them. The roster pull carries IL status, which keeps the availability
    filter accurate. The league fill is throttled and takes a long time.

    Args:
        conn: Write connection to padres.db (already initialized).
        season: Season year to refresh.
        only: Run just these steps (the offseason's daily pull is ``MOVES_STEPS``).
            ``None`` runs every step.

    Returns:
        One ``StepResult`` per step, in run order.
    """
    from padres_analytics.ingest.mlb_api import (
        ingest_game_logs,
        ingest_gamebox,
        ingest_league_pitcher_seasons,
        ingest_league_player_seasons,
        ingest_pitcher_seasons,
        ingest_player_seasons,
        ingest_roster,
        ingest_schedule,
        ingest_standings,
        ingest_transactions,
    )
    from padres_analytics.ingest.statcast import ingest_statcast

    steps = [
        ("standings", lambda c: ingest_standings(c, season)),
        ("gamebox", lambda c: ingest_gamebox(c, season)),
        # After the box scores: they say whether the season is over.
        ("roster", lambda c: ingest_roster(c, season)),
        ("current-roster", lambda c: _current_roster(c, season)),
        # Through today, not the season's end: the winter moves are the news.
        ("transactions", lambda c: ingest_transactions(c, date(season, 1, 1), date.today())),
        ("schedule", lambda c: ingest_schedule(c, season)),
        ("statcast", lambda c: ingest_statcast(c, season)),
        ("player-seasons", lambda c: ingest_player_seasons(c, season - 6, season)),
        ("pitcher-seasons", lambda c: ingest_pitcher_seasons(c, season - 6, season)),
        (
            "league-seasons",
            lambda c: _checked(ingest_league_player_seasons(c, season, season)),
        ),
        (
            "league-pitching",
            lambda c: _checked(ingest_league_pitcher_seasons(c, season)),
        ),
        ("game-logs", lambda c: ingest_game_logs(c, season)),
        ("league-windows", lambda c: _league_windows(c, season)),
        ("league-pitches", lambda c: _league_pitches(c, season)),
        ("team-events", lambda c: _team_events(c, season)),
        ("league-events", lambda c: _league_events(c, season)),
    ]
    results: list[StepResult] = []
    for name, fn in steps:
        if only is not None and name not in only:
            continue
        try:
            n = fn(conn)
            detail = str(n) if isinstance(n, (int, str)) else "ok"
            results.append(StepResult(name, True, detail))
        except Exception as exc:
            logger.warning("sync step %s failed: %s", name, exc)
            results.append(StepResult(name, False, str(exc)))
    return results


def _last_game(conn: duckdb.DuckDBPyConnection, season: int) -> date:
    row = conn.execute(
        "SELECT MAX(game_date) FROM game_schedule WHERE season = ?", [season]
    ).fetchone()
    if not row or row[0] is None:
        raise RuntimeError(f"no completed games stored for {season}")
    return row[0]


def _checked(tally: dict[str, int]) -> str:
    """Turn a partial failure into a failed step."""
    if tally["failed"]:
        raise RuntimeError(f"{tally['failed']} failed: {tally}")
    return str(tally["rows"])


def _league_windows(conn: duckdb.DuckDBPyConnection, season: int) -> int:
    from padres_analytics.ingest.mlb_api import ingest_league_windows

    # Anchored to the last game: windows ending "today" are empty all winter.
    return ingest_league_windows(conn, season, _last_game(conn, season))


def _league_pitches(conn: duckdb.DuckDBPyConnection, season: int) -> str:
    """Append the newest league Statcast pitches, never past the last stored game."""
    from datetime import timedelta

    from padres_analytics.ingest.league_append import run_append

    end = min(date.today() - timedelta(days=1), _last_game(conn, season))
    result = run_append(conn, None, end)
    return f"{result.rows} rows" + (f"; {len(result.empty)} empty days" if result.empty else "")


def _team_events(conn: duckdb.DuckDBPyConnection, season: int) -> str:
    """Event data for everyone who played for the team, not just today's roster."""
    from padres_analytics.ingest.statcast_events import (
        ingest_batted_balls_for,
        ingest_batter_pitches_for,
        ingest_pitches_for,
    )

    def players(table: str, extra: str) -> list[tuple[int, str | None]]:
        return conn.execute(
            f"SELECT player_id, MAX(player_name) FROM {table} "
            f"WHERE season = ? AND team_id = ? {extra} GROUP BY player_id",
            [season, PADRES_TEAM_ID],
        ).fetchall()

    batters = players("player_season_batting", "AND ab > 0")
    pitchers = players("player_season_pitching", "")
    tallies = [
        ingest_batted_balls_for(conn, season, batters),
        ingest_batter_pitches_for(conn, season, batters),
        ingest_pitches_for(conn, season, pitchers),
    ]
    rows = sum(sum(t.values()) for t in tallies)
    empty = sorted({name for t in tallies for name, n in t.items() if not n})
    return f"{rows} rows" + (f"; no data for {', '.join(empty)}" if empty else "")


def _league_events(conn: duckdb.DuckDBPyConnection, season: int) -> str:
    from padres_analytics.ingest.statcast_events import LEAGUE_GROUPS, ingest_league_events

    last = _last_game(conn, season)
    rows = failed = 0
    for group in LEAGUE_GROUPS:
        tally = ingest_league_events(conn, season, group, fresh_through=last)
        rows += tally["rows"]
        failed += tally["failed"]
    return _checked({"rows": rows, "failed": failed})


def _current_roster(conn: duckdb.DuckDBPyConnection, season: int) -> str:
    """After the season, file today's 40-man under the next one."""
    from padres_analytics.ingest.mlb_api import ingest_roster
    from padres_analytics.storage.coverage import default_season, expected_through

    today = date.today()
    if season != default_season(today) or expected_through(conn, season, today) >= today:
        return "not needed"
    return str(ingest_roster(conn, season + 1, live=True))
