from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pytest

from padres_analytics.storage.schemas import initialize
from padres_analytics.study import bullpen

AS_OF = "2026-06-10T16:00:00Z"
EARLY = "2026-06-09 23:30:00"
TEAM = 135


def snapshot(conn, at):
    snap = f"snap-{at}"
    conn.execute(
        "INSERT INTO roster_snapshots VALUES (?, ?, 2026, '40Man', ?, 'test', 4, 'h')",
        [snap, TEAM, at],
    )
    for pid, pos in [(11, "P"), (12, "P"), (13, "P"), (99, "C")]:
        conn.execute(
            "INSERT INTO roster_snapshot_players VALUES (?, ?, 'x', ?, NULL, 'Active', NULL)",
            [snap, pid, pos],
        )


@pytest.fixture
def db(tmp_path):
    conn = duckdb.connect(str(tmp_path / "t.db"))
    initialize(conn)
    conn.execute(
        "CREATE TABLE mlb_transactions (transaction_id INTEGER, team_id INTEGER, "
        "transaction_date DATE, description VARCHAR, player_ids INTEGER[], ingested_at TIMESTAMP)"
    )
    for pk, day, status in [
        (1, "2026-06-09", "Final"),
        (2, "2026-06-08", "Final"),
        (900, "2026-06-10", "Scheduled"),
    ]:
        conn.execute(
            "INSERT INTO game_schedule (game_pk, season, game_date, game_type, status, "
            "home_team_id, away_team_id, venue_id, ingested_at) "
            "VALUES (?, 2026, ?, 'R', ?, ?, 200, 7, ?)",
            [pk, day, status, TEAM, EARLY],
        )
    snapshot(conn, EARLY)
    for pk, day in [(1, "2026-06-09"), (2, "2026-06-08")]:
        line = json.dumps({"numberOfPitches": 20, "inningsPitched": "1.2"})
        conn.execute(
            "INSERT INTO player_game_logs VALUES (?, 11, ?, ?, 'pitching', ?, ?)",
            [pk, TEAM, day, line, EARLY],
        )
    conn.execute(
        "INSERT INTO player_game_logs VALUES (1, 12, ?, '2026-06-09', 'pitching', ?, ?)",
        [TEAM, json.dumps({"numberOfPitches": 5, "inningsPitched": "0.1"}), EARLY],
    )
    conn.execute(
        "INSERT INTO mlb_transactions VALUES (1, ?, '2026-06-05', "
        "'Padres placed RHP A on the 15-day injured list.', [13], ?)",
        [TEAM, EARLY],
    )
    yield conn
    conn.close()


def make(db, vintage="live", proofs=None):
    return bullpen.build(db, TEAM, AS_OF, [900], vintage, proofs)


def test_future_rows_cannot_change_the_packet(db):
    before = bullpen.canonical(make(db))
    db.execute(
        "INSERT INTO player_game_logs VALUES (900, 11, ?, '2026-06-10', 'pitching', "
        "'{\"numberOfPitches\": 30}', ?)",
        [TEAM, EARLY],
    )
    db.execute(
        "INSERT INTO game_schedule (game_pk, season, game_date, game_type, status, "
        "home_team_id, away_team_id, ingested_at) "
        "VALUES (901, 2026, '2026-06-11', 'R', 'Final', ?, 200, ?)",
        [TEAM, EARLY],
    )
    assert bullpen.canonical(make(db)) == before


def test_late_ingest_excluded_live_included_retrospective(db):
    db.execute(
        "INSERT INTO player_game_logs VALUES (1, 13, ?, '2026-06-09', 'pitching', "
        '\'{"numberOfPitches": 9, "inningsPitched": "1.0"}\', \'2026-06-12 00:00:00\')',
        [TEAM],
    )
    live = make(db)
    assert live["workload"]["13"]["appearances_7d"] == 0
    assert live["missingness"]["excluded"]["player_game_logs"]["late_ingested"] == 1
    retro = make(db, "retrospective")
    assert retro["vintage"] == "retrospective, unvalidated"
    assert retro["roster"] == "unknown" and retro["pitchers"] == []


def test_availability_is_never_inferred(db):
    p = make(db)
    assert p["pitchers"] == [11, 12, 13]
    assert p["availability"]["12"]["state"] == "unknown"
    assert p["availability"]["11"]["state"] == "unknown"
    assert p["availability"]["13"]["state"] == "confirmed_unavailable"
    assert p["workload"]["13"]["appearances_7d"] == 0
    db.execute(
        "INSERT INTO mlb_transactions VALUES (2, ?, '2026-06-08', "
        "'Padres activated RHP A from the 15-day injured list.', [13], ?)",
        [TEAM, EARLY],
    )
    assert make(db)["availability"]["13"]["state"] == "unknown"


def test_workload_counts_and_off_days(db):
    w = make(db)["workload"]
    assert w["11"]["outs"][:2] == [5, 5] and w["11"]["pitches"][:2] == [20, 20]
    assert w["11"]["consecutive_days"] == 2 and w["11"]["appearances_7d"] == 2
    assert w["12"]["outs"][:3] == [1, 0, None] and w["12"]["consecutive_days"] == 1
    assert w["12"]["outs"][2] is None


def test_played_day_without_rows_is_missing_not_zero(db):
    db.execute("DELETE FROM player_game_logs WHERE game_pk = 2")
    p = make(db)
    assert p["missingness"]["workload_incomplete_dates"] == ["2026-06-08"]
    assert p["workload"]["11"]["outs"][1] is None


def test_no_roster_is_unknown_and_incomplete(db):
    db.execute("DELETE FROM roster_snapshots")
    p = make(db)
    assert p["pitchers"] == [] and p["roster"] == "unknown" and not p["complete"]


def test_complete_and_proofs(db):
    assert make(db)["complete"]
    assert not make(db, proofs={"C8": "fail"})["complete"]
    with pytest.raises(ValueError, match="proof status"):
        make(db, proofs={"C8": "ok"})


def test_duplicate_lines_count_once():
    line = {"game_pk": 1, "player_id": 11, "date": "2026-06-09", "pitches": 10, "innings": "1.0"}
    p = bullpen.build_packet(
        team_id=TEAM,
        as_of=AS_OF,
        vintage="live",
        schedule=[],
        team_games=[{"game_pk": 1, "date": "2026-06-09"}],
        lines=[line, dict(line)],
        roster=[{"player_id": 11, "position_code": "P"}],
        transactions=[],
        proofs={},
        schema_version=1,
        excluded={},
    )
    assert p["workload"]["11"]["outs"][0] == 3 and p["workload"]["11"]["pitches"][0] == 10


def test_bad_games_are_rejected(db):
    with pytest.raises(ValueError, match="not a regular-season"):
        bullpen.build(db, TEAM, AS_OF, [1], "live")
    with pytest.raises(ValueError, match="not a regular-season"):
        bullpen.build(db, TEAM, AS_OF, [12345], "live")


def test_bytes_are_reproducible_and_never_overwritten(db, tmp_path: Path):
    out = tmp_path / "p.json"
    bullpen.write(out, make(db))
    first = out.read_bytes()
    bullpen.write(out, make(db))
    assert out.read_bytes() == first
    with pytest.raises(FileExistsError):
        bullpen.write(out, make(db, proofs={"C8": "fail"}))


def test_verify_detects_scratch_and_changes(db, tmp_path: Path):
    out = tmp_path / "p.json"
    bullpen.write(out, make(db))
    assert bullpen.verify(db, out) == (0, [])
    db.execute("UPDATE player_game_logs SET team_id = team_id WHERE game_pk = 1")
    db.execute(
        "INSERT INTO mlb_transactions VALUES (3, ?, '2026-06-09', "
        "'Padres placed RHP B on the 15-day injured list.', [11], ?)",
        [TEAM, EARLY],
    )
    code, lines = bullpen.verify(db, out)
    assert code == 3 and "CHANGED/availability" in lines
    db.execute("UPDATE game_schedule SET status = 'Postponed' WHERE game_pk = 900")
    assert bullpen.verify(db, out) == (4, ["SCHEDULE_CHANGED/900"])


def test_cli_build_and_verify(db, tmp_path: Path, monkeypatch):
    from typer.testing import CliRunner

    from padres_analytics.cli import app

    db.close()
    monkeypatch.setattr("padres_analytics.storage.db.DUCKDB_PATH", tmp_path / "t.db")
    out = tmp_path / "p.json"
    run = CliRunner()
    built = run.invoke(
        app,
        ["study", "bullpen-packet", "--as-of", AS_OF, "--games", "900", "--out", str(out)],
    )
    assert built.exit_code == 0 and "complete=True" in built.output
    assert run.invoke(app, ["study", "bullpen-packet", "--verify", str(out)]).exit_code == 0
    bad = run.invoke(
        app, ["study", "bullpen-packet", "--as-of", "nope", "--games", "1", "--out", "x"]
    )
    assert bad.exit_code == 2


def test_verify_names_a_schema_bump_as_such(db, tmp_path: Path):
    out = tmp_path / "p.json"
    bullpen.write(out, make(db))
    top = db.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]
    db.execute("INSERT INTO schema_version (version) VALUES (?)", [top + 1])
    assert bullpen.verify(db, out) == (3, ["CHANGED/sources.schema_version"])
