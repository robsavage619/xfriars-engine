from __future__ import annotations

from datetime import date
from pathlib import Path

import duckdb
import httpx
import pytest

from padres_analytics.ingest import savant_daily as sd
from padres_analytics.storage.schemas import initialize

D1, D2 = date(2026, 6, 1), date(2026, 6, 2)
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


def load(conn: duckdb.DuckDBPyConnection, start: date | None, end: date, days: dict[date, str]):
    return sd.ingest_days(
        conn, sd.STANCE, start, end, fetch=lambda _, day: days[day], delay_seconds=0
    )


def test_loads_days_keeps_the_sign_and_reloads_without_duplicates(db):
    out = load(db, D1, D2, {D1: reply(hitter(1), hitter(1, side="R")), D2: reply(hitter(1, ""))})
    assert out == {"rows": 3, "days": 2, "empty": 0}
    row = db.execute(
        "SELECT season, foot_sep, stance_angle FROM batting_stance_daily "
        "WHERE game_date = ? AND bat_side = 'L'",
        [D1],
    ).fetchone()
    assert row == (2026, 24.5, -12.5)
    load(db, None, D2, {D2: reply(hitter(1, "26"))})
    assert db.execute(
        "SELECT game_date, foot_sep FROM batting_stance_daily WHERE bat_side = 'L' ORDER BY 1"
    ).fetchall() == [(D1, 24.5), (D2, 26.0)]


def test_empty_day_passes_only_without_finished_games(db):
    assert load(db, D1, D1, {D1: reply()})["empty"] == 1
    db.execute(
        "INSERT INTO game_schedule (game_pk, game_date, season, game_type, home_score) "
        "VALUES (1, ?, 2026, 'R', 3)",
        [D1],
    )
    with pytest.raises(RuntimeError, match="empty on a game day: \\['2026-06-01'\\]"):
        load(db, D1, D1, {D1: reply()})


def test_bad_replies_fail_the_run_and_keep_stored_rows(db):
    load(db, D1, D1, {D1: reply(hitter(1), hitter(2))})
    season_list = reply(*(hitter(n) for n in range(sd.STANCE.max_rows + 1)))
    for bad in ("<html>busy</html>", reply(hitter(1)), reply(hitter(1), hitter(1)), season_list):
        with pytest.raises(RuntimeError, match="failed: \\['2026-06-01'\\]"):
            load(db, D1, D2, {D1: bad, D2: reply(hitter(3))})
        assert db.execute(
            "SELECT player_id FROM batting_stance_daily WHERE game_date = ? ORDER BY 1", [D1]
        ).fetchall() == [(1,), (2,)]
    assert db.execute(
        "SELECT count(*) FROM batting_stance_daily WHERE game_date = ?", [D2]
    ).fetchone() == (1,)
    last = "SELECT complete FROM ingest_runs ORDER BY started_at DESC LIMIT 1"
    assert db.execute(last).fetchone() == (False,)


def test_a_server_error_fails_the_run(db):
    def down(feed: sd.Feed, day: date) -> str:
        raise httpx.ConnectError("down")

    with pytest.raises(RuntimeError, match="failed"):
        sd.ingest_days(db, sd.STANCE, D1, D1, fetch=down, delay_seconds=0)


def test_refuses_a_bad_range(db):
    for start, end in ((None, D1), (D2, D1), (date(2022, 6, 1), D1)):
        with pytest.raises(ValueError):
            load(db, start, end, {})


def test_pitcher_body_lands_in_its_own_table(db):
    head = "\ufeff" + ",".join([*sd.PITCHER_BODY.keys, "team_id", *sd.PITCHER_BODY.columns])
    text = head + '\n7,R,"Fake, Arm",135,80,41.5,-1.9,5.9,-0.2,4.4'
    out = sd.ingest_days(db, sd.PITCHER_BODY, D1, D1, fetch=lambda _, day: text, delay_seconds=0)
    assert out["rows"] == 1
    assert db.execute(
        "SELECT player_id, pitch_hand, pitches, release_ball_x_rel, shoulder_x_rel "
        "FROM pitcher_body_daily"
    ).fetchone() == (7, "R", 80, -1.9, -0.2)
