"""Immutable facts for a Padres per-game card.

Every number is read from SQL. The turning point is a stand-in for win
probability; see openspec/changes/p6-pitching-and-game-cards/turning-point.md.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from padres_analytics.config import PADRES_TEAM_ID

if TYPE_CHECKING:
    import duckdb

_LINE_KEYS = ("inningsPitched", "hits", "runs", "earnedRuns", "baseOnBalls", "strikeOuts")


def _pitcher(
    conn: duckdb.DuckDBPyConnection, game_pk: int, pid: int | None
) -> dict[str, Any] | None:
    if pid is None:
        return None
    row = conn.execute(
        "SELECT stats_json FROM player_game_logs "
        "WHERE game_pk = ? AND player_id = ? AND group_type = 'pitching'",
        [game_pk, pid],
    ).fetchone()
    name = conn.execute(
        "SELECT any_value(pitcher_name) FROM statcast_pitches WHERE pitcher_id = ?", [pid]
    ).fetchone()
    out: dict[str, Any] = {
        "pitcher_id": pid,
        "name": name[0] if name else None,
        "is_padre": row is not None,
        "line": None,
    }
    if row is not None:
        raw = json.loads(row[0]) if isinstance(row[0], str) else row[0]
        out["line"] = {k: raw.get(k) for k in _LINE_KEYS} | {
            "pitches": raw.get("numberOfPitches"),
            "started": int(raw.get("gamesStarted") or 0) == 1,
        }
    return out


def _opposing_starter_id(conn: duckdb.DuckDBPyConnection, game_pk: int) -> int | None:
    row = conn.execute(
        "SELECT pitcher_id FROM statcast_pitches WHERE game_pk = ? AND pitcher_id NOT IN "
        "(SELECT player_id FROM player_game_logs WHERE game_pk = ? AND group_type = 'pitching') "
        "ORDER BY at_bat_number, pitch_number LIMIT 1",
        [game_pk, game_pk],
    ).fetchone()
    return row[0] if row else None


def build_game_facts(conn: duckdb.DuckDBPyConnection, game_pk: int) -> dict[str, Any]:
    """Build the facts dict for one Padres game.

    Args:
        conn: padres.db connection (read-only is fine).
        game_pk: MLB game id.

    Returns:
        Score, decisions, Padres starter line and ``turning_point``. The
        turning point is None when the box has no losing pitcher; the reason
        is in ``turning_point_none_reason``.

    Raises:
        ValueError: If the game is missing from game_box or the Padres are not in it.
    """
    row = conn.execute(
        "SELECT game_date, home_team_id, away_team_id, home_score, away_score, innings, "
        "winning_pitcher_id, losing_pitcher_id, save_pitcher_id FROM game_box WHERE game_pk = ?",
        [game_pk],
    ).fetchone()
    if row is None:
        raise ValueError(f"game {game_pk} not in game_box")
    date, home_id, away_id, hs, as_, innings, w_id, l_id, s_id = row
    if PADRES_TEAM_ID not in (home_id, away_id):
        raise ValueError(f"game {game_pk} does not involve the Padres")
    is_home = home_id == PADRES_TEAM_ID
    abbr = conn.execute(
        "SELECT home_team_abbr, away_team_abbr FROM game_schedule WHERE game_pk = ?", [game_pk]
    ).fetchone()
    pad_runs, opp_runs = (hs, as_) if is_home else (as_, hs)
    opp_abbr = (abbr[1] if is_home else abbr[0]) if abbr else None

    starter = None
    sid = conn.execute(
        "SELECT player_id FROM player_game_logs WHERE game_pk = ? AND team_id = ? "
        "AND group_type = 'pitching' "
        "AND CAST(json_extract(stats_json, '$.gamesStarted') AS INTEGER) = 1 LIMIT 1",
        [game_pk, PADRES_TEAM_ID],
    ).fetchone()
    if sid:
        starter = _pitcher(conn, game_pk, sid[0])

    decisions = {
        "W": _pitcher(conn, game_pk, w_id),
        "L": _pitcher(conn, game_pk, l_id),
        "S": _pitcher(conn, game_pk, s_id),
    }

    turning_point = None
    none_reason = None
    if l_id is None:
        none_reason = "no losing pitcher in game_box"
    elif pad_runs == opp_runs or pad_runs is None or opp_runs is None:
        none_reason = "no decisive margin in game_box"
    else:
        lp = decisions["L"]
        assert lp is not None
        if lp["is_padre"]:
            role = "starter" if lp["line"]["started"] else "reliever"
        else:
            role = (
                "starter"
                if l_id == _opposing_starter_id(conn, game_pk)
                else "reliever"
                if _opposing_starter_id(conn, game_pk)
                else None
            )
        turning_point = {
            "rule": "losing_pitcher_of_record",
            "pitcher_id": l_id,
            "name": lp["name"],
            "side": "padres" if lp["is_padre"] else "opponent",
            "role": role,
            "margin": abs(pad_runs - opp_runs),
            "line": lp["line"],
        }

    return {
        "game_pk": game_pk,
        "game_date": str(date),
        "is_home": is_home,
        "opponent": opp_abbr,
        "innings": innings,
        "padres_runs": pad_runs,
        "opponent_runs": opp_runs,
        "result": None
        if pad_runs is None or opp_runs is None
        else "W"
        if pad_runs > opp_runs
        else "L",
        "decisions": decisions,
        "starter": starter,
        "turning_point": turning_point,
        "turning_point_none_reason": none_reason,
    }
