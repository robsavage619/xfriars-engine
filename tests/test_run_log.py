"""Every emit() call and every daily briefing leaves an ingest_runs row."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from padres_analytics import daily
from padres_analytics.detect.base import emit
from padres_analytics.detect.candidates import RarityEvidence, StatCandidate, make_candidate_id

if TYPE_CHECKING:
    import duckdb

FUNDED_TAIL = 1e-9
UNFUNDED_TAIL = 1e-3


def _card(
    headline: str,
    *,
    tail: float | None = FUNDED_TAIL,
    detector: str = "career_chase",
    subject: str = "SDP|career_hr|592518|2026",
    hint: str = "poster",
    figures: dict | None = None,
) -> StatCandidate:
    facts = {
        "headline": headline,
        "card_hint": hint,
        "facts": figures if figures is not None else {"career_hr": 224},
    }
    return StatCandidate(
        candidate_id=make_candidate_id(detector, f"{subject}|1969-2026", facts),
        detector=detector,
        subject=subject,
        as_of=date(2026, 12, 11),
        category="career",
        payload_kind="dataset",
        facts_json=facts,
        provenance_json=[],
        coverage_window="1969-2026",
        claim_scope="since 2010",
        novelty_score=0.0,
        rarity_evidence=(
            None
            if tail is None
            else RarityEvidence(kind="extremeness", tail_p=tail, search_space=1, tested=True)
        ),
    )


def _runs(conn: duckdb.DuckDBPyConnection, prefix: str = "detect/") -> list[dict]:
    cur = conn.execute(
        "SELECT source, complete, rows_written, counts_json, checks_json, coverage_through "
        "FROM ingest_runs WHERE source LIKE ? ORDER BY started_at",
        [f"{prefix}%"],
    )
    names = [d[0] for d in cur.description]
    return [dict(zip(names, r, strict=True)) for r in cur.fetchall()]


def test_emit_records_one_run_with_the_gate_counts(padres_db: duckdb.DuckDBPyConnection) -> None:
    cands = [
        _card("strong", figures={"career_hr": 224}),
        _card("weak", tail=UNFUNDED_TAIL, subject="SDP|career_sb|665487|2026"),
    ]
    assert emit(padres_db, cands, battery_size=40) == 2

    (run,) = _runs(padres_db)
    assert run["source"] == "detect/career_chase"
    assert run["complete"] is True and run["rows_written"] == 2
    counts = json.loads(run["counts_json"])
    assert counts["received"] == 2 and counts["inserted"] == 2
    assert counts["charged"] == 2 and counts["budget_refused"] == 1
    assert counts["battery_size"] == 40
    assert counts["detectors"] == {"career_chase": 2}
    assert json.loads(run["checks_json"])["budget_available"]["ok"] is True
    assert str(run["coverage_through"]) == "2026-12-11"


def test_an_empty_run_is_still_a_run(padres_db: duckdb.DuckDBPyConnection) -> None:
    """A detector that found nothing is the datum a yield audit needs."""
    assert emit(padres_db, [], detector="weakness") == 0

    (run,) = _runs(padres_db)
    assert run["source"] == "detect/weakness" and run["complete"] is True
    assert json.loads(run["counts_json"])["received"] == 0


def test_caller_gate_counts_ride_in_the_record(padres_db: duckdb.DuckDBPyConnection) -> None:
    gates = {"hits": 900, "above_rarity_floor": 40, "after_fdr": 12, "after_dedup": 9}
    emit(padres_db, [], detector="scan", gates=gates)

    (run,) = _runs(padres_db)
    assert json.loads(run["counts_json"])["gates"] == gates


def test_budget_unavailable_is_recorded_and_flagged(
    padres_db: duckdb.DuckDBPyConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_a: object, **_k: object) -> None:
        raise RuntimeError("ledger table missing")

    monkeypatch.setattr("padres_analytics.detect.investing.load_account", broken)

    assert emit(padres_db, [_card("strong")]) == 1  # the claim is still written

    (run,) = _runs(padres_db)
    check = json.loads(run["checks_json"])["budget_available"]
    assert check["ok"] is False and "ledger table missing" in check["detail"]
    counts = json.loads(run["counts_json"])
    assert counts["charged"] == 0 and counts["budget"] == "unavailable"


def test_a_failed_emit_leaves_an_incomplete_run(
    padres_db: duckdb.DuckDBPyConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_a: object, **_k: object) -> None:
        raise ValueError("scorer exploded")

    monkeypatch.setattr("padres_analytics.detect.interest.score_candidate", boom)
    with pytest.raises(ValueError, match="scorer exploded"):
        emit(padres_db, [_card("strong")])

    (run,) = _runs(padres_db)
    assert run["complete"] is False


def test_daily_briefing_records_a_run(
    padres_db: duckdb.DuckDBPyConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    quiet = daily.Briefing(None, None, None, None, 3, {"won": 1, "lost": 2}, {}, [], ["quiet"])
    monkeypatch.setattr(daily, "_briefing", lambda *_a, **_k: quiet)

    daily.run_briefing(padres_db, 2026, as_of=date(2026, 12, 20), out_dir=Path("/tmp"))

    (run,) = _runs(padres_db, "daily/")
    assert run["source"] == "daily/briefing" and run["complete"] is True
    counts = json.loads(run["counts_json"])
    assert counts["predictions_logged"] == 3 and counts["predictions_graded"] == 3
    assert counts["story_queued"] is False


def test_a_crashed_briefing_leaves_an_incomplete_run(
    padres_db: duckdb.DuckDBPyConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_a: object, **_k: object) -> None:
        raise RuntimeError("discover failed")

    monkeypatch.setattr(daily, "_briefing", boom)
    with pytest.raises(RuntimeError, match="discover failed"):
        daily.run_briefing(padres_db, 2026, as_of=date(2026, 12, 20), out_dir=Path("/tmp"))

    (run,) = _runs(padres_db, "daily/")
    assert run["complete"] is False


def _statuses(conn: duckdb.DuckDBPyConnection) -> list[tuple[str, str]]:
    return conn.execute(
        "SELECT facts_json->>'headline', status FROM stat_candidates ORDER BY ingested_at, 1"
    ).fetchall()


def test_same_figures_with_new_presentation_are_one_card(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """Two ids, one claim: only the card hint differed, and both reached the Board."""
    assert emit(padres_db, [_card("224 HR", hint="poster")]) == 1
    assert emit(padres_db, [_card("224 HR", hint="breakaway")]) == 0

    assert _statuses(padres_db) == [("224 HR", "new")]
    counts = json.loads(_runs(padres_db)[-1]["counts_json"])
    assert counts["duplicate_claim"] == 1 and counts["charged"] == 0


def test_a_drafted_card_still_absorbs_its_restatement(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    first = _card("224 HR", hint="poster")
    emit(padres_db, [first])
    padres_db.execute(
        "INSERT INTO tweet_drafts (draft_id, candidate_id, draft_kind, text, status) "
        "VALUES ('d1', ?, 'feed', 'x', 'verified')",
        [first.candidate_id],
    )
    assert emit(padres_db, [_card("224 HR", hint="breakaway")]) == 0
    assert _statuses(padres_db) == [("224 HR", "new")]


def test_changed_figures_are_not_collapsed(padres_db: duckdb.DuckDBPyConnection) -> None:
    emit(padres_db, [_card("224 HR", figures={"career_hr": 224})])
    assert emit(padres_db, [_card("225 HR", figures={"career_hr": 225})]) == 1
    assert _statuses(padres_db) == [("224 HR", "superseded"), ("225 HR", "new")]


def test_scanner_reports_its_gates_even_when_nothing_is_scanned(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    from padres_analytics.detect.scanner import GenericScanner

    scanner = GenericScanner()
    scanner.last_gates = {"hits": 99}  # stale figures from an earlier run must not survive
    assert scanner.run(padres_db, date(2026, 7, 19)) == []
    assert scanner.last_gates == {"hits": 0, "contrasts": 0}


def test_a_missing_run_table_is_logged_and_never_costs_the_claim(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The run record is telemetry. Losing it must be loud, but it must not lose the card."""
    import duckdb as _duckdb

    conn = _duckdb.connect()
    conn.execute(
        """
        CREATE TABLE stat_candidates (
            candidate_id VARCHAR, detector VARCHAR, subject VARCHAR, as_of DATE,
            category VARCHAR, payload_kind VARCHAR, facts_json VARCHAR,
            provenance_json VARCHAR, coverage_window VARCHAR, claim_scope VARCHAR,
            novelty_score DOUBLE, novelty_components VARCHAR, status VARCHAR DEFAULT 'new',
            ingested_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    with caplog.at_level("ERROR", logger="padres_analytics.detect.base"):
        assert emit(conn, [_card("224 HR")]) == 1

    assert "no run record" in caplog.text and "ingest_runs" in caplog.text
