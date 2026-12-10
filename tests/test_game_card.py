from __future__ import annotations

import json

import duckdb
import pytest

from padres_analytics.detect.game_card import build_game_facts, first_last


def _conn() -> duckdb.DuckDBPyConnection:
    c = duckdb.connect(":memory:")
    c.execute(
        "CREATE TABLE game_box (game_pk INT, game_date DATE, home_team_id INT, away_team_id INT,"
        " home_score INT, away_score INT, innings INT, winning_pitcher_id INT,"
        " losing_pitcher_id INT, save_pitcher_id INT)"
    )
    c.execute(
        "CREATE TABLE game_schedule (game_pk INT, home_team_abbr VARCHAR, away_team_abbr VARCHAR,"
        " venue_name VARCHAR)"
    )
    c.execute("CREATE TABLE standings (team_id INT, team_name VARCHAR, season INT)")
    c.execute("INSERT INTO standings VALUES (119, 'Dodgers', 2026)")
    c.execute(
        "CREATE TABLE player_game_logs (game_pk INT, player_id INT, team_id INT, game_date DATE,"
        " group_type VARCHAR, stats_json JSON, ingested_at TIMESTAMP DEFAULT current_timestamp)"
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
        "INSERT INTO player_game_logs (game_pk, player_id, team_id, game_date, group_type,"
        " stats_json) VALUES (?, ?, 135, '2026-04-01', 'pitching', ?)",
        [pk, pid, json.dumps(line)],
    )


def _name(c, pk: int, pid: int, name: str, order: int | None = None, started: bool = False) -> None:
    info: dict = {"name": name}
    if order is not None:
        info |= {"order": order, "started": started}
    c.execute(
        "INSERT INTO player_game_logs (game_pk, player_id, team_id, game_date, group_type,"
        " stats_json) VALUES (?, ?, 119, '2026-04-01', 'pitcher_name', ?)",
        [pk, pid, json.dumps(info)],
    )


def _box(c, pk: int, date: str, pad: int, opp: int, home: bool = True) -> None:
    h, a = (pad, opp) if home else (opp, pad)
    hid, aid = (135, 119) if home else (119, 135)
    c.execute(f"INSERT INTO game_box VALUES ({pk},'{date}',{hid},{aid},{h},{a},9,NULL,NULL,NULL)")


def test_padres_win_opponent_starter_takes_loss() -> None:
    c = _conn()
    c.execute("INSERT INTO game_box VALUES (1,'2026-04-01',135,119,5,3,9,10,50,11)")
    c.execute("INSERT INTO game_schedule VALUES (1,'SD','LAD','Petco Park')")
    _log(c, 1, 10, 1)
    _log(c, 1, 11, 0, "1.0")
    c.execute("INSERT INTO statcast_pitches VALUES (10,'Padre, A',1,2,1)")
    c.execute("INSERT INTO statcast_pitches VALUES (50,'Dodger, B',1,1,1)")
    c.execute("INSERT INTO statcast_pitches VALUES (51,'Dodger, C',1,9,1)")
    _name(c, 1, 51, "Cal Dodger", 1)
    _name(c, 1, 50, "Bob Dodger", 0, True)
    _name(c, 1, 52, "Dan Dodger", 2)
    f = build_game_facts(c, 1)
    assert (f["padres_runs"], f["opponent_runs"], f["result"]) == (5, 3, "W")
    assert f["opponent"] == {"id": 119, "abbrev": "LAD", "name": "Dodgers"}
    assert (f["venue"], f["home_away"], f["extra_innings"]) == ("Petco Park", "home", None)
    assert f["record_after"] == {"w": 1, "l": 0, "game_number": 1}
    assert f["streak_after"] == {"type": "W", "length": 1}
    assert (f["margin"], f["margin_class"], f["max_runs_2026_scored"]) == (2, "other", 5)
    assert f["starter"]["decision"] == "W"
    assert f["opposing_starter"] == {"id": 50, "name": "Bob Dodger"}
    assert f["opposing_starter_unknown_reason"] is None
    assert f["decisions"]["L"]["name"] == "Bob Dodger"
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
    c.execute("INSERT INTO game_schedule VALUES (2,'LAD','SD','Dodger Stadium')")
    _log(c, 2, 10, 1)
    _log(c, 2, 12, 0, "0.1")
    f = build_game_facts(c, 2)
    assert not f["is_home"] and f["result"] == "L" and f["innings"] == 10
    assert (f["home_away"], f["extra_innings"], f["venue"]) == ("away", 10, "Dodger Stadium")
    assert f["opponent"]["abbrev"] == "LAD" and f["margin_class"] == "one_run"
    assert f["starter"]["decision"] == "ND"
    assert f["opposing_starter"] == {"id": None, "name": None}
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


def test_starter_decision_and_record_streak_over_season() -> None:
    c = _conn()
    _box(c, 10, "2026-04-01", 3, 1)
    _box(c, 11, "2026-04-02", 0, 2)
    _box(c, 12, "2026-04-03", 1, 4, home=False)
    _box(c, 13, "2026-04-04", 9, 2, home=False)
    _box(c, 14, "2026-04-05", 8, 1)
    c.execute("UPDATE game_box SET losing_pitcher_id = 10 WHERE game_pk = 12")
    _log(c, 12, 10, 1)
    f = build_game_facts(c, 12)
    assert f["starter"]["decision"] == "L"
    assert f["record_after"] == {"w": 1, "l": 2, "game_number": 3}
    assert f["streak_after"] == {"type": "L", "length": 2}
    assert f["max_runs_2026_scored"] == 3
    g = build_game_facts(c, 14)
    assert g["max_runs_2026_scored"] == 9
    assert g["record_after"] == {"w": 3, "l": 2, "game_number": 5}
    assert g["streak_after"] == {"type": "W", "length": 2}
    c.execute("UPDATE game_box SET winning_pitcher_id = 10 WHERE game_pk = 13")
    _log(c, 13, 10, 1)
    assert build_game_facts(c, 13)["starter"]["decision"] == "W"


@pytest.mark.parametrize(
    ("pad", "opp", "cls"),
    [(0, 3, "shutout"), (4, 0, "shutout"), (3, 2, "one_run"), (9, 3, "blowout"), (7, 3, "other")],
)
def test_margin_class(pad: int, opp: int, cls: str) -> None:
    c = _conn()
    _box(c, 20, "2026-05-01", pad, opp)
    assert build_game_facts(c, 20)["margin_class"] == cls


def test_old_format_name_rows_give_no_starter_with_reason() -> None:
    c = _conn()
    c.execute("INSERT INTO game_box VALUES (1,'2026-04-01',135,119,5,3,9,10,50,11)")
    c.execute("INSERT INTO game_schedule VALUES (1,'SD','LAD','Petco Park')")
    _log(c, 1, 10, 1)
    _name(c, 1, 50, "Bob Dodger")
    f = build_game_facts(c, 1)
    assert f["opposing_starter"] == {"id": None, "name": None}
    assert "predate" in f["opposing_starter_unknown_reason"]
    assert f["turning_point"]["role"] is None


def test_earlier_game_facts_do_not_change_when_later_games_arrive() -> None:
    c = _conn()
    _box(c, 10, "2026-04-01", 3, 1)
    _box(c, 11, "2026-04-02", 2, 5)
    c.execute("INSERT INTO statcast_pitches VALUES (77,'Early, Name',11,1,1)")
    c.execute("UPDATE game_box SET losing_pitcher_id = 77 WHERE game_pk = 11")
    before = json.dumps(build_game_facts(c, 11), sort_keys=True, default=str)
    assert build_game_facts(c, 11)["max_runs_2026_scored"] == 3
    _box(c, 99, "2026-09-01", 12, 1)
    c.execute("INSERT INTO statcast_pitches VALUES (77,'Late, Other',99,1,1)")
    c.execute("INSERT INTO standings VALUES (119, 'Los Angeles Dodgers', 2027)")
    after = json.dumps(build_game_facts(c, 11), sort_keys=True, default=str)
    assert before == after
    assert build_game_facts(c, 99)["max_runs_2026_scored"] == 12


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        ("Vásquez, Randy", "Randy Vásquez"),
        ("King, Michael", "Michael King"),
        ("Betances, Dellin Jr.", "Dellin Betances Jr."),
        ("Guerrero Jr., Vladimir", "Vladimir Guerrero Jr."),
        ("Randy Vásquez", "Randy Vásquez"),
        ("Cease, Dylan, Jr.", "Dylan Cease Jr."),
        (None, None),
    ],
)
def test_first_last_normaliser(raw: str | None, want: str | None) -> None:
    assert first_last(raw) == want


def test_statcast_style_names_enter_facts_as_first_last() -> None:
    c = _conn()
    c.execute("INSERT INTO game_box VALUES (1,'2026-04-01',135,119,5,3,9,10,50,11)")
    c.execute("INSERT INTO game_schedule VALUES (1,'SD','LAD','Petco Park')")
    c.execute("INSERT INTO statcast_pitches VALUES (50,'Betances, Dellin Jr.',1,1,1)")
    f = build_game_facts(c, 1)
    assert f["decisions"]["L"]["name"] == "Dellin Betances Jr."
    assert f["turning_point"]["name"] == "Dellin Betances Jr."
