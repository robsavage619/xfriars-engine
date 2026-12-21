from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

import duckdb
import pytest

from padres_analytics.storage.schemas import initialize
from padres_analytics.study import forecast_rehearsal as fr
from padres_analytics.study import questions as qs

NOW = datetime(2027, 6, 9, 9, 0)  # a Wednesday
POWER = {"effect_bar": 1.0}


def rehearsed(db, qid: str, detectable: float = 0.8, at: datetime = NOW) -> str:
    arm = {"detectable_effect_points": detectable, "pa_weighted_detectable_effect_points": 1.0}
    report = {"summary": {"vs_actual": arm}, "seasons_refused": {}, "credit": "raw",
              "seasons_requested": [2016], "plan_sha256": "abc"}  # fmt: skip
    return fr.record(db, qid, report, at)


@pytest.fixture
def db(tmp_path: Path) -> duckdb.DuckDBPyConnection:
    conn = duckdb.connect(str(tmp_path / "p.db"))
    initialize(conn)
    return conn


def fields(tag: str = "a", **extra):
    base = {
        "decision": f"extend {tag}", "intervention": "extend", "comparison": "wait",
        "population": f"hitters {tag}", "outcome": "WAR", "horizon": "2 years",
        "disconfirming_result": "WAR flat", "simpler_explanation": "age curve",
        "decision_changing_fact": "a medical report",
    }  # fmt: skip
    return {**base, **extra}


def test_same_six_fields_one_id_and_duplicate_refused(db):
    qid = qs.propose(db, fields(), NOW)
    assert qid == qs.question_id(fields(decision="  EXTEND   a "))
    with pytest.raises(qs.QuestionError, match=qid):
        qs.propose(db, fields(decision="Extend A"), NOW)
    qs.alias(db, qid, "should we lock him up?", NOW)
    assert db.execute("SELECT COUNT(*) FROM lab_questions").fetchone()[0] == 1
    assert db.execute("SELECT COUNT(*) FROM lab_question_aliases").fetchone()[0] == 1


@pytest.mark.parametrize("gap", ["disconfirming_result", "simpler_explanation", "horizon"])
def test_missing_required_field_writes_nothing(db, gap):
    with pytest.raises(qs.QuestionError, match=gap):
        qs.propose(db, fields(**{gap: " "}), NOW)
    assert db.execute("SELECT COUNT(*) FROM lab_questions").fetchone()[0] == 0


def test_revisions_append_and_moves_are_checked(db):
    qid = qs.propose(db, fields(), NOW)
    assert qs.revise(db, qid, {"state": "exploratory", "owner": "rob"}, NOW) == 2
    with pytest.raises(qs.QuestionError, match="cannot move"):
        qs.revise(db, qid, {"state": "supported", "lesson": "x"}, NOW)
    with pytest.raises(qs.QuestionError, match="registered_design"):
        qs.revise(db, qid, {"state": "registered"}, NOW)
    rehearsed(db, qid)
    qs.revise(
        db, qid, {"state": "registered", "registered_design": "endpoint WAR, n=200", **POWER}, NOW
    )
    rows = db.execute(
        "SELECT revision, state, owner FROM lab_questions ORDER BY revision"
    ).fetchall()
    assert rows == [(1, "proposed", None), (2, "exploratory", "rob"), (3, "registered", "rob")]
    with pytest.raises(qs.QuestionError, match="identity"):
        qs.revise(db, qid, {"horizon": "5 years"}, NOW)


def test_registering_refuses_a_design_that_cannot_see_its_bar(db):
    qid = qs.propose(db, fields(), NOW)
    qs.revise(db, qid, {"state": "exploratory"}, NOW)
    design = {"state": "registered", "registered_design": "six-event wOBA", "effect_bar": 1.0}
    with pytest.raises(qs.QuestionError, match="needs a stored rehearsal"):
        qs.revise(db, qid, design, NOW)
    rehearsed(db, qid, 1.075)
    with pytest.raises(
        qs.QuestionError, match=r"detectable effect 1\.075 is worse than the bar 1\.0"
    ):
        qs.revise(db, qid, design, NOW)
    assert qs.revise(db, qid, {"owner": "rob"}, NOW) == 3  # exploratory keeps it
    assert (qs.latest(db, qid) or {})["state"] == "exploratory"
    rehearsed(db, qid, 0.8, NOW + timedelta(hours=1))  # a later, stronger design replaces it
    assert qs.revise(db, qid, design, NOW) == 4


def test_a_typed_detectable_effect_is_not_a_field(db):
    qid = qs.propose(db, fields(), NOW)
    with pytest.raises(qs.QuestionError, match="unknown fields"):
        qs.revise(db, qid, {"detectable_effect": 0.1}, NOW)


def test_applying_the_same_revision_twice_writes_one(db):
    qid = qs.propose(db, fields(), NOW)
    qs.revise(db, qid, {"state": "exploratory"}, NOW)
    rehearsed(db, qid)
    change = {
        "state": "registered", "registered_design": "six-event wOBA", "as_of": "2026-12-18",
        "est_cost": 0.0, "is_long": False, "evidence_ids": ["e1"], **POWER,
    }  # fmt: skip
    assert qs.revise(db, qid, change, NOW) == 3
    with pytest.raises(qs.QuestionError, match=f"{qid} revision 3 already has these values"):
        qs.revise(db, qid, dict(change), NOW)
    assert db.execute("SELECT max(revision), count(*) FROM lab_questions").fetchone() == (3, 3)
    assert qs.revise(db, qid, {**change, "owner": "rob"}, NOW) == 4


def test_closing_needs_a_lesson_and_blocked_needs_a_reason_and_no_verdict(db):
    qid = qs.propose(db, fields(), NOW)
    qs.revise(db, qid, {"state": "exploratory"}, NOW)
    with pytest.raises(qs.QuestionError, match="lesson"):
        qs.revise(db, qid, {"state": "retired"}, NOW)
    with pytest.raises(qs.QuestionError, match="blocked_reason"):
        qs.revise(db, qid, {"state": "blocked"}, NOW)
    with pytest.raises(qs.QuestionError, match="collection task"):
        qs.revise(db, qid, {"state": "blocked", "blocked_reason": "no data", "verdict": "no"}, NOW)
    qs.revise(db, qid, {"state": "retired", "lesson": "age curve explains it"}, NOW)
    with pytest.raises(qs.QuestionError, match="new evidence"):
        qs.revise(db, qid, {"state": "exploratory"}, NOW)
    qs.revise(db, qid, {"state": "exploratory", "evidence_ids": ["e1"]}, NOW)


def test_search_by_player_club_and_mechanism(db):
    a = qs.propose(db, fields("a", player_ids=[1, 2], club_ids=[135], mechanisms=["velo"]), NOW)
    qs.propose(db, fields("b", player_ids=[3], club_ids=[119], mechanisms=["spin"]), NOW)
    assert [r["question_id"] for r in qs.search(db, player_id=2)] == [a]
    assert [r["question_id"] for r in qs.search(db, club_id=135, mechanism="velo")] == [a]
    assert qs.search(db, player_id=2, club_id=119) == []


def _live(db, tag, **extra):
    base = {"est_cost": 1.0, "est_days": 0, "kind": "novel"}
    qid = qs.propose(db, fields(tag, **{**base, **extra}), NOW)
    qs.revise(db, qid, {"state": "exploratory"}, NOW)
    return qid


def test_queue_exclusions_are_logged(db):
    ok = _live(db, "ok")
    exp = _live(db, "exp", expires_on=date(2027, 6, 1))
    pro = _live(db, "pro", prohibited_source=True)
    unb = _live(db, "unb", est_cost=None)
    late = _live(db, "late", decision_by=NOW + timedelta(days=1), est_days=3)
    out = qs.queue(db, NOW)
    why = {e["question_id"]: e["reason"] for e in out["excluded"]}
    assert why == {exp: "expired", pro: "prohibited_source", unb: "unbounded_cost",
                   late: "cannot_finish"}  # fmt: skip
    assert [t["question_id"] for t in out["taken"]] == [ok]
    assert db.execute("SELECT COUNT(*) FROM lab_queue_log").fetchone()[0] == 5


def test_queue_order_and_determinism(db):
    nov = _live(db, "nov", decision_by=NOW + timedelta(days=30))
    rep = _live(db, "rep", kind="replication", revisit_on=date(2027, 6, 1))
    imm = _live(db, "imm", kind="rehearsal", reversal_plausible=True,
                decision_by=NOW + timedelta(hours=48))  # fmt: skip
    cheap = _live(db, "cheap", est_cost=0.5, decision_by=NOW + timedelta(days=30))
    out = qs.queue(db, NOW, slots=10)
    first = [t["question_id"] for t in out["taken"]]
    assert first == [imm, rep, cheap, nov]
    again = [t["question_id"] for t in qs.queue(db, NOW, slots=10)["taken"]]
    assert again == first
    small = qs.queue(db, NOW, slots=1)
    assert [w["question_id"] for w in small["waited"]] == [rep, cheap, nov]


def test_deep_slot_preempted_once_then_taken_and_only_once_a_week(db):
    long_ = _live(db, "long", is_long=True)
    imm = _live(db, "imm", kind="rehearsal", reversal_plausible=True,
                decision_by=NOW + timedelta(hours=40))  # fmt: skip
    day1 = qs.queue(db, NOW)
    assert [t["question_id"] for t in day1["taken"]] == [imm]
    day2 = qs.queue(db, NOW + timedelta(days=1))
    assert sorted((t["question_id"], t["reason"]) for t in day2["taken"]) == sorted(
        [(long_, "deep"), (imm, "short")]
    )
    day3 = qs.queue(db, NOW + timedelta(days=2))
    assert long_ in [w["question_id"] for w in day3["waited"]]
    rows = db.execute("SELECT reason FROM lab_queue_log WHERE question_id = ?", [long_]).fetchall()
    assert sorted(r[0] for r in rows) == ["deep", "preempted", "waited", "waited"]
