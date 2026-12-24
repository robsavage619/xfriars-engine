from __future__ import annotations

from dataclasses import replace
from datetime import date
from pathlib import Path

import duckdb
import httpx
import pytest

from padres_analytics.ingest import savant_daily as sd
from padres_analytics.storage.schemas import initialize

D1, D2, D3 = date(2026, 6, 1), date(2026, 6, 2), date(2026, 6, 3)
ANY_COUNT = replace(sd.STANCE, min_per_game=1)
HEAD = "\ufeff" + ",".join(["id", "name", "bat_side", "side", *sd.STANCE.columns])


def reply(*rows: str) -> str:
    return "\n".join([HEAD, *rows])


def hitter(pid: int, foot: str = "24.5", side: str = "L") -> str:
    return f'{pid},"Fake, Bat",{side},{side},30,25,{foot},-12.5,31,2'


@pytest.fixture
def db(tmp_path: Path) -> duckdb.DuckDBPyConnection:
    conn = duckdb.connect(str(tmp_path / "p.db"))
    initialize(conn)
    return conn


def load(
    conn: duckdb.DuckDBPyConnection,
    start: date | None,
    end: date,
    days: dict[date, str],
    feed: sd.Feed = ANY_COUNT,
):
    return sd.ingest_days(conn, feed, start, end, fetch=lambda _, day: days[day], delay_seconds=0)


def game(conn: duckdb.DuckDBPyConnection, day: date, score: int | None = 3) -> None:
    conn.execute(
        "INSERT INTO game_schedule (game_pk, game_date, season, game_type, home_score) "
        "VALUES (?, ?, 2026, 'R', ?)",
        [day.toordinal(), day, score],
    )


def test_loads_days_keeps_the_sign_and_never_replaces_one(db):
    game(db, D1)
    game(db, D2)
    out = load(db, D1, D2, {D1: reply(hitter(1), hitter(1, side="R")), D2: reply(hitter(1, ""))})
    assert out == {"rows": 3, "days": 2, "empty": 0}
    row = db.execute(
        "SELECT season, foot_sep, stance_angle FROM batting_stance_daily "
        "WHERE game_date = ? AND bat_side = 'L'",
        [D1],
    ).fetchone()
    assert row == (2026, 24.5, -12.5)
    assert load(db, None, D2, {}) == {"rows": 0, "days": 0, "empty": 0}
    assert load(db, D1, D2, {})["days"] == 0
    assert db.execute(
        "SELECT game_date, foot_sep FROM batting_stance_daily WHERE bat_side = 'L' ORDER BY 1"
    ).fetchall() == [(D1, 24.5), (D2, None)]


def test_an_empty_day_waits_until_the_schedule_passes_it(db):
    game(db, D1)
    days = {D1: reply(hitter(1)), D2: reply(), D3: reply(hitter(2))}
    assert load(db, D1, D2, days)["empty"] == 0
    through = "SELECT coverage_through, complete FROM ingest_runs ORDER BY started_at DESC LIMIT 1"
    assert db.execute(through).fetchone() == (D1, True)
    assert load(db, None, D3, days)["days"] == 1
    assert db.execute(through).fetchone() == (None, True)
    game(db, D2, None)  # postponed
    game(db, D3)
    assert load(db, None, D3, days) == {"rows": 1, "days": 2, "empty": 1}


def test_players_need_a_finished_game_and_a_full_slate(db):
    full = [hitter(n) for n in range(sd.STANCE.min_per_game)]
    with pytest.raises(RuntimeError, match="load the schedule first"):
        load(db, D1, D1, {D1: reply(*full)}, sd.STANCE)
    game(db, D1)
    for thin in (reply(), reply(*full[1:])):
        with pytest.raises(RuntimeError, match="players for 1 finished"):
            load(db, D1, D1, {D1: thin}, sd.STANCE)
    assert load(db, D1, D1, {D1: reply(*full)}, sd.STANCE)["rows"] == len(full)


def test_a_bad_reply_stops_the_run_and_the_next_one_starts_there(db):
    for day in (D1, D2, D3):
        game(db, day)
    season_list = reply(*(hitter(n) for n in range(sd.STANCE.max_rows + 1)))
    good = {D1: reply(hitter(1)), D2: reply(hitter(2)), D3: reply(hitter(3))}
    load(db, D1, D1, good)
    cut = reply(hitter(1), '2,"Fake, Bat",L,L,30')
    for bad in ("<html>busy</html>", reply(hitter(1), hitter(1)), season_list, cut):
        with pytest.raises(RuntimeError, match="stopped at 2026-06-02"):
            load(db, None, D3, good | {D2: bad})
    last = "SELECT complete FROM ingest_runs ORDER BY started_at DESC LIMIT 1"
    assert db.execute(last).fetchone() == (False,)
    assert load(db, None, D3, good)["days"] == 2
    assert db.execute("SELECT count(DISTINCT game_date) FROM batting_stance_daily").fetchone() == (
        3,
    )


def test_winter_days_are_not_asked_for(db):
    assert load(db, date(2026, 11, 1), date(2026, 12, 23), {})["days"] == 0


def test_a_server_error_fails_the_run(db):
    def down(feed: sd.Feed, day: date) -> str:
        raise httpx.ConnectError("down")

    with pytest.raises(RuntimeError, match="down"):
        sd.ingest_days(db, sd.STANCE, D1, D1, fetch=down, delay_seconds=0)


def test_refuses_a_bad_range(db):
    for start, end in ((None, D1), (D2, D1), (date(2022, 6, 1), D1)):
        with pytest.raises(ValueError):
            load(db, start, end, {})


def test_pitcher_body_lands_in_its_own_table(db):
    head = "\ufeff" + ",".join([*sd.PITCHER_BODY.keys, "team_id", *sd.PITCHER_BODY.columns])
    text = head + '\n7,R,"Fake, Arm",135,80,41.5,-1.9,5.9,-0.2,4.4'
    game(db, D1)
    out = load(db, D1, D1, {D1: text}, replace(sd.PITCHER_BODY, min_per_game=1))
    assert out["rows"] == 1
    assert db.execute(
        "SELECT player_id, pitch_hand, pitches, release_ball_x_rel, shoulder_x_rel "
        "FROM pitcher_body_daily"
    ).fetchone() == (7, "R", 80, -1.9, -0.2)
