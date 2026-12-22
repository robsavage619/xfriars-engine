"""Per-game batting order and starting positions for the team, from the MLB boxscore.

One ``player_game_logs`` row per player who started a game (``group_type='lineup'``),
holding the batting slot, the position he started at and the opposing starter's id.
The boxscore carries no pitcher handedness, so the hand is read later from Statcast.
Games the boxscore could not be read for are named in the log and in the return value.
Run with ``uv run pad ingest lineups``.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any

from padres_analytics.config import PADRES_TEAM_ID
from padres_analytics.ingest.mlb_api import MlbApiError, MlbStatsClient
from padres_analytics.ingest.pitching_lines import opposing_pitcher_names
from padres_analytics.ingest.runs import record_run, settle

if TYPE_CHECKING:
    import duckdb

logger = logging.getLogger(__name__)

GROUP = "lineup"


def parse_lineup(box: dict[str, Any], team_id: int) -> list[tuple[int, dict[str, Any]]]:
    """Return ``(player_id, {slot, position})`` for each starter, in batting order.

    A starter's ``battingOrder`` is a multiple of 100 (``"300"`` is the third slot); a
    substitute's is not. The team's ``battingOrder`` list shows who finished each slot, so
    it is not used: a replaced starter appears only in the players map. The position is the
    first one he played, which for a starter is where he began the game.
    """
    for side in ("home", "away"):
        team = box["teams"][side]
        if team["team"]["id"] != team_id:
            continue
        out: list[tuple[int, dict[str, Any]]] = []
        for key, player in team["players"].items():
            pid = key.removeprefix("ID")
            order = str(player.get("battingOrder", ""))
            if not order.isdigit() or int(order) % 100 != 0:
                continue
            played = player.get("allPositions") or [player.get("position") or {}]
            pos = played[0].get("abbreviation")
            if not pos:
                continue
            out.append((int(pid), {"slot": int(order) // 100, "position": pos}))
        return sorted(out, key=lambda r: r[1]["slot"])
    return []


def ingest_lineups(
    conn: duckdb.DuckDBPyConnection,
    season: int,
    team_id: int = PADRES_TEAM_ID,
) -> tuple[int, list[int]]:
    """Fetch and upsert starting lineups for the team's final games in ``game_box``.

    Args:
        conn: Write-mode padres.db connection (``game_box`` already ingested).
        season: Season year.
        team_id: MLB team id.

    Returns:
        ``(rows written, game_pks whose boxscore failed or had no starters)``.
    """
    games = conn.execute(
        "SELECT game_pk, game_date FROM game_box "
        "WHERE EXTRACT(YEAR FROM game_date) = ? AND (home_team_id = ? OR away_team_id = ?) "
        "ORDER BY game_date",
        [season, team_id, team_id],
    ).fetchall()
    rows = 0
    missed: list[int] = []
    with record_run(conn, f"mlb-stats-api/lineups/{team_id}/{season}") as run:
        with MlbStatsClient() as client:
            for game_pk, game_date in games:
                try:
                    box = client.boxscore(game_pk)
                    lineup = parse_lineup(box, team_id)
                    names = opposing_pitcher_names(box, team_id)
                except (MlbApiError, KeyError) as exc:
                    logger.error("lineups: game %s failed: %s", game_pk, exc)
                    missed.append(game_pk)
                    continue
                if not lineup:
                    logger.error("lineups: game %s has no starters for team", game_pk)
                    missed.append(game_pk)
                    continue
                opp_starter = next((p for p, i in names.items() if i["started"]), None)
                for pid, info in lineup:
                    conn.execute(
                        "INSERT INTO player_game_logs "
                        "(game_pk, player_id, team_id, game_date, group_type, stats_json) "
                        "VALUES (?, ?, ?, ?, ?, ?) "
                        "ON CONFLICT (game_pk, player_id, group_type) DO UPDATE SET "
                        "stats_json = EXCLUDED.stats_json, ingested_at = now()",
                        [
                            game_pk,
                            pid,
                            team_id,
                            game_date,
                            GROUP,
                            json.dumps({**info, "opp_starter_id": opp_starter}),
                        ],
                    )
                rows += len(lineup)
        settle(run, rows, [f"game {pk}" for pk in missed])
    logger.info("lineups: season=%d rows=%d missed=%s", season, rows, missed)
    return rows, missed
