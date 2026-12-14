from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path

import duckdb
import pytest

from padres_analytics.storage.schemas import initialize
from padres_analytics.study import ops

NOW = datetime(2027, 6, 1, 12, 0)


@pytest.fixture
def db(tmp_path: Path) -> duckdb.DuckDBPyConnection:
    conn = duckdb.connect(str(tmp_path / "p.db"))
    initialize(conn)
    return conn


def _snapshot(conn, hours_old: float, sid: str = "s1") -> None:
    conn.execute(
        "INSERT INTO roster_snapshots VALUES (?, 135, 2027, '40Man', ?, 'api', 40, 'x')",
        [sid, NOW - timedelta(hours=hours_old)],
    )


def _run(conn, source: str, rid: str, complete: bool, started: datetime) -> None:
    conn.execute(
        "INSERT INTO ingest_runs (run_id, source, started_at, finished_at, complete) "
        "VALUES (?, ?, ?, ?, ?)",
        [rid, source, started, started + timedelta(minutes=1), complete],
    )


def test_every_table_has_exactly_one_backup_decision(db):
    names = [
        r[0]
        for r in db.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'main' AND table_type = 'BASE TABLE'"
        ).fetchall()
    ]
    neither = [t for t in names if not ops.is_backup(t) and not ops.is_rebuildable(t)]
    both = [t for t in names if ops.is_backup(t) and ops.is_rebuildable(t)]
    assert neither == [] and both == []


def test_metrics_flags_stale_or_missing_snapshot_and_writes_nothing(db):
    assert ops.metrics(db, NOW)["halt"] == ["snapshot_missing"]
    _snapshot(db, 40)
    out = ops.metrics(db, NOW)
    assert out["halt"] == ["snapshot_stale"] and out["snapshot"]["age_hours"] == 40.0
    before = db.execute("SELECT count(*) FROM roster_snapshots").fetchone()
    db.execute("DELETE FROM roster_snapshots")
    _snapshot(db, 3)
    assert ops.metrics(db, NOW)["halt"] == []
    assert before == (1,)


def test_failed_lab_run_halts_but_other_sources_only_list(db):
    _snapshot(db, 1)
    _run(db, "lab/rights", "a", True, NOW - timedelta(days=2))
    _run(db, "lab/rights", "b", False, NOW - timedelta(days=1))
    _run(db, "mlb/leaders", "c", False, NOW - timedelta(days=1))
    _run(db, "mlb/schedule", "d", False, NOW - timedelta(days=2))
    _run(db, "mlb/schedule", "e", True, NOW - timedelta(days=1))
    out = ops.metrics(db, NOW)
    assert [f["source"] for f in out["failed_runs"]] == ["lab/rights", "mlb/leaders"]
    assert out["halt"] == ["failed_run/lab/rights"]


def test_oldest_unresolved_decision_ignores_resolved_ones(db):
    _snapshot(db, 1)
    cols = "(decision_id, revision, previous_digest, digest, status, question_id, recorded_at)"
    rows = [
        ("old", 1, "", "d1", "open", NOW - timedelta(days=9)),
        ("old", 2, "d1", "d2", "resolved", NOW - timedelta(days=5)),
        ("mid", 1, "", "d3", "open", NOW - timedelta(days=4)),
        ("new", 1, "", "d4", "open", NOW - timedelta(days=1)),
    ]
    db.executemany(f"INSERT INTO lab_decisions {cols} VALUES (?, ?, ?, ?, ?, 'q', ?)", rows)
    got = ops.metrics(db, NOW)["oldest_unresolved_decision"]
    assert got["decision_id"] == "mid" and got["age_days"] == 4.0
    assert ops.metrics(db, NOW)["drift"] == []


def _scored(conn, days_back: int, predicted: float, observed: float) -> None:
    conn.execute(
        "INSERT INTO lab_scored VALUES ('set', 'm', ?, ?, 'g', ?, NULL, NULL, ?, ?)",
        [f"p{days_back}", date(2027, 5, 31) - timedelta(days=days_back), predicted, observed, NOW],
    )


def test_drift_is_null_without_enough_rows_then_reports_the_change(db):
    _snapshot(db, 1)
    for d in range(30):
        _scored(db, d, 1.0, 0.0)
    thin = ops.metrics(db, NOW)["drift"][0]
    assert thin["change"] is None and "under 30" in thin["reason"]
    for d in range(30, 60):
        _scored(db, d, 0.5, 0.0)
    full = ops.metrics(db, NOW)["drift"][0]
    assert full["recent_bias"] == 1.0 and full["prior_bias"] == 0.5 and full["change"] == 0.5


def _seed(conn) -> None:
    conn.execute(
        "INSERT INTO roster_snapshots VALUES ('s1', 135, 2027, '40Man', ?, 'api', 40, 'x')",
        [NOW],
    )
    conn.execute(
        "INSERT INTO lab_releases VALUES ('r', 's', ?, 'pass', '[]', '{}', '{}', '{}', '[]', "
        "'[]', NULL)",
        [NOW],
    )


def test_backup_then_restore_round_trips_every_table(db, tmp_path):
    _seed(db)
    info = ops.backup(db, tmp_path / "bk", NOW)
    assert info["tables"] > 20 and info["rows"] >= 2
    man = json.loads((tmp_path / "bk" / "manifest.json").read_text())
    assert "roster_snapshots" in man["tables"] and "statcast_all_pitches" not in man["tables"]
    assert "statcast_all_pitches" in man["rebuildable_not_saved"]
    out = ops.rehearse_restore(tmp_path / "bk", tmp_path / "scratch.db")
    assert out["verdict"] == "pass" and out["problems"] == []
    back = duckdb.connect(str(tmp_path / "scratch.db"))
    assert back.execute("SELECT count(*) FROM lab_releases").fetchone() == (1,)


def test_a_changed_or_missing_file_fails_and_names_the_table(db, tmp_path):
    _seed(db)
    ops.backup(db, tmp_path / "bk", NOW)
    f = tmp_path / "bk" / "roster_snapshots.parquet"
    f.write_bytes(f.read_bytes() + b"x")
    out = ops.rehearse_restore(tmp_path / "bk", tmp_path / "s1.db")
    assert out["verdict"] == "fail" and out["problems"] == [
        "roster_snapshots: file changed since backup"
    ]
    f.unlink()
    out = ops.rehearse_restore(tmp_path / "bk", tmp_path / "s2.db")
    assert out["problems"] == ["roster_snapshots: file missing"]


def test_a_restore_that_loses_rows_fails_the_fingerprint(db, tmp_path):
    _seed(db)
    ops.backup(db, tmp_path / "bk", NOW)
    sql = tmp_path / "bk" / "restore.sql"
    sql.write_text(
        "\n".join(ln for ln in sql.read_text().splitlines() if 'INTO "lab_releases"' not in ln)
        + "\n"
    )
    out = ops.rehearse_restore(tmp_path / "bk", tmp_path / "s3.db")
    assert out["verdict"] == "fail" and out["problems"][0].startswith("lab_releases: restored 0")


def test_refusals_and_the_stored_rehearsal(db, tmp_path):
    _seed(db)
    (tmp_path / "full").mkdir()
    (tmp_path / "full" / "x").write_text("1")
    with pytest.raises(ops.OpsError, match="not empty"):
        ops.backup(db, tmp_path / "full", NOW)
    ops.backup(db, tmp_path / "bk", NOW)
    (tmp_path / "taken.db").write_text("")
    with pytest.raises(ops.OpsError, match="already exists"):
        ops.rehearse_restore(tmp_path / "bk", tmp_path / "taken.db")
    out = ops.rehearse_restore(tmp_path / "bk", tmp_path / "ok.db")
    rid = ops.record_rehearsal(db, tmp_path / "bk", out, NOW)
    row = db.execute(
        "SELECT verdict, tables FROM lab_restore_rehearsals WHERE rehearsal_id = ?", [rid]
    ).fetchone()
    assert row == ("pass", out["tables"])


def test_a_table_with_no_decision_refuses_the_backup(db, tmp_path):
    db.execute("CREATE TABLE brand_new (a INTEGER)")
    with pytest.raises(ops.OpsError, match="brand_new"):
        ops.backup(db, tmp_path / "bk", NOW)
    assert not (tmp_path / "bk").exists()


def test_default_clock_is_naive_utc_like_the_stored_snapshots(db):
    from datetime import UTC

    utc = datetime.now(UTC).replace(tzinfo=None)
    db.execute(
        "INSERT INTO roster_snapshots VALUES ('u', 135, 2027, '40Man', ?, 'api', 40, 'x')",
        [utc - timedelta(minutes=30)],
    )
    age = ops.metrics(db)["snapshot"]["age_hours"]
    assert 0.4 <= age <= 0.6


def test_restore_adds_columns_the_live_table_gained_after_initialize(db, tmp_path):
    db.execute("ALTER TABLE predictions ADD COLUMN extra_note VARCHAR")
    db.execute("INSERT INTO predictions (prediction_id, claim, extra_note) VALUES ('p', 'c', 'x')")
    ops.backup(db, tmp_path / "bk", NOW)
    out = ops.rehearse_restore(tmp_path / "bk", tmp_path / "s.db")
    assert out["verdict"] == "pass", out["problems"]
    back = duckdb.connect(str(tmp_path / "s.db"))
    assert back.execute("SELECT extra_note FROM predictions").fetchone() == ("x",)


def test_restore_creates_tables_that_only_an_ingest_makes(db, tmp_path):
    db.execute("CREATE TABLE standings (team_id INTEGER, wins INTEGER)")
    db.execute("INSERT INTO standings VALUES (135, 90)")
    ops.backup(db, tmp_path / "bk", NOW)
    out = ops.rehearse_restore(tmp_path / "bk", tmp_path / "s.db")
    assert out["verdict"] == "pass", out["problems"]
    back = duckdb.connect(str(tmp_path / "s.db"))
    assert back.execute("SELECT team_id, wins FROM standings").fetchone() == (135, 90)
