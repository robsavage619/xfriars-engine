"""Win probability after each plate appearance, for the team's finished postseason games.

One ``game_win_probability`` row per plate appearance, straight from the MLB Stats API
``winProbability`` feed (a modeled estimate, stored as given). Which side the Padres were on
is read from ``statcast_pitches``: a Padres pitcher on the mound in a top half means the Padres
were home. A game whose side cannot be read is named in the return value, never guessed.
Run with ``uv run pad ingest win-probability``.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from padres_analytics.ingest.mlb_api import MlbApiError, MlbStatsClient
from padres_analytics.ingest.runs import record_run, settle

if TYPE_CHECKING:
    import duckdb

logger = logging.getLogger(__name__)

POSTSEASON = ("F", "D", "L", "W")


def padres_side(plays: list[dict[str, Any]], padres_pitchers: set[int]) -> str | None:
    """``'home'`` or ``'away'``, from which half-innings a Padres pitcher worked; else None."""
    sides: set[str] = set()
    for p in plays:
        pitcher = p.get("matchup", {}).get("pitcher", {}).get("id")
        if pitcher in padres_pitchers:
            sides.add("home" if p["about"]["halfInning"] == "top" else "away")
    return sides.pop() if len(sides) == 1 else None


def parse_rows(
    plays: list[dict[str, Any]], game_pk: int, game_date: Any, game_type: str, side: str
) -> list[tuple[Any, ...]]:
    """One tuple per plate appearance, in table column order (without ingested_at)."""
    rows = []
    for p in plays:
        about, res = p["about"], p["result"]
        rows.append(
            (
                game_pk,
                int(p["atBatIndex"]),
                game_date,
                game_type,
                about.get("inning"),
                about.get("halfInning"),
                res.get("event"),
                res.get("description"),
                res.get("awayScore"),
                res.get("homeScore"),
                p.get("awayTeamWinProbability"),
                p.get("homeTeamWinProbability"),
                p.get("homeTeamWinProbabilityAdded"),
                p.get("leverageIndex"),
                side,
            )
        )
    return rows


def ingest_win_probability(conn: duckdb.DuckDBPyConnection, season: int) -> tuple[int, list[int]]:
    """Fetch and upsert win probability for the team's stored postseason games.

    Args:
        conn: Write-mode padres.db connection (``statcast_pitches`` already ingested).
        season: Season year.

    Returns:
        ``(rows written, game_pks whose feed failed, was empty or had no readable side)``.
    """
    games = conn.execute(
        "SELECT game_pk, MIN(game_date), MIN(game_type) FROM statcast_pitches "
        f"WHERE season = ? AND game_type IN ({', '.join('?' * len(POSTSEASON))}) "
        "GROUP BY game_pk ORDER BY MIN(game_date)",
        [season, *POSTSEASON],
    ).fetchall()
    rows = 0
    missed: list[int] = []
    with record_run(conn, f"mlb-stats-api/win-probability/{season}") as run:
        with MlbStatsClient() as client:
            for game_pk, game_date, game_type in games:
                pitchers = {
                    r[0]
                    for r in conn.execute(
                        "SELECT DISTINCT pitcher_id FROM statcast_pitches WHERE game_pk = ?",
                        [game_pk],
                    ).fetchall()
                }
                try:
                    plays = client.win_probability(game_pk)
                    side = padres_side(plays, pitchers)
                    batch = parse_rows(plays, game_pk, game_date, game_type, side or "")
                except (MlbApiError, KeyError) as exc:
                    logger.error("win probability: game %s failed: %s", game_pk, exc)
                    missed.append(game_pk)
                    continue
                if not plays or side is None:
                    logger.error("win probability: game %s empty or side unreadable", game_pk)
                    missed.append(game_pk)
                    continue
                conn.executemany(
                    "INSERT INTO game_win_probability (game_pk, at_bat_index, game_date, "
                    "game_type, inning, half_inning, event, description, away_score, "
                    "home_score, away_wp, home_wp, home_wpa, leverage_index, padres_side) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT (game_pk, at_bat_index) DO UPDATE SET "
                    "event = EXCLUDED.event, description = EXCLUDED.description, "
                    "away_score = EXCLUDED.away_score, home_score = EXCLUDED.home_score, "
                    "away_wp = EXCLUDED.away_wp, home_wp = EXCLUDED.home_wp, "
                    "home_wpa = EXCLUDED.home_wpa, leverage_index = EXCLUDED.leverage_index, "
                    "padres_side = EXCLUDED.padres_side, ingested_at = now()",
                    batch,
                )
                rows += len(batch)
        settle(run, rows, [f"game {pk}" for pk in missed])
    return rows, missed
