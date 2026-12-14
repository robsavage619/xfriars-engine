from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import duckdb
import pytest

from padres_analytics.storage.schemas import initialize
from padres_analytics.study import availability as av

DAY = date(2027, 6, 10)
CUT = datetime(2027, 6, 10, 11, 0)


@pytest.fixture
def db(tmp_path: Path) -> duckdb.DuckDBPyConnection:
    conn = duckdb.connect(str(tmp_path / "p.db"))
    initialize(conn)
    conn.execute(
        "INSERT INTO game_schedule (game_pk, season, game_date, game_type, status, "
        "home_team_id, away_team_id) VALUES (1, 2027, ?, 'R', 'S', 135, 119)",
        [DAY],
    )
    return conn


def snap(db, club, kind, players, hours_before=1.0):
    sid = f"{club}-{kind}-{hours_before}"
    at = datetime(2027, 6, 10, 10, 0) if hours_before == 1.0 else datetime(2027, 6, 8, 10, 0)
    db.execute(
        "INSERT INTO roster_snapshots VALUES (?, ?, 2027, ?, ?, 'x', ?, 'h')",
        [sid, club, kind, at, len(players)],
    )
    for pid, pos in players:
        db.execute(
            "INSERT INTO roster_snapshot_players (snapshot_id, player_id, position_code) "
            "VALUES (?, ?, ?)",
            [sid, pid, pos],
        )


def throw(db, pitcher, day, n, game, ab=1, half="Top"):
    for i in range(n):
        db.execute(
            "INSERT INTO statcast_all_pitches (game_pk, at_bat_number, pitch_number, pitcher, "
            "batter, game_date, season, game_type, inning_topbot) VALUES (?, ?, ?, ?, 7, ?, "
            "2027, 'R', ?)",
            [game, ab, i + 1, pitcher, day.isoformat(), half],
        )


def placed(db, pid, club=135, observed=datetime(2027, 6, 9, 9, 0)):
    db.execute(
        "INSERT INTO transaction_legs (transaction_id, leg_index, payload_sha256, type_code, "
        "description, player_id, to_team_id, effective_date, txn_date, first_observed_at, "
        "observed_via) VALUES (?, 0, 'h', 'SC', 'San Diego Padres placed RHP X on the 15-day "
        "injured list.', ?, ?, '2027-06-09', '2027-06-09', ?, 'live')",
        [pid * 10, pid, club, observed],
    )


def states(db):
    return dict(db.execute("SELECT player_id, state FROM availability_freezes").fetchall())


def test_states_and_sources(db):
    snap(db, 135, "40Man", [(1, "P"), (2, "P"), (3, "P"), (4, "C")])
    snap(db, 135, "active", [(1, "P"), (3, "P"), (4, "C")])
    snap(db, 119, "40Man", [(9, "P")])
    snap(db, 119, "active", [(9, "P")])
    placed(db, 3)
    out = av.freeze(db, DAY, CUT, available_reports={9: ("club notes", datetime(2027, 6, 10, 9))})
    assert out["rows"] == 4 and out["unverified"] == []
    assert states(db) == {
        1: "unknown", 2: "confirmed_unavailable", 3: "confirmed_unavailable",
        9: "confirmed_available",
    }  # fmt: skip
    reasons = dict(db.execute("SELECT player_id, reason FROM availability_freezes").fetchall())
    assert reasons[2] == "not_on_active_roster" and reasons[3] == "injured_list"


def test_late_information_and_stale_snapshot(db):
    snap(db, 135, "40Man", [(1, "P")])
    snap(db, 135, "active", [(1, "P")])
    snap(db, 119, "40Man", [(9, "P")], hours_before=60)
    snap(db, 119, "active", [(9, "P")], hours_before=60)
    placed(db, 1, observed=datetime(2027, 6, 10, 11, 30))
    out = av.freeze(db, DAY, CUT)
    assert out["unverified"] == [119] and out["rows"] == 1
    assert states(db) == {1: "unknown"}


def test_hindsight_is_refused(db):
    with pytest.raises(av.HindsightError):
        av.freeze(db, DAY, datetime(2027, 6, 11, 1, 0))
    db.execute("UPDATE game_schedule SET status = 'F'")
    with pytest.raises(av.HindsightError):
        av.freeze(db, DAY, CUT)
    assert db.execute("SELECT count(*) FROM availability_freezes").fetchone() == (0,)


def test_workload_window_and_role(db):
    snap(db, 135, "40Man", [(1, "P"), (2, "P"), (3, "P")])
    snap(db, 135, "active", [(1, "P"), (2, "P"), (3, "P")])
    throw(db, 3, date(2027, 6, 7), 5, game=12, ab=9)
    throw(db, 1, date(2027, 6, 9), 20, game=10, ab=5)
    throw(db, 1, DAY, 30, game=11, ab=5)
    throw(db, 2, date(2027, 6, 7), 80, game=12, ab=1)
    av.freeze(db, DAY, CUT)
    rows = {
        r[0]: r[1:]
        for r in db.execute(
            "SELECT player_id, role, pitches_d1, pitches_d3, appearances_7d, pitches_7d, "
            "days_rest FROM availability_freezes"
        ).fetchall()
    }
    assert rows[1] == ("starter", 20, 0, 1, 20, 1)
    assert rows[2] == ("starter", 0, 80, 1, 80, 3)
    assert rows[3] == ("reliever", 0, 5, 1, 5, 3)


def test_report_verified_fraction(db):
    snap(db, 135, "40Man", [(i, "P") for i in range(1, 14)])
    snap(db, 135, "active", [(i, "P") for i in range(3, 14)])
    snap(db, 119, "40Man", [])
    snap(db, 119, "active", [])
    for i in range(1, 14):
        throw(db, i, date(2027, 6, 8), 1, game=20 + i, ab=3)
    av.freeze(db, DAY, CUT)
    cell = av.report(db, DAY)["cells"][0]
    assert cell["pitchers"] == 13 and cell["confirmed_unavailable"] == 2
    assert cell["unknown"] == 11 and cell["verified_fraction"] == round(2 / 13, 4)
