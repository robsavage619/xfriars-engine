from __future__ import annotations

import json
import shutil
from datetime import UTC, date, datetime, timedelta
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


def _rehearsal(conn, hours_old: float, verdict: str = "pass") -> None:
    conn.execute(
        "INSERT INTO lab_restore_rehearsals VALUES (?, ?, 'd', 1, 1, 1.0, ?, '[]', 'x')",
        [f"r{hours_old}{verdict}", NOW - timedelta(hours=hours_old), verdict],
    )


def _local(utc_naive: datetime) -> datetime:
    """The machine-local wall time the minor-league loader would store for a UTC instant."""
    return utc_naive.replace(tzinfo=UTC).astimezone().replace(tzinfo=None)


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
    _rehearsal(db, 1)
    assert ops.metrics(db, NOW)["halt"] == ["snapshot_missing"]
    _snapshot(db, 40)
    out = ops.metrics(db, NOW)
    assert out["halt"] == ["snapshot_stale"] and out["snapshot"]["age_hours"] == 40.0
    before = db.execute("SELECT count(*) FROM roster_snapshots").fetchone()
    db.execute("DELETE FROM roster_snapshots")
    _snapshot(db, 3)
    assert ops.metrics(db, NOW)["halt"] == []
    assert before == (1,)


def test_a_feed_with_no_good_load_for_two_days_halts_and_a_failed_load_does_not_count(db):
    _rehearsal(db, 1)
    _snapshot(db, 3)
    assert ops.metrics(db, NOW)["halt"] == []

    def load(hours_old: float, status: str) -> None:
        at = _local(NOW - timedelta(hours=hours_old))
        db.execute(
            "INSERT INTO milb_loads VALUES "
            "(?, 2027, '2027-05-30', 11, 'hitting', ?, 1, 1, 0, 1, 0, ?)",
            [f"m{hours_old}{status}", at, status],
        )

    load(60, "ok")
    load(2, "failed")
    out = ops.metrics(db, NOW)
    assert out["halt"] == ["feed_stale/milb_daily"]
    assert out["feeds"]["milb_daily"]["age_hours"] == 60.0
    load(5, "ok")
    assert ops.metrics(db, NOW)["halt"] == []
    db.execute(
        "INSERT INTO transaction_loads VALUES ('t', 'k', '2027-05-01', '2027-05-02', ?, 1, 1, 0, "
        "'ok', 's')",
        [NOW - timedelta(hours=72)],
    )
    assert ops.metrics(db, NOW)["halt"] == ["feed_stale/league_transactions"]


def test_failed_lab_run_halts_but_other_sources_only_list(db):
    _snapshot(db, 1)
    _rehearsal(db, 1)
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
    _rehearsal(db, 1)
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


def test_restore_keeps_the_primary_key_so_on_conflict_still_works(db, tmp_path):
    db.execute(
        "CREATE TABLE standings (team_id INTEGER, season INTEGER, wins INTEGER, "
        "PRIMARY KEY (team_id, season))"
    )
    db.execute("INSERT INTO standings VALUES (135, 2027, 90)")
    ops.backup(db, tmp_path / "bk", NOW)
    out = ops.rehearse_restore(tmp_path / "bk", tmp_path / "s.db")
    assert out["verdict"] == "pass", out["problems"]
    back = duckdb.connect(str(tmp_path / "s.db"))
    back.execute("INSERT INTO standings VALUES (135, 2027, 91) ON CONFLICT DO NOTHING")
    assert back.execute("SELECT wins FROM standings").fetchall() == [(90,)]


def test_backup_halts_when_missing_stale_or_only_failed(db):
    _snapshot(db, 1)
    assert ops.metrics(db, NOW)["halt"] == ["backup_missing"]
    _rehearsal(db, 1, "fail")
    assert ops.metrics(db, NOW)["halt"] == ["backup_missing"]
    _rehearsal(db, 60)
    assert ops.metrics(db, NOW)["halt"] == ["backup_stale"]
    _rehearsal(db, 47)
    assert ops.metrics(db, NOW)["halt"] == []


def _dir(root: Path, name: str, manifest: bool = True) -> None:
    (root / name).mkdir()
    if manifest:
        (root / name / "manifest.json").write_text("{}")


def test_prune_keeps_the_newest_and_touches_nothing_it_did_not_make(tmp_path):
    for n in ("20270101-010101", "20270102-010101", "20270103-010101", "20270104-010101"):
        _dir(tmp_path, n)
    _dir(tmp_path, "20270105-010101-failed")
    _dir(tmp_path, "hand-made")
    _dir(tmp_path, "20270100-000000", manifest=False)
    gone = ops.prune(tmp_path, 2)
    assert gone == ["20270101-010101", "20270102-010101"]
    left = sorted(p.name for p in tmp_path.iterdir())
    assert left == [
        "20270100-000000", "20270103-010101", "20270104-010101",
        "20270105-010101-failed", "hand-made",
    ]  # fmt: skip


def _factories(path: Path):
    import contextlib

    @contextlib.contextmanager
    def read():
        c = duckdb.connect(str(path), read_only=True)
        try:
            yield c
        finally:
            c.close()

    @contextlib.contextmanager
    def write():
        c = duckdb.connect(str(path))
        try:
            yield c
        finally:
            c.close()

    return read, write


def test_scheduled_run_passes_stores_the_row_and_prunes(db, tmp_path):
    _seed(db)
    path = tmp_path / "p.db"
    db.close()
    root = tmp_path / "backups"
    root.mkdir()
    _dir(root, "20260101-000000")
    _dir(root, "20260102-000000")
    read, write = _factories(path)
    out = ops.scheduled_run(read, write, root, NOW, keep=2)
    assert out["verdict"] == "pass" and out["pruned"] == ["20260101-000000"]
    assert sorted(p.name for p in root.iterdir()) == ["20260102-000000", "20270601-120000"]
    assert not (root / "20270601-120000" / "scratch.db").exists()
    conn = duckdb.connect(str(path))
    assert conn.execute("SELECT verdict FROM lab_restore_rehearsals").fetchall() == [("pass",)]


def test_scheduled_run_failure_keeps_old_backups_and_marks_the_new_one(db, tmp_path, monkeypatch):
    _seed(db)
    path = tmp_path / "p.db"
    db.close()
    root = tmp_path / "backups"
    root.mkdir()
    _dir(root, "20260101-000000")
    _dir(root, "20260102-000000")
    monkeypatch.setattr(
        ops, "rehearse_restore",
        lambda d, s: {"tables": 1, "rows": 1, "seconds": 0.1, "verdict": "fail",
                      "problems": ["x"], "manifest_sha256": "m"},
    )  # fmt: skip
    read, write = _factories(path)
    out = ops.scheduled_run(read, write, root, NOW, keep=1)
    assert out["verdict"] == "fail" and out["pruned"] == []
    assert sorted(p.name for p in root.iterdir()) == [
        "20260101-000000", "20260102-000000", "20270601-120000-failed",
    ]  # fmt: skip


def test_a_locked_database_is_retried_then_fails_visibly(tmp_path):
    import contextlib

    calls = []

    @contextlib.contextmanager
    def locked():
        calls.append(1)
        raise duckdb.IOException("Could not set lock on file")
        yield

    sleeps = []
    with pytest.raises(ops.OpsError, match="still locked after 3 tries"):
        ops.scheduled_run(locked, locked, tmp_path / "r", NOW, tries=3, wait=60,
                          sleep=sleeps.append)  # fmt: skip
    assert len(calls) == 3 and sleeps == [60, 60]


def test_a_backup_copied_elsewhere_restores_from_its_new_location(db, tmp_path):
    _seed(db)
    ops.backup(db, tmp_path / "bk")
    shutil.copytree(tmp_path / "bk", tmp_path / "moved" / "bk")
    shutil.rmtree(tmp_path / "bk")
    out = ops.rehearse_restore(tmp_path / "moved" / "bk", tmp_path / "s.db")
    assert out["verdict"] == "pass", out["problems"]


def test_restore_over_a_populated_database_respects_foreign_keys(db, tmp_path):
    db.execute(
        "INSERT INTO stat_candidates (candidate_id, detector, as_of, payload_kind, facts_json, "
        "provenance_json, coverage_window, claim_scope, novelty_score) "
        "VALUES ('c1', 'd', DATE '2026-01-01', 'k', '{}', '{}', 'w', 's', 0.0)"
    )
    db.execute("INSERT INTO tweet_drafts (draft_id, candidate_id, text) VALUES ('t1', 'c1', 'x')")
    ops.backup(db, tmp_path / "bk", NOW)
    assert ops.restore(db, tmp_path / "bk") > 0
    assert db.execute("SELECT count(*) FROM stat_candidates").fetchone() == (1,)
    assert db.execute("SELECT count(*) FROM tweet_drafts").fetchone() == (1,)


def test_a_feed_that_never_loaded_is_flagged_without_halting(db):
    _snapshot(db, 1)
    _rehearsal(db, 1)
    out = ops.metrics(db, NOW)
    assert out["halt"] == []
    assert out["flags"] == ["feed_never_loaded/league_transactions", "feed_never_loaded/milb_daily"]
    db.execute(
        "INSERT INTO transaction_loads VALUES ('t', 'k', '2027-05-01', '2027-05-02', ?, 1, 1, 0, "
        "'failed', 's')",
        [NOW - timedelta(hours=1)],
    )
    assert "feed_never_loaded/league_transactions" in ops.metrics(db, NOW)["flags"]


def test_minor_league_load_times_are_local_and_compared_in_utc(db):
    _snapshot(db, 1)
    _rehearsal(db, 1)
    db.execute(
        "INSERT INTO milb_loads VALUES ('m', 2027, '2027-05-30', 11, 'hitting', ?, 1, 1, 0, 1, 0, "
        "'ok')",
        [_local(NOW - timedelta(hours=44))],
    )
    out = ops.metrics(db, NOW)
    assert out["feeds"]["milb_daily"]["age_hours"] == 44.0
    assert out["halt"] == []


def test_due_scores_list_matured_decisions_and_predictions(db):
    _snapshot(db, 1)
    _rehearsal(db, 1)
    cols = (
        "(decision_id, revision, previous_digest, digest, status, question_id, verdict, "
        "recorded_at)"
    )
    due = json.dumps({"due_date": "2027-05-31", "expires_at": "2027-07-01T00:00:00"})
    later = json.dumps({"due_date": "2027-06-02", "expires_at": "2027-07-01T00:00:00"})
    rows = [
        ("due", 1, "", "a", "verdict", "q1", due, NOW - timedelta(days=9)),
        ("later", 1, "", "b", "verdict", "q2", later, NOW - timedelta(days=9)),
        ("done", 1, "", "c", "verdict", "q3", due, NOW - timedelta(days=9)),
        ("done", 2, "c", "d", "resolved", "q3", due, NOW - timedelta(days=2)),
        ("open", 1, "", "e", "open", "q4", None, NOW - timedelta(days=2)),
    ]
    db.executemany(f"INSERT INTO lab_decisions {cols} VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)
    db.executemany(
        "INSERT INTO predictions (prediction_id, claim, resolves_by, outcome) "
        "VALUES (?, 'c', ?, ?)",
        [("p1", date(2027, 5, 1), "open"), ("p2", date(2027, 6, 1), "open"),
         ("p3", date(2027, 6, 2), "open"), ("p4", date(2027, 5, 1), "correct")],
    )  # fmt: skip
    out = ops.metrics(db, NOW)["due"]
    want = {"decision_id": "due", "due_date": "2027-05-31", "question_id": "q1"}
    assert out["decisions"] == [want]
    assert out["predictions"] == {"open_and_due": 2, "oldest_due": date(2027, 5, 1)}
    assert ops.metrics(db, NOW)["halt"] == []
