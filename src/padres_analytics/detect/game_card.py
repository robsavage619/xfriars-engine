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

BLOWOUT_MARGIN = 6
_SUFFIXES = {"jr", "sr", "ii", "iii", "iv"}
_LINE_KEYS = ("inningsPitched", "hits", "runs", "earnedRuns", "baseOnBalls", "strikeOuts")


def first_last(name: str | None) -> str | None:
    """Normalise 'Last, First [Jr.]' to 'First Last [Jr.]'; other names pass through unchanged."""
    if name is None or "," not in name:
        return name.strip() if name else name
    parts = [p.strip() for p in name.split(",") if p.strip()]
    if len(parts) < 2:
        return parts[0] if parts else None
    last, first, tail = parts[0], parts[1].split(), parts[2:]
    suffix = list(tail)
    while len(first) > 1 and first[-1].strip(".").lower() in _SUFFIXES:
        suffix.insert(0, first.pop())
    return " ".join([*first, last, *suffix])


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
    name = _stored_name(conn, game_pk, pid) if row is None else None
    if name is None:
        when = conn.execute(
            "SELECT game_date FROM game_box WHERE game_pk = ?", [game_pk]
        ).fetchone()
        hit = conn.execute(
            "SELECT min(s.pitcher_name) FROM statcast_pitches s "
            "JOIN game_box b ON b.game_pk = s.game_pk "
            "WHERE s.pitcher_id = ? AND (b.game_date, b.game_pk) <= (?, ?)",
            [pid, when[0] if when else None, game_pk],
        ).fetchone()
        name = first_last(hit[0]) if hit else None
    out: dict[str, Any] = {
        "pitcher_id": pid,
        "name": name,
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


def _stored_name(conn: duckdb.DuckDBPyConnection, game_pk: int, pid: int) -> str | None:
    row = conn.execute(
        "SELECT json_extract_string(stats_json, '$.name') FROM player_game_logs "
        "WHERE game_pk = ? AND player_id = ? AND group_type = 'pitcher_name'",
        [game_pk, pid],
    ).fetchone()
    return first_last(row[0]) if row else None


def _opposing_starter(
    conn: duckdb.DuckDBPyConnection, game_pk: int
) -> tuple[int | None, str | None]:
    """Return ``(starter_id, unknown_reason)`` from the boxscore-ordered name rows."""
    rows = conn.execute(
        "SELECT player_id, json_extract_string(stats_json, '$.started'),"
        " json_extract_string(stats_json, '$.order') FROM player_game_logs "
        "WHERE game_pk = ? AND group_type = 'pitcher_name' ORDER BY player_id",
        [game_pk],
    ).fetchall()
    if rows:
        if any(r[1] is None for r in rows):
            return (
                None,
                "pitcher_name rows predate the started flag; re-run pad ingest pitching-lines",
            )
        flagged = sorted((int(r[2] or 0), r[0]) for r in rows if r[1] == "true")
        if flagged:
            return flagged[0][1], None
        return None, "no opposing pitcher flagged as starter in the boxscore"
    row = conn.execute(
        "SELECT pitcher_id FROM statcast_pitches WHERE game_pk = ? AND pitcher_id NOT IN "
        "(SELECT player_id FROM player_game_logs WHERE game_pk = ? AND group_type = 'pitching') "
        "ORDER BY at_bat_number, pitch_number LIMIT 1",
        [game_pk, game_pk],
    ).fetchone()
    return (row[0] if row else None), None


def _record_and_streak(
    conn: duckdb.DuckDBPyConnection, game_pk: int, date: Any
) -> tuple[dict[str, int], dict[str, Any]]:
    rows = conn.execute(
        "SELECT game_pk, home_team_id = ?, home_score, away_score FROM game_box "
        "WHERE (home_team_id = ? OR away_team_id = ?) AND EXTRACT(YEAR FROM game_date) = ? "
        "AND (game_date, game_pk) <= (?, ?) ORDER BY game_date, game_pk",
        [PADRES_TEAM_ID, PADRES_TEAM_ID, PADRES_TEAM_ID, date.year, date, game_pk],
    ).fetchall()
    results = ["W" if (h if home else a) > (a if home else h) else "L" for _, home, h, a in rows]
    streak = 0
    for r in reversed(results):
        if r != results[-1]:
            break
        streak += 1
    return (
        {"w": results.count("W"), "l": results.count("L"), "game_number": len(results)},
        {"type": results[-1], "length": streak},
    )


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
    opp_sid, opp_unknown_reason = _opposing_starter(conn, game_pk)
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
            role = "starter" if l_id == opp_sid else "reliever" if opp_sid else None
        turning_point = {
            "rule": "losing_pitcher_of_record",
            "pitcher_id": l_id,
            "name": lp["name"],
            "side": "padres" if lp["is_padre"] else "opponent",
            "role": role,
            "margin": abs(pad_runs - opp_runs),
            "line": lp["line"],
        }

    record_after, streak_after = _record_and_streak(conn, game_pk, date)
    opp_id = away_id if is_home else home_id
    opp_name = conn.execute(
        "SELECT team_name FROM standings WHERE team_id = ? AND season <= ? "
        "ORDER BY season DESC LIMIT 1",
        [opp_id, date.year],
    ).fetchone()
    venue = conn.execute(
        "SELECT venue_name FROM game_schedule WHERE game_pk = ?", [game_pk]
    ).fetchone()
    max_runs = conn.execute(
        "SELECT max(CASE WHEN home_team_id = ? THEN home_score ELSE away_score END) FROM game_box "
        "WHERE (home_team_id = ? OR away_team_id = ?) AND EXTRACT(YEAR FROM game_date) = ? "
        "AND (game_date, game_pk) <= (?, ?)",
        [PADRES_TEAM_ID, PADRES_TEAM_ID, PADRES_TEAM_ID, date.year, date, game_pk],
    ).fetchone()
    if pad_runs is None or opp_runs is None:
        raise ValueError(f"game {game_pk} has no final score")
    margin = abs(pad_runs - opp_runs)
    margin_class = (
        "shutout"
        if min(pad_runs, opp_runs) == 0
        else "one_run"
        if margin == 1
        else "blowout"
        if margin >= BLOWOUT_MARGIN
        else "other"
    )
    if starter is not None:
        starter["decision"] = (
            "W"
            if starter["pitcher_id"] == w_id
            else ("L" if starter["pitcher_id"] == l_id else "ND")
        )
    opp_starter_name = _stored_name(conn, game_pk, opp_sid) if opp_sid else None

    return {
        "game_pk": game_pk,
        "game_date": str(date),
        "is_home": is_home,
        "opponent": {
            "id": opp_id,
            "abbrev": opp_abbr,
            "name": opp_name[0] if opp_name else None,
        },
        "venue": venue[0] if venue else None,
        "home_away": "home" if is_home else "away",
        "extra_innings": innings if innings is not None and innings > 9 else None,
        "record_after": record_after,
        "streak_after": streak_after,
        "margin": margin,
        "margin_class": margin_class,
        "max_runs_2026_scored": max_runs[0] if max_runs else None,
        "opposing_starter": {"id": opp_sid, "name": opp_starter_name},
        "opposing_starter_unknown_reason": opp_unknown_reason,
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
