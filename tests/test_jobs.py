"""Tests for the Studio's named background jobs.

The runner has to hold three properties: a failing step records rather than
aborts the run, only one job holds the writer at a time, and a finished run
survives the server that produced it.
"""

from __future__ import annotations

import threading
import time
from datetime import date
from pathlib import Path

import duckdb
import pytest
from fastapi.testclient import TestClient

from padres_analytics.app import api, jobs
from padres_analytics.storage.schemas import initialize


@pytest.fixture(autouse=True)
def _clean_job_state() -> None:
    jobs.reset_for_tests()


def _wait_for_idle(timeout: float = 5.0) -> None:
    """Block until no job holds the slot."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if jobs.active_job() is None:
            return
        time.sleep(0.01)
    raise AssertionError("job did not finish within timeout")


def _holder(release: threading.Event) -> jobs.Worker:
    """A worker that blocks until released, to hold the job slot."""

    def worker(reporter: jobs.JobReporter) -> None:
        reporter.step("hold", lambda: (release.wait(timeout=5), "ok")[1])

    return worker


def _briefing_for(season: int) -> jobs.Worker:
    """A worker that records which season it ran for."""

    def worker(reporter: jobs.JobReporter) -> None:
        reporter.step("briefing", lambda: f"ran for {season}")

    return worker


def _scan_step(reporter: jobs.JobReporter) -> None:
    """A minimal one-step worker."""
    reporter.step("scan", lambda: "3 new")


@pytest.fixture()
def db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A temp padres.db that both the runner and the API point at."""
    db_path = tmp_path / "padres.db"
    conn = duckdb.connect(str(db_path))
    initialize(conn)
    conn.close()
    monkeypatch.setattr(api, "DUCKDB_PATH", db_path)
    monkeypatch.setattr("padres_analytics.config.DUCKDB_PATH", db_path)
    monkeypatch.setattr("padres_analytics.storage.db.DUCKDB_PATH", db_path)
    return db_path


def test_steps_record_progress_and_outcome(db: Path) -> None:
    def worker(reporter: jobs.JobReporter) -> None:
        reporter.step("first", lambda: "did a thing")
        reporter.summarize("all good")

    jobs.start("discover", worker, season=2026)
    _wait_for_idle()

    state = jobs.latest("discover")
    assert state is not None
    assert state["running"] is False and state["ok"] is True
    assert state["summary"] == "all good"
    assert state["steps"] == [{"name": "first", "ok": True, "detail": "did a thing"}]


def test_a_failing_step_is_recorded_and_the_chain_continues(db: Path) -> None:
    """A stale pull shouldn't cost you the detectors that would still have run."""
    ran_after = []

    def worker(reporter: jobs.JobReporter) -> None:
        reporter.step("boom", lambda: (_ for _ in ()).throw(RuntimeError("statcast stale")))
        reporter.step("after", lambda: ran_after.append(1) or "ran anyway")

    jobs.start("discover", worker)
    _wait_for_idle()

    state = jobs.latest("discover")
    assert state is not None
    assert ran_after == [1], "the step after a failure must still run"
    assert state["steps"][0]["ok"] is False
    assert "statcast stale" in state["steps"][0]["detail"]
    assert state["steps"][1]["ok"] is True
    assert state["ok"] is False, "a run with any failed step is not ok"


def test_a_worker_that_explodes_is_captured_not_swallowed(db: Path) -> None:
    def worker(reporter: jobs.JobReporter) -> None:
        raise ValueError("chain could not start")

    jobs.start("discover", worker)
    _wait_for_idle()

    state = jobs.latest("discover")
    assert state is not None
    assert state["ok"] is False
    assert "chain could not start" in state["steps"][0]["detail"]


def test_only_one_job_runs_at_a_time(db: Path) -> None:
    release = threading.Event()

    def slow(reporter: jobs.JobReporter) -> None:
        reporter.step("hold", lambda: (release.wait(timeout=5), "done")[1])

    jobs.start("sync", slow)
    try:
        with pytest.raises(jobs.JobBusyError) as caught:
            jobs.start("discover", _scan_step)
        assert caught.value.running == "sync"
    finally:
        release.set()
        _wait_for_idle()

    # The slot frees once the first job finishes.
    jobs.start("discover", _scan_step)
    _wait_for_idle()
    assert jobs.latest("discover") is not None


def test_a_finished_run_survives_the_server(db: Path) -> None:
    jobs.start("discover", _scan_step, season=2026)
    _wait_for_idle()
    jobs.reset_for_tests()  # as if the process restarted

    assert jobs.latest("discover") is None
    conn = duckdb.connect(str(db))
    try:
        persisted = jobs.last_persisted(conn, "discover")
    finally:
        conn.close()

    assert persisted is not None
    assert persisted["season"] == 2026 and persisted["ok"] is True
    assert persisted["steps"] == [{"name": "scan", "ok": True, "detail": "3 new"}]


def test_status_endpoint_falls_back_to_the_persisted_run(db: Path) -> None:
    jobs.start("discover", _scan_step)
    _wait_for_idle()
    jobs.reset_for_tests()

    body = TestClient(api.app).get("/api/actions/discover").json()
    assert body["running"] is False
    assert body["steps"][0]["detail"] == "3 new"


def test_status_endpoint_is_honest_when_nothing_has_run(db: Path) -> None:
    body = TestClient(api.app).get("/api/actions/discover").json()
    assert body["running"] is False and body["steps"] == []


def test_discover_endpoint_reports_a_conflict_rather_than_queueing(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = threading.Event()
    monkeypatch.setattr(
        api.chains,
        "sync_worker",
        lambda season, only=None: _holder(release),
    )
    client = TestClient(api.app)
    try:
        assert client.post("/api/actions/sync").json()["started"] is True
        blocked = client.post("/api/actions/discover").json()
        assert blocked == {"started": False, "running": True, "blocked_by": "sync"}
    finally:
        release.set()
        _wait_for_idle()


def test_discover_endpoint_starts_the_chain(db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        api.chains,
        "discovery_worker",
        lambda season: _briefing_for(season),
    )
    client = TestClient(api.app)

    started = client.post("/api/actions/discover?season=2026").json()
    assert started["started"] is True and started["season"] == 2026
    _wait_for_idle()

    body = client.get("/api/actions/discover").json()
    assert body["steps"][0]["detail"] == "ran for 2026"


def _failing(reporter: jobs.JobReporter) -> None:
    reporter.step("briefing", lambda: (_ for _ in ()).throw(RuntimeError("stale")))


def test_daily_endpoint_starts_the_chain(db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(api.chains, "daily_worker", lambda season: _briefing_for(season))
    client = TestClient(api.app)

    assert client.post("/api/actions/daily?season=2026").json()["started"] is True
    _wait_for_idle()
    assert client.get("/api/actions/daily").json()["steps"][0]["detail"] == "ran for 2026"


def test_runs_check_is_503_until_both_jobs_ran_ok(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = TestClient(api.app)
    assert client.get("/api/runs/check").status_code == 503  # NEVER ran

    monkeypatch.setattr(api.chains, "sync_worker", lambda season, only=None: _briefing_for(season))
    monkeypatch.setattr(api.chains, "daily_worker", lambda season: _failing)
    client.post("/api/actions/sync")
    _wait_for_idle()
    client.post("/api/actions/daily")
    _wait_for_idle()
    by_job = {r["job"]: r["status"] for r in client.get("/api/runs").json()}
    assert by_job == {"sync": "OK", "daily": "FAILED"}
    assert client.get("/api/runs/check").status_code == 503

    time.sleep(1.1)  # runs are ordered by whole-second start time
    monkeypatch.setattr(api.chains, "daily_worker", lambda season: _briefing_for(season))
    client.post("/api/actions/daily")
    _wait_for_idle()
    assert client.get("/api/runs/check").status_code == 200


def test_run_health_flags_a_missed_night(db: Path) -> None:
    conn = duckdb.connect(str(db))
    initialize(conn)
    old = "2026-01-01T00:00:00+00:00"
    for job in jobs.SCHEDULED_JOBS:
        conn.execute(
            "INSERT INTO studio_jobs (run_id, job, season, started_at, finished_at, ok, summary,"
            " steps_json) VALUES (?,?,?,?,?,?,?,?)",
            [f"r-{job}", job, 2026, old, old, True, "", "[]"],
        )
    assert {r["status"] for r in jobs.run_health(conn)} == {"STALE"}
    conn.close()


def test_events_job_fails_a_group_that_wrote_nothing(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "padres_analytics.ingest.statcast_events.ingest_roster_events",
        lambda conn, season: {"batted_balls": {"A": 5, "B": 0}, "pitches": {"A": 0}},
    )
    client = TestClient(api.app)
    assert client.post("/api/actions/events?season=2026").json()["started"] is True
    _wait_for_idle()

    body = client.get("/api/actions/events").json()
    by_name = {s["name"]: s for s in body["steps"]}
    assert by_name["batted_balls"]["ok"] is True
    assert "no data for B" in by_name["batted_balls"]["detail"]
    assert by_name["pitches"]["ok"] is False
    assert body["ok"] is False


def test_metrics_form_lands_a_row_tagged_by_the_cards_angle(db: Path) -> None:
    conn = duckdb.connect(str(db))
    conn.execute(
        "INSERT INTO board_cards (card_id, kind, angle_key, subject, image_path, status) "
        "VALUES ('c1', 'season_story', 'pitcher_luck', 'Joe Musgrove', 'x.png', 'queued')"
    )
    conn.close()
    client = TestClient(api.app)

    ok = client.post(
        "/api/board/cards/c1/metrics",
        json={"tweet": "https://x.com/xFriars/status/1866000000000000000", "likes": 12},
    )
    assert ok.json() == {
        "recorded": True,
        "tweet_id": "1866000000000000000",
        "angle_key": "pitcher_luck",
    }
    conn = duckdb.connect(str(db))
    row = conn.execute(
        "SELECT posted_tweet_id, likes, angle_key, subject FROM post_metrics"
    ).fetchone()
    conn.close()
    assert row == ("1866000000000000000", 12, "pitcher_luck", "Joe Musgrove")

    assert client.post("/api/board/cards/c1/metrics", json={"tweet": "nope"}).status_code == 422
    assert (
        client.post("/api/board/cards/zz/metrics", json={"tweet": "1866000000000"}).status_code
        == 404
    )
    assert (
        client.post(
            "/api/board/cards/c1/metrics", json={"tweet": "1866000000000", "likes": -1}
        ).status_code
        == 422
    )


def test_sync_scope_moves_runs_only_roster_and_transactions(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, object] = {}

    def fake_sync(conn: object, season: int, only: frozenset[str] | None = None) -> list:
        seen["only"] = only
        return []

    monkeypatch.setattr("padres_analytics.ingest.sync.run_sync", fake_sync)
    client = TestClient(api.app)
    assert client.post("/api/actions/sync?scope=bogus").status_code == 422
    assert client.post("/api/actions/sync?scope=moves").json()["started"] is True
    _wait_for_idle()
    assert seen["only"] == {"roster", "current-roster", "transactions"}


def test_the_scheduled_daily_job_runs_the_detectors_and_the_scan(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(api.chains, "_run_detectors", lambda conn, day: "2 new")
    monkeypatch.setattr(api.chains, "_run_scan", lambda conn, day: "1 new")
    client = TestClient(api.app)
    assert client.post("/api/actions/daily?season=2026").json()["started"] is True
    _wait_for_idle()
    steps = [s["name"] for s in client.get("/api/actions/daily").json()["steps"]]
    assert steps[:4] == ["coverage", "detect", "scan", "briefing"]


def test_a_crashed_detector_fails_the_step(db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(name: str) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr("padres_analytics.detect.base.get_detector", boom)
    conn = duckdb.connect(str(db))
    initialize(conn)
    with pytest.raises(RuntimeError, match="failed: "):
        api.chains._run_detectors(conn, date(2026, 7, 5))
    conn.close()


def test_pad_daily_attaches_history_before_the_detectors(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from typer.testing import CliRunner

    from padres_analytics import cli, daily
    from padres_analytics.storage import db as storage_db

    calls: list[str] = []

    class StopError(Exception):
        pass

    monkeypatch.setattr(storage_db, "attach_trades", lambda conn: calls.append("attach"))
    monkeypatch.setattr(cli, "_require_fresh", lambda conn, season: None)
    monkeypatch.setattr(api.chains, "refresh_candidates", lambda *a: calls.append("refresh"))

    def stop(*a: object, **k: object) -> None:
        raise StopError

    monkeypatch.setattr(daily, "run_briefing", stop)
    CliRunner().invoke(cli.app, ["daily", "--season", "2026"])
    assert calls == ["attach", "refresh"]
