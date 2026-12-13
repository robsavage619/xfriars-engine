from __future__ import annotations

from datetime import timedelta

import duckdb
import pytest
from typer.testing import CliRunner

from padres_analytics.cli import app
from padres_analytics.ingest import roster_snapshots as rs
from padres_analytics.storage.schemas import initialize
from padres_analytics.study import bullpen

TEAM = 135
ROWS = [
    {
        "player_id": 11,
        "player_name": "A",
        "position_code": "P",
        "position_name": "Pitcher",
        "status": "Active",
        "jersey_number": "1",
    },
    {
        "player_id": 99,
        "player_name": "B",
        "position_code": "C",
        "position_name": "Catcher",
        "status": "Injured 15-Day",
        "jersey_number": "2",
    },
]


@pytest.fixture
def db(tmp_path):
    conn = duckdb.connect(str(tmp_path / "t.db"))
    initialize(conn)
    conn.execute(
        "CREATE TABLE mlb_transactions (transaction_id INTEGER, team_id INTEGER, "
        "transaction_date DATE, description VARCHAR, player_ids INTEGER[], "
        "ingested_at TIMESTAMP)"
    )
    yield conn
    conn.close()


def counts(conn):
    return conn.execute(
        "SELECT (SELECT count(*) FROM roster_snapshots), "
        "(SELECT count(*) FROM roster_snapshot_players)"
    ).fetchone()


def test_capture_stores_snapshot_and_leaves_team_rosters_alone(db):
    info = rs.capture(db, players=ROWS)
    assert info["player_count"] == 2 and counts(db) == (1, 2)
    assert db.execute(
        "SELECT count(*) FROM information_schema.tables WHERE table_name = 'team_rosters'"
    ).fetchone() == (0,)
    assert rs.listing(db)[0]["statuses"] == {"Active": 1, "Injured 15-Day": 1}


def test_refusals_store_nothing(db):
    with pytest.raises(rs.SnapshotError, match="EMPTY_ROSTER"):
        rs.capture(db, players=[])
    with pytest.raises(rs.SnapshotError, match="DUPLICATE_PLAYER"):
        rs.capture(db, players=[ROWS[0], ROWS[0]])
    assert counts(db) == (0, 0)


def test_failure_between_the_inserts_rolls_back(db):
    bad = [ROWS[0], {**ROWS[1], "jersey_number": object()}]
    with pytest.raises(duckdb.Error):
        rs.capture(db, players=bad)
    assert counts(db) == (0, 0)


def test_same_roster_twice_is_two_snapshots(db):
    a, b = rs.capture(db, players=ROWS), rs.capture(db, players=ROWS)
    assert a["sha256"] == b["sha256"] and a["snapshot_id"] != b["snapshot_id"]
    assert counts(db) == (2, 4)


def test_no_option_sets_the_time():
    from typer.main import get_command

    cmd = get_command(app).commands["roster"].commands["snapshot"]  # type: ignore[attr-defined]
    names = {o for p in cmd.params for o in p.opts}
    assert not names & {"--as-of", "--season", "--captured-at", "--date"}


def test_freshness_check(db, tmp_path, monkeypatch):
    assert rs.age_hours(db) is None
    rs.capture(db, players=ROWS)
    age = rs.age_hours(db)
    assert age is not None and age < 0.01
    db.execute("UPDATE roster_snapshots SET captured_at = captured_at - INTERVAL 40 HOUR")
    age = rs.age_hours(db)
    assert age is not None and age > 39
    path = db.execute("PRAGMA database_list").fetchall()[0][2]
    db.close()
    monkeypatch.setattr("padres_analytics.storage.db.DUCKDB_PATH", type(tmp_path)(path))
    run = CliRunner()
    stale = run.invoke(app, ["roster", "snapshots", "--check"])
    assert stale.exit_code == 1 and "STALE" in stale.output
    assert (
        run.invoke(app, ["roster", "snapshots", "--check", "--max-age-hours", "100"]).exit_code == 0
    )


AS_OF = "2026-06-10T16:00:00Z"


def seed(db, hours_before):
    at = bullpen._stamp(AS_OF) - timedelta(hours=hours_before)
    db.execute(
        "INSERT INTO roster_snapshots VALUES (?, ?, 2026, '40Man', ?, 't', 2, 'h')",
        [f"s{hours_before}", TEAM, at],
    )
    for r in ROWS:
        db.execute(
            "INSERT INTO roster_snapshot_players VALUES (?, ?, 'x', ?, NULL, 'Active', NULL)",
            [f"s{hours_before}", r["player_id"], r["position_code"]],
        )


def packet(db, vintage="live"):
    db.execute(
        "INSERT OR IGNORE INTO game_schedule (game_pk, season, game_date, game_type, status, "
        "home_team_id, away_team_id, venue_id, ingested_at) "
        "VALUES (900, 2026, '2026-06-10', 'R', 'Scheduled', ?, 200, 7, '2026-06-01 00:00:00')",
        [TEAM],
    )
    return bullpen.build(db, TEAM, AS_OF, [900], vintage, {})


def test_packet_uses_an_eligible_snapshot(db):
    seed(db, 5)
    p = packet(db)
    assert p["roster"] == "known" and p["pitchers"] == [11]
    assert p["sources"]["roster_snapshot_id"] == "s5"
    assert p["sources"]["roster_max_age_hours"] == 36


def test_packet_refuses_missing_stale_and_later_snapshots(db):
    assert packet(db)["missingness"]["excluded"]["roster_snapshots"] == {"reason": "no_snapshot"}
    seed(db, 40)
    why = packet(db)["missingness"]["excluded"]["roster_snapshots"]
    assert why["reason"] == "stale_snapshot" and why["age_hours"] == 40
    db.execute("DELETE FROM roster_snapshots")
    seed(db, -2)
    assert packet(db)["roster"] == "unknown"


def test_later_capture_does_not_change_an_old_packet(db):
    seed(db, 5)
    before = bullpen.canonical(packet(db))
    rs.capture(db, players=ROWS)
    seed(db, -1)
    assert bullpen.canonical(packet(db)) == before


def test_retrospective_ignores_snapshots(db):
    seed(db, 5)
    p = packet(db, "retrospective")
    assert p["roster"] == "unknown" and "roster_snapshot_id" not in p["sources"]
