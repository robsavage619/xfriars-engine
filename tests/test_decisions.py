from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import duckdb
import pytest

from padres_analytics.storage.schemas import initialize
from padres_analytics.study import decisions as dc
from padres_analytics.study import questions as qs

T0 = datetime(2027, 6, 1, 9, 0)
FORECAST_KEYS = dc.FORECAST_KEYS


@pytest.fixture
def db(tmp_path: Path) -> duckdb.DuckDBPyConnection:
    conn = duckdb.connect(str(tmp_path / "p.db"))
    initialize(conn)
    conn.execute(
        "INSERT INTO evidence_manifest (evidence_id, sha256, known_at, through, valid_until, "
        "status) VALUES ('e1', 'aaa', '2027-05-31T00:00:00', '2027-05-30T00:00:00', "
        "'2027-12-31T00:00:00', 'ok')"
    )
    qs.propose(conn, {
        "decision": "d", "intervention": "i", "comparison": "c", "population": "p",
        "outcome": "o", "horizon": "h", "disconfirming_result": "x",
        "simpler_explanation": "y", "decision_changing_fact": "z",
    }, T0)  # fmt: skip
    return conn


def current(db, did):
    row = dc.latest(db, did)
    assert row is not None
    return row


def qid(db):
    return db.execute("SELECT question_id FROM lab_questions").fetchone()[0]


def cutoff(db, **extra):
    return {
        "owner": "rob", "question_id": qid(db), "cutoff_at": "2027-06-01T08:00:00",
        "action_deadline": "2027-07-31", "resource_constraints": "40-man full",
        "feasible_alternatives": ["hold", "extend"], "status_quo": "hold",
        "excluded_candidates": [{"id": "trade", "reason": "no consent"}],
        "evidence_ids": ["e1"], **extra,
    }  # fmt: skip


def entry(**extra):
    return {
        **dict.fromkeys(FORECAST_KEYS, "x"),
        "transaction_status": "possible", "price": {"status": "priced", "low": 4, "high": 6},
        "expected_value": 2.0, **extra,
    }  # fmt: skip


def forecast(**extend):
    hold = entry(price={"status": "free"}, expected_value=1.0)
    return {"hold": hold, "extend": entry(**extend)}


def verdict(**extra):
    return {
        "independent_assessment": "agree", "material_disagreement": "none",
        "disconfirming_observation": "WAR flat", "recommendation": "extend", "max_price": 5,
        "expires_at": "2027-07-01T00:00:00", "reconsider_trigger": "injury",
        "frozen_scoring_rule": "MAE v1", "due_date": "2027-12-01", **extra,
    }  # fmt: skip


def resolution(**extra):
    return {
        "scoring_rule": "MAE v1", "outcome_coverage": "full", "observed_results": "3 WAR",
        "baseline_comparison": "beat", "error_diagnosis": "none", "next_test": "repeat", **extra,
    }  # fmt: skip


def test_same_call_twice_is_one_decision_and_rows_chain(db):
    a = dc.open_decision(db, cutoff(db), T0)
    b = dc.open_decision(db, cutoff(db), T0)
    assert a["decision_id"] == b["decision_id"] and b["duplicate"] and not a["duplicate"]
    did = a["decision_id"]
    dc.add_section(db, did, "forecast", forecast(), T0)
    rows = dc.show(db, did)
    assert [r["revision"] for r in rows] == [1, 2]
    assert rows[1]["previous_digest"] == rows[0]["digest"]


@pytest.mark.parametrize(
    "bad",
    [
        {"owner": ""},
        {"status_quo": "wait"},
        {"feasible_alternatives": ["hold"]},
        {"excluded_candidates": [{"id": "t", "reason": ""}]},
        {"evidence_ids": ["nope"]},
        {"question_id": "ghost"},
    ],
)
def test_cutoff_rules_refuse_and_write_nothing(db, bad):
    with pytest.raises(dc.DecisionError):
        dc.open_decision(db, cutoff(db, **bad), T0)
    assert db.execute("SELECT COUNT(*) FROM lab_decisions").fetchone()[0] == 0


def test_evidence_known_after_cutoff_is_refused(db):
    with pytest.raises(dc.DecisionError, match="after the cutoff"):
        dc.open_decision(db, cutoff(db, cutoff_at="2027-05-30T00:00:00"), T0)


def test_forecast_must_cover_every_alternative_and_sections_need_predecessors(db):
    did = dc.open_decision(db, cutoff(db), T0)["decision_id"]
    with pytest.raises(dc.DecisionError, match="needs a forecast"):
        dc.add_section(db, did, "verdict", verdict(), T0)
    half = {"hold": entry()}
    with pytest.raises(dc.DecisionError, match="skips"):
        dc.add_section(db, did, "forecast", half, T0)
    dc.add_section(db, did, "forecast", forecast(), T0)
    with pytest.raises(dc.DecisionError, match="alternative or abstain"):
        dc.add_section(db, did, "verdict", verdict(recommendation="trade"), T0)


def test_resolution_uses_the_frozen_rule_and_waits_for_the_due_date(db):
    did = dc.open_decision(db, cutoff(db), T0)["decision_id"]
    dc.add_section(db, did, "forecast", forecast(), T0)
    dc.add_section(db, did, "verdict", verdict(), T0)
    with pytest.raises(dc.DecisionError, match="due date"):
        dc.add_section(db, did, "resolution", resolution(), datetime(2027, 8, 1))
    with pytest.raises(dc.DecisionError, match="frozen"):
        dc.add_section(
            db, did, "resolution", resolution(scoring_rule="RMSE"), datetime(2027, 12, 2)
        )
    dc.add_section(db, did, "resolution", resolution(), datetime(2027, 12, 2))
    assert current(db, did)["status"] == "resolved"
    with pytest.raises(dc.DecisionError, match="not invalidated"):
        dc.invalidate(db, did, "correction", "x", T0)


def test_same_inputs_keep_one_record(db):
    did = dc.open_decision(db, cutoff(db), T0)["decision_id"]
    first = dc.add_section(db, did, "forecast", forecast(), T0)
    again = dc.add_section(db, did, "forecast", forecast(), T0)
    assert again["duplicate"] and again["revision"] == first["revision"]
    assert len(dc.show(db, did)) == 2


def test_invalidate_preserves_the_original_call_and_check_reads_only(db):
    did = dc.open_decision(db, cutoff(db), T0)["decision_id"]
    dc.add_section(db, did, "forecast", forecast(), T0)
    dc.add_section(db, did, "verdict", verdict(), T0)
    before = db.execute("SELECT COUNT(*) FROM lab_decisions").fetchone()[0]
    assert dc.check(db, datetime(2027, 6, 15)) == []
    assert dc.check(db, datetime(2027, 7, 2))[0]["reasons"] == ["EXPIRED"]
    db.execute(
        "INSERT INTO evidence_manifest (evidence_id, sha256, known_at, through, valid_until, "
        "status) VALUES ('e1', 'bbb', '2027-06-10T00:00:00', '2027-06-09T00:00:00', "
        "'2027-12-31T00:00:00', 'ok')"
    )
    assert dc.check(db, datetime(2027, 6, 15))[0]["reasons"] == ["EVIDENCE_CORRECTED/e1"]
    assert db.execute("SELECT COUNT(*) FROM lab_decisions").fetchone()[0] == before
    with pytest.raises(dc.DecisionError):
        dc.invalidate(db, did, "weather", "x", T0)
    dc.invalidate(db, did, "correction", "e1 restated", T0)
    rows = db.execute(
        "SELECT status, verdict FROM lab_decisions WHERE decision_id = ? ORDER BY revision", [did]
    ).fetchall()
    assert [r[0] for r in rows] == ["open", "forecast", "verdict", "invalidated"]
    assert json.loads(rows[2][1]) == json.loads(rows[3][1])
    dc.add_section(db, did, "forecast", forecast(), datetime(2027, 6, 16))
    assert dc.check(db, datetime(2027, 6, 17)) == []
    new = current(db, did)
    assert new["status"] == "forecast" and new["verdict"] is None


def test_links_validate_kind_and_dossier(db):
    did = dc.open_decision(db, cutoff(db), T0)["decision_id"]
    dc.link(db, did, "article", "site/2027-06-extension", T0)
    dc.link(db, did, "article", "site/2027-06-extension", T0)
    with pytest.raises(dc.DecisionError, match="kind"):
        dc.link(db, did, "tweet", "x", T0)
    with pytest.raises(dc.DecisionError, match="unknown study"):
        dc.link(db, did, "dossier", "nope", T0)
    assert db.execute("SELECT COUNT(*) FROM lab_decision_links").fetchone()[0] == 1


@pytest.mark.parametrize(
    ("extend", "call", "why"),
    [
        ({"transaction_status": "blocked"}, {}, "blocked"),
        ({"transaction_status": "unknown"}, {}, "unknown"),
        ({"price": {"status": "unpriced"}}, {}, "no price"),
        ({}, {"max_price": 999}, "contradiction_reason.*outside"),
        ({}, {"max_price": "unknown"}, "number"),
        ({}, {"max_price": float("nan")}, "number"),
        ({}, {"max_price": None}, "needs a max_price"),
        ({"expected_value": 0.5}, {}, "contradiction_reason.*hold worth more"),
        ({"expected_value": None}, {}, "contradiction_reason.*no value"),
        ({"expected_value": 0.5}, {"contradiction_reason": "  "}, "contradiction_reason"),
    ],
)
def test_a_verdict_cannot_act_against_its_own_forecast(db, extend, call, why):
    did = dc.open_decision(db, cutoff(db), T0)["decision_id"]
    dc.add_section(db, did, "forecast", forecast(**extend), T0)
    with pytest.raises(dc.DecisionError, match=why):
        dc.add_section(db, did, "verdict", verdict(**call), T0)
    assert current(db, did)["status"] == "forecast"


def test_a_blocked_status_quo_and_an_unopposed_loss_are_refused(db):
    did = dc.open_decision(db, cutoff(db), T0)["decision_id"]
    told = forecast(expected_value=-3.0)
    told["hold"]["expected_value"] = None
    dc.add_section(db, did, "forecast", told, T0)
    with pytest.raises(dc.DecisionError, match="losing value"):
        dc.add_section(db, did, "verdict", verdict(), T0)
    told["hold"]["transaction_status"] = "blocked"
    dc.add_section(db, did, "forecast", told, T0)
    with pytest.raises(dc.DecisionError, match="hold as blocked"):
        dc.add_section(db, did, "verdict", verdict(recommendation="hold", max_price=None), T0)


@pytest.mark.parametrize(
    ("extend", "call"),
    [
        ({"transaction_status": "blocked"}, {"recommendation": "abstain", "max_price": None}),
        ({"price": {"status": "unpriced"}}, {"recommendation": "hold", "max_price": None}),
        ({}, {}),
        ({"expected_value": 0.5}, {"contradiction_reason": "hold leaves the 40-man short"}),
    ],
)
def test_a_verdict_the_forecast_allows_is_kept(db, extend, call):
    did = dc.open_decision(db, cutoff(db), T0)["decision_id"]
    dc.add_section(db, did, "forecast", forecast(**extend), T0)
    dc.add_section(db, did, "verdict", verdict(**call), T0)
    assert current(db, did)["status"] == "verdict"


@pytest.mark.parametrize(
    "bad",
    [
        {"transaction_status": "maybe"},
        {"price": "5 to 7"},
        {"price": {"status": "priced", "low": 9, "high": 2}},
        {"expected_value": "good"},
    ],
)
def test_a_forecast_must_say_what_can_be_done_and_at_what_price(db, bad):
    did = dc.open_decision(db, cutoff(db), T0)["decision_id"]
    with pytest.raises(dc.DecisionError):
        dc.add_section(db, did, "forecast", forecast(**bad), T0)
