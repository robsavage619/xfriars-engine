from __future__ import annotations

import json

import duckdb
import pytest

from padres_analytics.detect.game_card import build_game_facts


def _conn() -> duckdb.DuckDBPyConnection:
    c = duckdb.connect(":memory:")
    c.execute(
        "CREATE TABLE game_box (game_pk INT, game_date DATE, home_team_id INT, away_team_id INT,"
        " home_score INT, away_score INT, innings INT, winning_pitcher_id INT,"
        " losing_pitcher_id INT, save_pitcher_id INT)"
    )
    c.execute(
        "CREATE TABLE game_schedule (game_pk INT, home_team_abbr VARCHAR, away_team_abbr VARCHAR)"
    )
    c.execute(
        "CREATE TABLE player_game_logs (game_pk INT, player_id INT, team_id INT, game_date DATE,"
        " group_type VARCHAR, stats_json JSON)"
    )
    c.execute(
        "CREATE TABLE statcast_pitches (pitcher_id INT, pitcher_name VARCHAR, game_pk INT,"
        " at_bat_number INT, pitch_number INT)"
    )
    return c


def _log(c, pk: int, pid: int, started: int, ip: str = "5.0") -> None:
    line = {"inningsPitched": ip, "hits": 4, "runs": 2, "earnedRuns": 2, "baseOnBalls": 1,
            "strikeOuts": 6, "numberOfPitches": 80, "gamesStarted": started}  # fmt: skip
    c.execute(
        "INSERT INTO player_game_logs VALUES (?, ?, 135, '2026-04-01', 'pitching', ?)",
        [pk, pid, json.dumps(line)],
    )


def test_padres_win_opponent_starter_takes_loss() -> None:
    c = _conn()
    c.execute("INSERT INTO game_box VALUES (1,'2026-04-01',135,119,5,3,9,10,50,11)")
    c.execute("INSERT INTO game_schedule VALUES (1,'SD','LAD')")
    _log(c, 1, 10, 1)
    _log(c, 1, 11, 0, "1.0")
    c.execute("INSERT INTO statcast_pitches VALUES (10,'Padre, A',1,2,1)")
    c.execute("INSERT INTO statcast_pitches VALUES (50,'Dodger, B',1,1,1)")
    c.execute("INSERT INTO statcast_pitches VALUES (51,'Dodger, C',1,9,1)")
    f = build_game_facts(c, 1)
    assert (f["padres_runs"], f["opponent_runs"], f["result"], f["opponent"]) == (5, 3, "W", "LAD")
    assert f["starter"]["pitcher_id"] == 10 and f["starter"]["line"]["pitches"] == 80
    assert f["decisions"]["S"]["pitcher_id"] == 11
    tp = f["turning_point"]
    assert (tp["pitcher_id"], tp["side"], tp["role"], tp["margin"]) == (
        50,
        "opponent",
        "starter",
        2,
    )
    assert tp["line"] is None


def test_padres_loss_reliever_takes_loss_with_line() -> None:
    c = _conn()
    c.execute("INSERT INTO game_box VALUES (2,'2026-04-02',119,135,4,3,10,60,12,NULL)")
    c.execute("INSERT INTO game_schedule VALUES (2,'LAD','SD')")
    _log(c, 2, 10, 1)
    _log(c, 2, 12, 0, "0.1")
    f = build_game_facts(c, 2)
    assert not f["is_home"] and f["result"] == "L" and f["innings"] == 10
    tp = f["turning_point"]
    assert (tp["side"], tp["role"], tp["margin"]) == ("padres", "reliever", 1)
    assert tp["line"]["inningsPitched"] == "0.1"
    assert f["decisions"]["S"] is None


def test_no_losing_pitcher_returns_none_with_reason() -> None:
    c = _conn()
    c.execute("INSERT INTO game_box VALUES (3,'2026-04-03',135,119,2,1,9,10,NULL,NULL)")
    f = build_game_facts(c, 3)
    assert f["turning_point"] is None
    assert f["turning_point_none_reason"] == "no losing pitcher in game_box"


def test_missing_game_raises() -> None:
    with pytest.raises(ValueError):
        build_game_facts(_conn(), 99)
