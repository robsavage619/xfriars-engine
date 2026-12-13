from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb
import pytest
from typer.testing import CliRunner

from padres_analytics.cli import app
from padres_analytics.learn import lab
from padres_analytics.study import registry, review

EXAMPLE = Path(__file__).parents[1] / "openspec/changes/lab-decision-replay/example.json"
EARLY = datetime(2026, 6, 1, 17, tzinfo=UTC)
TODAY = datetime.now(UTC).date()
PASS = [{"name": n, "status": "pass", "note": "ok"} for n in review.CHECKS]


@pytest.fixture
def db(padres_db):
    registry.register(padres_db, EXAMPLE.read_text(), now=EARLY)
    return padres_db


def exam(n=1):
    keys = {f"p{i}": f"block{i}" for i in range(100)}
    values: list[tuple[lab.Role, float]] = [
        ("simple", 0.0),
        ("incumbent", 0.0),
        ("candidate", 1.0),
        ("no_memory", 0.0),
        ("no_agents", 0.0),
    ]
    return lab.Exam(
        kind="exam",
        id=f"x{n}",
        area="forecast",
        domain="pitching",
        investigator="analyst",
        cutoff=TODAY,
        starts=TODAY + timedelta(days=n),
        ends=TODAY + timedelta(days=n),
        snapshot="1" * 64,
        protocol="a" * 64,
        question="Who improves?",
        metric="brier",
        minimum_gain=0.01,
        blocks=keys,
        arms={
            role: lab.Arm(version=role, usd=0, predictions=dict.fromkeys(keys, value))
            for role, value in values
        },
    )


@pytest.fixture
def exam_db(padres_db):
    lab.record(padres_db, exam())
    return padres_db


def assessment(conn, kind="decision", target="synthetic-series", **over):
    packet, digest, _ = review.blinded_packet(conn, kind, target)
    body = {
        "kind": "assessment",
        "id": target,
        "target_kind": kind,
        "revision": 1,
        "target_digest": digest,
        "packet_sha256": review.packet_sha(packet),
        "reviewer": "methodologist",
        "verdict": "approve",
        "checks": PASS,
        "reasons": [],
        "previous": None,
    }
    body.update(over)
    return json.dumps(body)


def test_blinded_decision_packet_omits_the_argument(db):
    packet, digest, owner = review.blinded_packet(db, "decision", "synthetic-series")
    text = json.dumps(packet)
    for hidden in ("disposition", "selected", "reasons", "comparisons", "studies", "input_sha256"):
        assert hidden not in packet and f'"{hidden}"' not in text
    assert all(set(o) == {"id", "eligibility", "outcomes"} for o in packet["options"])
    assert owner is None
    again = review.blinded_packet(db, "decision", "synthetic-series")
    assert review.packet_sha(again[0]) == review.packet_sha(packet) and again[1] == digest


def test_blinded_exam_packet_hides_roles_and_investigator(exam_db):
    packet, _, owner = review.blinded_packet(exam_db, "exam", "x1")
    text = json.dumps(packet)
    assert owner == "analyst" and "analyst" not in text and "candidate" not in text
    assert "Who improves" not in text
    assert [a["label"] for a in packet["arms"]] == sorted(a["label"] for a in packet["arms"])


def test_assessment_rules_and_lineage(db):
    with pytest.raises(review.ReviewError, match="PACKET_MISMATCH"):
        review.assess(db, assessment(db, packet_sha256="b" * 64))
    with pytest.raises(review.ReviewError, match="CHECKS_INCOMPLETE"):
        review.assess(db, assessment(db, checks=PASS[:2] + PASS[3:]))
    weak = [dict(c, status="not_run") if c["name"] == "placebo" else c for c in PASS]
    with pytest.raises(review.ReviewError, match="CHECKS_INCOMPLETE"):
        review.assess(db, assessment(db, checks=weak))
    assert db.execute("SELECT count(*) FROM lab_events WHERE kind='assessment'").fetchone() == (0,)
    revise = review.assess(db, assessment(db, verdict="revise", checks=weak, reasons=["placebo"]))[
        0
    ]
    with pytest.raises(review.ReviewError, match="REASON_REQUIRED"):
        review.assess(db, assessment(db, verdict="reject", previous=revise))
    with pytest.raises(review.ReviewError, match="STALE_REVISION"):
        review.assess(db, assessment(db, previous=None))
    ok = review.assess(db, assessment(db, previous=revise))[0]
    assert review.assess(db, assessment(db, previous=revise))[0] == ok
    assert db.execute("SELECT count(*) FROM lab_events WHERE kind='assessment'").fetchone() == (2,)
    lab.history(db, TODAY)


def test_registry_shows_the_assessment(db):
    assert registry.decisions(db, now=EARLY)[0]["assessment"] == "unassessed"
    review.assess(db, assessment(db))
    row = registry.decisions(db, now=EARLY)[0]
    assert row["assessment"] == "approve" and row["assessed_packet"] and row["current"]


def test_self_review_of_an_exam_is_refused(exam_db):
    with pytest.raises(review.ReviewError, match="SELF_REVIEW"):
        review.assess(exam_db, assessment(exam_db, "exam", "x1", reviewer=" Analyst "))
    _, owner = review.assess(exam_db, assessment(exam_db, "exam", "x1"))
    assert owner == "analyst"


def future(monkeypatch, days=5):
    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + timedelta(days=days)

    monkeypatch.setattr(lab, "datetime", Later)


def outcomes(value=1.0):
    return {f"p{i}": value for i in range(100)}


def test_sealed_outcomes_are_read_once(exam_db, monkeypatch):
    with pytest.raises(review.ReviewError, match="WINDOW_OPEN"):
        review.seal(exam_db, "x1", outcomes())
    future(monkeypatch)
    with pytest.raises(review.ReviewError, match="BLOCKS_MISMATCH"):
        review.seal(exam_db, "x1", {"p0": 1.0})
    with pytest.raises(review.ReviewError, match="NOT_SEALED"):
        review.score(exam_db, "x1", "reviewer", "lesson")
    review.seal(exam_db, "x1", outcomes())
    with pytest.raises(review.ReviewError, match="ALREADY_SEALED"):
        review.seal(exam_db, "x1", outcomes(0.0))
    report = review.score(exam_db, "x1", "reviewer", "check the mechanism")
    assert report["verdict"] == "improved"
    with pytest.raises(review.ReviewError, match="ALREADY_SCORED") as caught:
        review.score(exam_db, "x1", "reviewer", "again")
    assert "1.0" not in str(caught.value)
    attempts = exam_db.execute(
        "SELECT attempt_no, result FROM scoring_attempts ORDER BY attempt_no"
    ).fetchall()
    assert attempts == [(1, "scored"), (2, "refused")]
    resolutions = [
        e
        for e in lab.history(exam_db, datetime.now(UTC).date() + timedelta(days=9))
        if isinstance(e, lab.Resolution)
    ]
    assert len(resolutions) == 1


def test_interrupted_scoring_leaves_no_trace(exam_db, monkeypatch):
    future(monkeypatch)
    review.seal(exam_db, "x1", outcomes())
    real = lab.record

    def boom(conn, event):
        raise RuntimeError("killed")

    monkeypatch.setattr(lab, "record", boom)
    with pytest.raises(RuntimeError):
        review.score(exam_db, "x1", "reviewer", "lesson")
    assert exam_db.execute("SELECT count(*) FROM scoring_attempts").fetchone() == (0,)
    monkeypatch.setattr(lab, "record", real)
    assert review.score(exam_db, "x1", "reviewer", "lesson")["verdict"] == "improved"
    assert exam_db.execute("SELECT attempt_no, result FROM scoring_attempts").fetchall() == [
        (1, "scored")
    ]


def test_self_scoring_is_refused_without_burning_the_attempt(exam_db, monkeypatch):
    future(monkeypatch)
    review.seal(exam_db, "x1", outcomes())
    with pytest.raises(ValueError, match="Independent reviewer"):
        review.score(exam_db, "x1", "analyst", "lesson")
    assert exam_db.execute("SELECT count(*) FROM scoring_attempts").fetchone() == (0,)


def test_no_module_outside_review_reads_sealed_outcomes():
    root = Path(review.__file__).parents[1]
    for rel in ("app/research_api.py", "research/worker.py", "research/ledger.py", "learn/lab.py"):
        assert "sealed_outcomes" not in (root / rel).read_text(), rel


def run_json(packet, config, accepted, novel=0, intro=0, caught=0, previous=None, usd=1.0):
    return json.dumps(
        {
            "kind": "config_run",
            "id": f"{packet}-{config}",
            "packet_sha256": packet * 64,
            "config": config,
            "reviewer": "blind",
            "order_seed": "s",
            "novel_reproducible": novel,
            "errors_introduced": intro,
            "errors_caught": caught,
            "decisions_changed": 0,
            "minutes": 10.0,
            "usd": usd,
            "accepted": accepted,
            "previous": previous,
        }
    )


def test_comparison_keeps_pending_out_of_the_means(padres_db):
    for p in "abcd":
        review.record_run(padres_db, run_json(p, "engine_only", True, novel=1))
        review.record_run(padres_db, run_json(p, "one_researcher", True, novel=2))
        review.record_run(padres_db, run_json(p, "full_team", True, novel=2))
    review.record_run(padres_db, run_json("e", "engine_only", True))
    out = review.compare(padres_db)
    assert out["packets"] == 4 and out["excluded_packets"] == 1
    assert out["configs"]["engine_only"]["mean_net"] == 1
    assert out["differences"]["full_team-one_researcher"]["no_gain"] is True
    assert out["differences"]["one_researcher-engine_only"]["no_gain"] is False
    stored = db_digest(padres_db, "d", "full_team")
    review.record_run(padres_db, run_json("d", "full_team", None, novel=9, previous=stored))
    out = review.compare(padres_db)
    assert (
        out["configs"]["full_team"]["pending"] == 1 and out["configs"]["full_team"]["mean_net"] == 2
    )
    assert out["differences"]["full_team-one_researcher"]["pairs"] == 3


def db_digest(conn, packet, config):
    return conn.execute(
        "SELECT digest FROM lab_events WHERE kind='config_run' AND item=? ORDER BY revision DESC",
        [f"{packet * 64}:{config}"],
    ).fetchone()[0]


def test_zero_accepted_has_no_cost_per_accepted(padres_db):
    for cfg in review.CONFIGS:
        review.record_run(padres_db, run_json("a", cfg, False))
    out = review.compare(padres_db)
    assert out["configs"]["full_team"]["usd_per_accepted"] is None
    assert out["differences"]["full_team-one_researcher"]["no_gain"] is None


def test_find_returns_rejected_work_with_its_reason(db):
    from padres_analytics.detect.hypothesis.spec import HypothesisSpec  # noqa: F401

    db.execute(
        "INSERT INTO hypothesis_log"
        " (log_id, spec_hash, metric_id, rationale, as_of, outcome, reason)"
        " VALUES ('l1', 'h1', 'chase_rate', 'chase after count', '2026-11-01', 'below_gate',"
        " 'rarity under gate')"
    )
    review.assess(db, assessment(db, verdict="reject", reasons=["leaks the final series result"]))
    belief = lab.Belief(
        kind="belief",
        id="b1",
        domain="d",
        claim="Chase predicts luck",
        population="hitters",
        mechanism="m",
        interpretation="association",
        effect="e",
        uncertainty="u",
        evidence=["x"],
        contrary="c",
        falsifier="f",
        review_on=TODAY,
        state="retired",
        exams=[],
        lesson="retired for chase noise",
        market="none",
    )
    lab.record(db, belief)
    hits = review.find(db, "chase")
    assert {h["kind"] for h in hits} == {"hypothesis", "belief"}
    assert next(h for h in hits if h["kind"] == "hypothesis")["reason"] == "rarity under gate"
    assert [h["kind"] for h in review.find(db, "series", "assessment")] == ["assessment"]
    assert review.find(db, "chase", "assessment") == []


def test_cli_packet_and_flags(db, tmp_path, monkeypatch):
    path = Path(db.execute("PRAGMA database_list").fetchall()[0][2])
    db.close()
    monkeypatch.setattr("padres_analytics.storage.db.DUCKDB_PATH", path)
    run = CliRunner()
    assert run.invoke(app, ["review", "packet"]).exit_code == 2
    ok = run.invoke(app, ["review", "packet", "--decision", "synthetic-series"])
    assert ok.exit_code == 0 and json.loads(ok.output)["owner"] == "unrecorded"
    assert run.invoke(app, ["review", "packet", "--decision", "nope"]).exit_code == 2
    assert isinstance(duckdb.__version__, str)
