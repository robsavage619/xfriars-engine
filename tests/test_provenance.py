from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pytest

from padres_analytics.ingest import league_transactions as lt
from padres_analytics.ingest import roster_snapshots as rs
from padres_analytics.ingest import runs
from padres_analytics.ingest.mlb_api import MlbApiError
from padres_analytics.ingest.runs import known_run, record_run, report
from padres_analytics.storage.schemas import SCHEMA_VERSION, initialize
from tests.test_league_transactions import NOW, Stub, leg, make_source

TODAY = date(2026, 12, 14)


@pytest.fixture
def db(tmp_path: Path) -> duckdb.DuckDBPyConnection:
    conn = duckdb.connect(str(tmp_path / "p.db"))
    initialize(conn)
    return conn


def latest(db: duckdb.DuckDBPyConnection, source: str) -> dict[str, Any]:
    cur = db.execute(
        "SELECT * FROM ingest_runs WHERE source = ? ORDER BY started_at DESC LIMIT 1", [source]
    )
    return dict(zip([d[0] for d in cur.description], cur.fetchone() or (), strict=True))


def test_clean_run_writes_fields_failed_run_does_not(db):
    with record_run(db, "x") as run:
        run["rows_written"] = 3
        run["coverage_through"] = date(2026, 12, 1)
        run["checks"] = {"a": {"ok": True, "detail": ""}}
    row = latest(db, "x")
    assert row["complete"] and str(row["coverage_through"]) == "2026-12-01"
    with pytest.raises(RuntimeError), record_run(db, "y") as run:
        run["coverage_through"] = date(2026, 12, 1)
        raise RuntimeError("boom")
    row = latest(db, "y")
    assert not row["complete"] and row["coverage_through"] is None
    with record_run(db, "z") as run:
        run["rows_written"] = 1
    assert latest(db, "z")["counts_json"] is None


def test_migration_from_v33_is_idempotent(db):
    for col in ("source_version", "coverage_start", "coverage_through", "counts_json",
                "checks_json", "content_sha256"):  # fmt: skip
        db.execute(f"ALTER TABLE ingest_runs DROP COLUMN {col}")
    db.execute("INSERT INTO ingest_runs (run_id, source, complete) VALUES ('old', 's', TRUE)")
    initialize(db)
    initialize(db)
    cols = {r[0] for r in db.execute("DESCRIBE ingest_runs").fetchall()}
    assert {"coverage_through", "content_sha256", "checks_json"} <= cols
    assert db.execute("SELECT count(*) FROM ingest_runs").fetchone()[0] == 1
    assert db.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] == SCHEMA_VERSION


def test_transaction_load_records_hash_and_failed_window(db):
    start = date(2026, 12, 1)
    stub = Stub({start: [leg(10, 7, "a")]})
    lt.load_window_range(db, start, TODAY, stub, NOW, TODAY)
    first = latest(db, "lab/transactions-load")
    lt.load_window_range(db, start, TODAY, stub, NOW, TODAY)
    second = latest(db, "lab/transactions-load")
    assert first["content_sha256"] == second["content_sha256"]
    assert json.loads(second["counts_json"])["new"] == 0
    bad = Stub({start: MlbApiError("boom")})
    lt.load_window_range(db, start, TODAY, bad, NOW, TODAY)
    row = latest(db, "lab/transactions-load")
    assert json.loads(row["checks_json"])["every_window_ok"]["ok"] is False
    rep = report(db, today=TODAY)
    assert rep["fail"] is True


def test_import_and_snapshot_all_record(db, tmp_path):
    lt.import_from_trade_lab(db, make_source(tmp_path / "t.db"), NOW)
    row = latest(db, "lab/transactions-import")
    assert json.loads(row["checks_json"])["count_matches"]["ok"]
    players = [{"player_id": 1, "player_name": "A", "position_code": "P", "position_name": "P",
                "status": "Active", "jersey_number": "1"}]  # fmt: skip
    rs.capture_all(db, ("40Man",), [135, 119], lambda c, k: players)
    snap = latest(db, "lab/roster-snapshot-all")
    assert json.loads(snap["counts_json"]) == {"captured": 2, "failed": 0, "expected": 2}
    assert json.loads(snap["checks_json"])["all_clubs_captured"]["ok"]
    rs.capture_all(db, ("40Man",), [135, 119], lambda c, k: (_ for _ in ()).throw(MlbApiError("x")))
    assert not json.loads(latest(db, "lab/roster-snapshot-all")["checks_json"])[
        "all_clubs_captured"
    ]["ok"]


def test_known_run_is_dated_and_requires_the_date(db):
    for day in (1, 5):
        with record_run(db, "s") as run:
            run["coverage_through"] = date(2026, 12, day)
        db.execute(
            "UPDATE ingest_runs SET finished_at = ? WHERE run_id = (SELECT run_id FROM "
            "ingest_runs WHERE finished_at IS NOT NULL AND source = 's' "
            "AND CAST(finished_at AS DATE) = CURRENT_DATE ORDER BY started_at DESC LIMIT 1)",
            [datetime(2026, 12, day, 12)],
        )
    got = known_run(db, "s", date(2026, 12, 3))
    assert got is not None and str(got["coverage_through"]) == "2026-12-01"
    assert known_run(db, "s", date(2026, 11, 30)) is None
    with pytest.raises(TypeError):
        known_run(db, "s")  # type: ignore[call-arg]


def test_report_flags(db):
    with record_run(db, "old") as run:
        run["rows_written"] = 1
    with record_run(db, "nochecks") as run:
        run["coverage_through"] = TODAY - timedelta(days=5)
    with record_run(db, "bad") as run:
        run["coverage_through"] = TODAY
        run["checks"] = {"c": {"ok": False, "detail": "no"}}
    with pytest.raises(RuntimeError), record_run(db, "dead"):
        raise RuntimeError("x")
    flags = {s["source"]: s["flags"] for s in report(db, today=TODAY)["sources"]}  # type: ignore[union-attr]
    assert flags["old"] == ["UNRECORDED"] and flags["dead"] == ["INCOMPLETE"]
    assert flags["bad"] == ["CHECK_FAILED"] and flags["nochecks"] == ["NO_ROWS", "NO_CHECKS"]
    stale = {s["source"]: s["flags"] for s in report(db, 3, TODAY)["sources"]}  # type: ignore[union-attr]
    assert "STALE" in stale["nochecks"] and "STALE" not in stale["bad"]
    assert report(db, today=TODAY)["unrecorded"] == 1


def test_report_groups_unrecorded_sources_by_feed(db):
    for source in ("savant/x/2025/1", "savant/x/2026/2", "savant/x/2026/3"):
        with record_run(db, source):
            pass
    with pytest.raises(RuntimeError), record_run(db, "savant/x/2026/4"):
        raise RuntimeError("x")
    out = report(db, today=TODAY)
    lines = {s["source"]: s for s in out["sources"]}  # type: ignore[union-attr]
    assert lines["savant/x/*/*"]["sources"] == 3
    assert lines["savant/x/2026/4"]["flags"] == ["INCOMPLETE"]
    assert out["unrecorded"] == 3 and out["fail"]


def test_cli_provenance_exit_codes(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from padres_analytics.cli import app

    path = tmp_path / "c.db"
    conn = duckdb.connect(str(path))
    initialize(conn)
    with record_run(conn, "ok") as run:
        run["coverage_through"] = date(2026, 12, 1)
        run["checks"] = {"c": {"ok": True, "detail": ""}}
    conn.close()
    monkeypatch.setattr("padres_analytics.storage.db.DUCKDB_PATH", path)
    assert CliRunner().invoke(app, ["lab", "provenance"]).exit_code == 0
    conn = duckdb.connect(str(path))
    with record_run(conn, "bad") as run:
        run["coverage_through"] = date(2026, 12, 1)
        run["checks"] = {"c": {"ok": False, "detail": ""}}
    conn.close()
    assert CliRunner().invoke(app, ["lab", "provenance"]).exit_code == 1


def test_coverage_is_derived_only_for_a_season_closed_before_the_run(tmp_path: Path) -> None:
    conn = duckdb.connect(str(tmp_path / "b.db"))
    initialize(conn)
    for day in ("2025-03-18", "2025-11-01", "2026-03-25", "2026-11-01"):
        conn.execute(
            "INSERT INTO game_schedule (game_pk, season, game_date, game_type, ingested_at) "
            "VALUES (?, ?, ?, 'R', ?)",
            [int(day.replace("-", "")), int(day[:4]), day, day],
        )
    for run_id, source, started, rows in [
        ("closed", "feed/2025/660001", "2026-07-01", 5),
        ("midseason", "feed/2026/660001", "2026-07-01", 5),
        ("empty", "feed/2025/660002", "2026-07-01", 0),
        ("no-season", "feed/135", "2026-07-01", 5),
    ]:
        conn.execute(
            "INSERT INTO ingest_runs (run_id, source, started_at, complete, rows_written) "
            "VALUES (?, ?, ?, TRUE, ?)",
            [run_id, source, started, rows],
        )
    dry = runs.backfill_coverage(conn)
    assert (dry["derived"], dry["unrecorded"]) == (1, 3)
    assert conn.execute("SELECT count(coverage_through) FROM ingest_runs").fetchone() == (0,)
    runs.backfill_coverage(conn, apply=True)
    got = conn.execute(
        "SELECT run_id, CAST(coverage_through AS VARCHAR), source_version FROM ingest_runs "
        "WHERE coverage_through IS NOT NULL"
    ).fetchall()
    assert got == [("closed", "2025-11-01", runs.DERIVED)]
