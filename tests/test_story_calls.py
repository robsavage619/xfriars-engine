"""A story the Board approves for posting logs its luck call, once, behind the same gate.

Approval (``set_card_status`` to ``queued``) is where publication is knowable: a
rendered card is only a draft, and the post step handles tweet drafts, never
story cards. The call logged is the one the card printed, taken from the facts
stored when it was rendered.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pytest
from fastapi.testclient import TestClient

from padres_analytics import predict
from padres_analytics.app import api
from padres_analytics.board import add_card, log_published_call, set_card_status
from padres_analytics.detect.angles import Stat, StoryAngle
from padres_analytics.predict import log_predictions
from padres_analytics.storage.schemas import initialize

from .conftest import clear_card

_IN_SEASON = date(2026, 6, 20)
_OFFSEASON = date(2026, 12, 20)


@pytest.fixture(autouse=True)
def _clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real date is the day these calls are made."""
    monkeypatch.setattr(predict, "_today", lambda: _IN_SEASON)


def _pitcher(pid: int = 10, key: str = "pitcher_luck") -> StoryAngle:
    return StoryAngle(
        key=key,
        subject="Arm Ten",
        title="OUTRUNNING THE ARM",
        headline="Arm Ten's 1.96 ERA outruns a 4.49 FIP.",
        thesis="t",
        direction="down",
        effect=2.5,
        reliability=0.4,
        interest=1.0,
        confidence="low",
        as_of=_IN_SEASON,
        subject_id=pid,
        stats=[
            Stat("pit_era", 1.96, "count", "ERA", 100),
            Stat("pit_fip", 4.49, "count", "FIP", 100),
        ],
    )


def _card(conn: duckdb.DuckDBPyConnection, angle: StoryAngle, kind: str = "season_story") -> str:
    return add_card(conn, angle, "/tmp/x.png", kind=kind, reconciled=True)


def _predictions(conn: duckdb.DuckDBPyConnection) -> list[tuple[object, ...]]:
    try:
        return conn.execute(
            "SELECT detector, subject_id, baseline, target, resolves_by, claim, outcome "
            "FROM predictions"
        ).fetchall()
    except (duckdb.CatalogException, duckdb.BinderException):
        return []


def _runs(conn: duckdb.DuckDBPyConnection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT note, complete, counts_json FROM ingest_runs "
        "WHERE source = 'board/prediction-log' ORDER BY started_at"
    ).fetchall()
    return [{"note": n, "complete": c, "counts": json.loads(j)} for n, c, j in rows]


def test_a_rendered_card_that_is_never_approved_logs_nothing(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    cid = _card(padres_db, _pitcher())
    set_card_status(padres_db, cid, "dismissed")

    assert _predictions(padres_db) == []
    assert _runs(padres_db) == []


def test_approving_the_card_logs_the_call_it_printed(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    cid = _card(padres_db, _pitcher())

    log_published_call(padres_db, cid, as_of=_IN_SEASON)

    (row,) = _predictions(padres_db)
    assert row[:4] == ("pitcher_luck", 10, 1.96, 4.49)
    assert row[4] == _IN_SEASON + timedelta(days=30)
    assert row[5] == "Arm Ten's 1.96 ERA outruns a 4.49 FIP." and row[6] == "open"
    (run,) = _runs(padres_db)
    assert run["note"] == cid and run["complete"] is True
    assert run["counts"]["predictions_logged"] == 1


def test_the_status_flip_is_the_seam(
    padres_db: duckdb.DuckDBPyConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(predict, "_today", date.today)
    cid = _card(padres_db, _pitcher())

    clear_card(padres_db, cid)
    assert set_card_status(padres_db, cid, "queued")

    assert len(_predictions(padres_db)) == 1


def test_a_rerendered_and_reapproved_card_is_not_logged_twice(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    cid = _card(padres_db, _pitcher())
    log_published_call(padres_db, cid, as_of=_IN_SEASON)
    cid = _card(padres_db, _pitcher())  # re-render: same identity, status back to new
    log_published_call(padres_db, cid, as_of=_IN_SEASON)
    log_published_call(padres_db, cid, as_of=_IN_SEASON)

    assert len(_predictions(padres_db)) == 1
    assert _runs(padres_db)[-1]["counts"]["predictions_skipped"] == {"already_logged": 1}


def test_a_call_pad_daily_already_logged_is_not_duplicated(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    angle = _pitcher()
    log_predictions(padres_db, [angle], 2026, as_of=_IN_SEASON)
    cid = _card(padres_db, angle)

    log_published_call(padres_db, cid, as_of=_IN_SEASON)

    assert len(_predictions(padres_db)) == 1


def test_a_story_that_is_not_a_luck_claim_logs_nothing_and_says_so(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    cid = _card(padres_db, _pitcher(key="manager_case"))

    log_published_call(padres_db, cid, as_of=_IN_SEASON)

    assert _predictions(padres_db) == []
    (run,) = _runs(padres_db)
    assert run["counts"]["predictions_logged"] == 0
    assert run["counts"]["predictions_skipped"] == {"not_a_luck_claim": 1}


def test_a_card_rendered_before_its_facts_were_kept_says_so(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    cid = _card(padres_db, _pitcher())
    padres_db.execute("UPDATE board_cards SET call_json = NULL")

    log_published_call(padres_db, cid, as_of=_IN_SEASON)

    assert _predictions(padres_db) == []
    assert _runs(padres_db)[0]["counts"]["predictions_skipped"] == {"no_call_facts": 1}


def test_a_finished_season_logs_nothing_and_says_so(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    padres_db.execute("CREATE TABLE standings (season INT, team_id INT, wins INT, losses INT)")
    padres_db.execute("INSERT INTO standings VALUES (2026, 135, 91, 71)")
    for n in range(162):
        padres_db.execute(
            "INSERT INTO game_box (game_pk, game_date) VALUES (?, ?)",
            [n, date(2026, 9, 27) - timedelta(days=n % 160)],
        )
    cid = _card(padres_db, _pitcher())

    log_published_call(padres_db, cid, as_of=_OFFSEASON)

    assert _predictions(padres_db) == []
    assert _runs(padres_db)[0]["counts"]["predictions_skipped"] == {"season_over": 1}


def test_a_live_moment_is_not_a_story_and_leaves_no_trace(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    cid = _card(padres_db, _pitcher(), kind="live_moment")

    log_published_call(padres_db, cid, as_of=_IN_SEASON)

    assert _predictions(padres_db) == [] and _runs(padres_db) == []


def test_the_boards_approve_button_logs_the_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(predict, "_today", date.today)
    db_path = tmp_path / "padres.db"
    conn = duckdb.connect(str(db_path))
    initialize(conn)
    cid = _card(conn, _pitcher())
    clear_card(conn, cid)
    conn.close()
    monkeypatch.setattr(api, "DUCKDB_PATH", db_path)

    resp = TestClient(api.app).post(f"/api/board/cards/{cid}/status", json={"status": "queued"})

    assert resp.status_code == 200
    check = duckdb.connect(str(db_path), read_only=True)
    try:
        assert len(_predictions(check)) == 1
    finally:
        check.close()
