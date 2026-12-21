"""The lead queue (7a), rejection reasons (7c) and draft provenance (7d)."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import duckdb
import pytest
from fastapi.testclient import TestClient

from padres_analytics.app import api
from padres_analytics.app.queue import ranked_queue, ship_rate
from padres_analytics.learn import features as feat
from padres_analytics.learn.run import learn, report

_TODAY = date.today().isoformat()


def _facts(pctl: float = 99.0, player: str = "Tatis") -> str:
    return json.dumps(
        {
            "headline": f"{player} is elite",
            "facts": {"padre_percentile": pctl, "population_size": 200, "player_name": player},
        }
    )


def _cand(
    conn: duckdb.DuckDBPyConnection,
    cid: str,
    *,
    detector: str = "scan",
    status: str = "new",
    facts: str | None = None,
    prov: str | None = None,
    reason: str | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO stat_candidates (candidate_id, detector, subject, as_of, payload_kind,
            facts_json, provenance_json, coverage_window, claim_scope, novelty_score,
            status, reject_reason)
        VALUES (?, ?, 'S', ?, 'dataset', ?, ?, '2015-2026', 'since_2015', 0.5, ?, ?)
        """,
        [
            cid,
            detector,
            _TODAY,
            facts or _facts(),
            prov or json.dumps([{"source_table": "statcast_x", "as_of": "2026-06-20"}]),
            status,
            reason,
        ],
    )


def _draft(conn: duckdb.DuckDBPyConnection, did: str, cid: str, status: str) -> None:
    conn.execute(
        "INSERT INTO tweet_drafts (draft_id, candidate_id, text, status) VALUES (?, ?, 'x', ?)",
        [did, cid, status],
    )


def test_queue_shows_three_scores_on_each_lead(padres_db: duckdb.DuckDBPyConnection) -> None:
    _cand(padres_db, "a", facts=_facts(99.9, "Tatis"))
    _cand(padres_db, "b", facts=_facts(99.0, "Machado"))
    leads = ranked_queue(padres_db)["leads"]
    assert [x["candidate_id"] for x in leads] == ["a", "b"]
    for lead in leads:
        assert {"surprise", "relevance", "reliability"} <= lead["scores"].keys()
    assert leads[0]["scores"]["surprise"] > leads[1]["scores"]["surprise"]


def test_a_rejected_claim_does_not_return_under_a_new_id(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    _cand(padres_db, "old", status="rejected", reason="boring")
    _cand(padres_db, "rerun")
    q = ranked_queue(padres_db)
    assert q["leads"] == [] and q["settled_held_out"] == 1


def test_a_shipped_claim_stays_out_and_ship_rate_counts_it(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    _cand(padres_db, "shipped")
    _draft(padres_db, "d1", "shipped", "posted")
    _cand(padres_db, "again", facts=_facts())
    _cand(padres_db, "other", facts=_facts(99.0, "Machado"))
    q = ranked_queue(padres_db)
    assert [x["candidate_id"] for x in q["leads"]] == ["other"]
    rate = ship_rate(padres_db)
    assert (rate["shipped"], rate["queued"]) == (1, 3)


def _seed_history(conn: duckdb.DuckDBPyConnection, reason: str) -> None:
    for i in range(6):
        _cand(
            conn,
            f"rej{i}",
            detector="scan",
            status="rejected",
            reason=reason,
            facts=_facts(90.0 + i, f"P{i}"),
        )
        _cand(conn, f"ok{i}", detector="other", facts=_facts(90.0 + i, f"Q{i}"))
        _draft(conn, f"d{i}", f"ok{i}", "posted")
    _cand(conn, "open", detector="scan", facts=_facts(99.0, "Open"))


def _prior_for_open(conn: duckdb.DuckDBPyConnection) -> float:
    learn(conn)
    lead = next(x for x in ranked_queue(conn)["leads"] if x["candidate_id"] == "open")
    return lead["scores"]["editorial_prior"]


def test_a_taste_reason_lowers_the_next_ranking(padres_db: duckdb.DuckDBPyConnection) -> None:
    _seed_history(padres_db, "boring")
    assert _prior_for_open(padres_db) < 1.0


def test_a_data_reason_teaches_the_ranking_nothing(padres_db: duckdb.DuckDBPyConnection) -> None:
    _seed_history(padres_db, "bad_data")
    assert _prior_for_open(padres_db) == 1.0


def test_learn_report_lists_reasons(padres_db: duckdb.DuckDBPyConnection) -> None:
    _seed_history(padres_db, "boring")
    assert feat.reject_reason_counts(padres_db) == {"boring": 6}
    assert "boring" in report(learn(padres_db, dry_run=True))


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    from padres_analytics.storage.schemas import initialize

    db_path = tmp_path / "padres.db"
    conn = duckdb.connect(str(db_path))
    initialize(conn)
    _cand(conn, "c1")
    _cand(conn, "nosrc", prov="[]")
    _cand(conn, "bare")
    _draft(conn, "d1", "c1", "verified")
    _draft(conn, "d2", "nosrc", "verified")
    conn.close()
    monkeypatch.setattr(api, "DUCKDB_PATH", db_path)
    return TestClient(api.app)


def test_reject_records_the_reason(client: TestClient) -> None:
    assert client.post("/api/candidates/bare/reject", json={"reason": "boring"}).status_code == 200
    assert client.post("/api/drafts/d2/reject", json={"reason": "bad_data"}).status_code == 200
    conn = duckdb.connect(str(api.DUCKDB_PATH))
    assert conn.execute(
        "SELECT reject_reason FROM stat_candidates WHERE candidate_id='bare'"
    ).fetchone() == ("boring",)
    assert conn.execute(
        "SELECT reject_reason FROM tweet_drafts WHERE draft_id='d2'"
    ).fetchone() == ("bad_data",)


def test_unknown_reason_is_refused(client: TestClient) -> None:
    assert client.post("/api/candidates/c1/reject", json={"reason": "meh"}).status_code == 422


def test_drafts_show_sources_and_through_date(client: TestClient) -> None:
    d = {x["draft_id"]: x for x in client.get("/api/drafts?status=verified").json()}
    assert d["d1"]["sources"] == ["statcast_x"] and d["d1"]["through"] == "2026-06-20"
    assert d["d2"]["sources"] == []


def test_a_draft_with_no_source_cannot_be_approved(client: TestClient) -> None:
    r = client.post("/api/drafts/d2/approve")
    assert r.status_code == 422 and "No data source" in r.json()["detail"]


def test_queue_endpoint(client: TestClient) -> None:
    body = client.get("/api/queue").json()
    assert body["leads"] and "ship_rate" in body


def test_a_candidate_cannot_be_rejected_without_a_reason(client: TestClient) -> None:
    """Twenty-five rejected cards carry no reason; the writer is what lets that happen."""
    assert client.post("/api/candidates/bare/reject").status_code == 422
    assert client.post("/api/candidates/bare/reject", json={}).status_code == 422
    assert client.post("/api/candidates/bare/reject", json={"reason": ""}).status_code == 422
    conn = duckdb.connect(str(api.DUCKDB_PATH))
    assert conn.execute(
        "SELECT status, reject_reason FROM stat_candidates WHERE candidate_id='bare'"
    ).fetchone() == ("new", None)
