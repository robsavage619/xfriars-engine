"""Per-game pitching lines for the team's pitchers, from the MLB boxscore.

One ``player_game_logs`` row per pitcher per game (``group_type='pitching'``),
holding an allow-listed set of boxscore fields. Games the boxscore could not be
read for are named in the log and in the return value, never skipped quietly.
Run with ``uv run pad ingest pitching-lines``.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any

from padres_analytics.config import PADRES_TEAM_ID
from padres_analytics.ingest.mlb_api import MlbApiError, MlbStatsClient
from padres_analytics.ingest.runs import record_run, settle

if TYPE_CHECKING:
    import duckdb

logger = logging.getLogger(__name__)

GROUP = "pitching"
NAME_GROUP = "pitcher_name"
FIELDS = (
    "inningsPitched",
    "outs",
    "hits",
    "runs",
    "earnedRuns",
    "baseOnBalls",
    "strikeOuts",
    "homeRuns",
    "numberOfPitches",
    "battersFaced",
    "gamesStarted",
    "wins",
    "losses",
    "saves",
    "holds",
)


def parse_pitching_lines(box: dict[str, Any], team_id: int) -> list[tuple[int, dict[str, Any]]]:
    """Return ``(pitcher_id, stats)`` for every pitcher the team used in a boxscore."""
    for side in ("home", "away"):
        team = box["teams"][side]
        if team["team"]["id"] != team_id:
            continue
        out: list[tuple[int, dict[str, Any]]] = []
        for pid in team["pitchers"]:
            st = team["players"][f"ID{pid}"]["stats"].get("pitching") or {}
            line = {k: st[k] for k in FIELDS if k in st}
            if note := st.get("note"):
                line["note"] = note
            out.append((int(pid), line))
        return out
    return []


def opposing_pitcher_names(box: dict[str, Any], team_id: int) -> dict[int, dict[str, Any]]:
    """Return ``{pitcher_id: {name, order, started}}`` for the pitchers the other team used.

    ``order`` is the 0-based index in the boxscore pitchers list; ``started`` is
    ``gamesStarted == 1``, falling back to ``order == 0`` when the field is absent.
    """
    for side in ("home", "away"):
        team = box["teams"][side]
        if team["team"]["id"] == team_id:
            continue
        out: dict[int, dict[str, Any]] = {}
        for order, pid in enumerate(team["pitchers"]):
            player = team["players"].get(f"ID{pid}", {})
            name = player.get("person", {}).get("fullName")
            if not name:
                continue
            gs = (player.get("stats", {}).get("pitching") or {}).get("gamesStarted")
            started = order == 0 if gs is None else int(gs) == 1
            out[int(pid)] = {"name": name, "order": order, "started": started}
        return out
    return {}


def ingest_pitching_lines(
    conn: duckdb.DuckDBPyConnection,
    season: int,
    team_id: int = PADRES_TEAM_ID,
) -> tuple[int, list[int]]:
    """Fetch and upsert pitching lines for the team's final games in ``game_box``.

    Args:
        conn: Write-mode padres.db connection (``game_box`` already ingested).
        season: Season year.
        team_id: MLB team id.

    Returns:
        ``(rows written, game_pks whose boxscore failed or had no team pitchers)``.
    """
    games = conn.execute(
        "SELECT game_pk, game_date FROM game_box "
        "WHERE EXTRACT(YEAR FROM game_date) = ? AND (home_team_id = ? OR away_team_id = ?) "
        "ORDER BY game_date",
        [season, team_id, team_id],
    ).fetchall()
    rows = 0
    missed: list[int] = []
    with record_run(conn, f"mlb-stats-api/pitching-lines/{team_id}/{season}") as run:
        with MlbStatsClient() as client:
            for game_pk, game_date in games:
                try:
                    box = client.boxscore(game_pk)
                    lines = parse_pitching_lines(box, team_id)
                    names = opposing_pitcher_names(box, team_id)
                except (MlbApiError, KeyError) as exc:
                    logger.error("pitching lines: game %s failed: %s", game_pk, exc)
                    missed.append(game_pk)
                    continue
                if not lines:
                    logger.error("pitching lines: game %s has no pitchers for team", game_pk)
                    missed.append(game_pk)
                    continue
                for pid, line in lines:
                    conn.execute(
                        "INSERT INTO player_game_logs "
                        "(game_pk, player_id, team_id, game_date, group_type, stats_json) "
                        "VALUES (?, ?, ?, ?, ?, ?) "
                        "ON CONFLICT (game_pk, player_id, group_type) DO UPDATE SET "
                        "stats_json = EXCLUDED.stats_json, ingested_at = now()",
                        [game_pk, pid, team_id, game_date, GROUP, json.dumps(line)],
                    )
                opp_id = next(
                    t["team"]["id"] for t in box["teams"].values() if t["team"]["id"] != team_id
                )
                for pid, info in names.items():
                    conn.execute(
                        "INSERT INTO player_game_logs "
                        "(game_pk, player_id, team_id, game_date, group_type, stats_json) "
                        "VALUES (?, ?, ?, ?, ?, ?) "
                        "ON CONFLICT (game_pk, player_id, group_type) DO UPDATE SET "
                        "stats_json = EXCLUDED.stats_json, ingested_at = now()",
                        [game_pk, pid, opp_id, game_date, NAME_GROUP, json.dumps(info)],
                    )
                rows += len(lines)
        settle(run, rows, [f"game {pk}" for pk in missed])
    logger.info("pitching lines: season=%d rows=%d missed=%s", season, rows, missed)
    return rows, missed
