from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from padres_analytics.learn import lab

TODAY = datetime.now(UTC).date()


def exam(number=1, n=100):
    keys = {f"p{i}": f"block{i}" for i in range(n)}
    values: list[tuple[lab.Role, float]] = [
        ("simple", 0.0),
        ("incumbent", 0.0),
        ("candidate", 1.0),
        ("no_memory", 0.0),
        ("no_agents", 0.0),
    ]
    return lab.Exam(
        kind="exam",
        id=f"x{number}",
        area="forecast",
        domain="pitching",
        investigator="analyst",
        cutoff=TODAY,
        starts=TODAY + timedelta(days=number),
        ends=TODAY + timedelta(days=number),
        snapshot=str(number) * 64,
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


def close(e, outcome=1.0):
    return lab.Resolution(
        kind="resolution",
        id=e.id,
        reviewer="independent",
        exam_digest=lab.digest(e),
        source=e.id[-1] * 64,
        lesson="Review the mechanism",
        outcomes=dict.fromkeys(e.blocks, outcome),
    )


def test_paired_comparisons_and_incomplete_cases():
    e = exam()
    report = lab.evaluate(e, close(e))
    assert report["verdict"] == "improved"
    assert report["comparisons"]["no_memory"]["gain"] == 1
    assert report["systems"]["candidate"]["calibration_error"] == 0
    assert lab.evaluate(e, close(e, 0.0))["verdict"] == "regressed"
    missing = close(e)
    missing.outcomes["p1"] = None
    assert lab.evaluate(e, missing)["verdict"] == "incomplete"
    del missing.outcomes["p1"]
    with pytest.raises(ValueError, match="keys"):
        lab.evaluate(e, missing)
    e.blocks = dict.fromkeys(e.blocks, "same")
    assert lab.evaluate(e, close(e))["verdict"] == "inconclusive"
    with pytest.raises(ValueError, match="binary"):
        lab.evaluate(e, close(e, 0.2))


def test_cannot_change_answers_or_view_a_future_record(padres_db):
    e = exam()
    assert lab.record(padres_db, e) == lab.record(padres_db, e)
    assert lab.history(padres_db, TODAY - timedelta(days=1)) == []
    assert lab.monthly(padres_db, TODAY)["exams"][e.id]["verdict"] == "pending"
    with pytest.raises(ValueError, match="immature"):
        lab.record(padres_db, close(e))
    with pytest.raises(ValueError, match="Frozen"):
        lab.record(padres_db, exam(n=7))
    with pytest.raises(ValueError, match="Duplicate"):
        lab.parse('{"id":"x","id":"y"}')
    with pytest.raises(ValueError, match="Overlapping"):
        lab.record(padres_db, e.model_copy(update={"id": "another"}))
    padres_db.execute("UPDATE lab_events SET digest='changed'")
    with pytest.raises(ValueError, match="Damaged"):
        lab.history(padres_db, TODAY)


def test_a_dated_exam_from_forecast_to_resolution(padres_db, monkeypatch):
    """Register, try to peek, resolve once it is over, retry, then get a correction."""

    def on(days):
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime.now(tz) + timedelta(days=days)

        monkeypatch.setattr(lab, "datetime", Clock)

    e = exam(3)
    on(3)  # the outcome window has opened
    with pytest.raises(ValueError, match="before outcomes begin"):
        lab.record(padres_db, e)
    on(0)
    lab.record(padres_db, e)
    for early in (1, 3):
        on(early)
        with pytest.raises(ValueError, match="immature"):
            lab.record(padres_db, close(e))
    on(4)
    changed = e.model_copy(update={"minimum_gain": 0.02})
    with pytest.raises(ValueError, match="Frozen"):
        lab.record(padres_db, changed)
    with pytest.raises(ValueError, match="does not match"):
        lab.record(padres_db, close(changed))
    first = lab.record(padres_db, close(e))
    assert lab.record(padres_db, close(e)) == first  # a retry adds nothing
    with pytest.raises(ValueError, match="Frozen"):
        lab.record(padres_db, close(e, 0.0))  # a late correction cannot replace the result
    assert padres_db.execute("SELECT count(*) FROM lab_events").fetchone() == (2,)
    assert lab.monthly(padres_db, TODAY)["exams"][e.id]["verdict"] == "improved"


def test_memory_promotion_and_rollback(padres_db, monkeypatch):
    from padres_analytics.detect.hypothesis.context import build_context_pack

    first, second = exam(), exam(2)
    for e in (first, second):
        lab.record(padres_db, e)
    belief = lab.Belief(
        kind="belief",
        id="lift",
        domain="pitching",
        claim="Lift helps",
        population="relievers",
        mechanism="command",
        interpretation="forecast",
        effect="uncertain",
        uncertainty="wide",
        evidence=["study-1"],
        contrary="fatigue",
        falsifier="Compare fresh pitchers",
        review_on=TODAY + timedelta(days=30),
        state="registered",
        exams=["x1", "x2"],
        lesson="keep controls",
        market="unknown",
    )
    before = lab.record(padres_db, belief)
    packet = build_context_pack(padres_db, TODAY)["research"]
    assert packet["challenge"]["id"] == "lift"
    assert "predictions" not in str(packet)
    supported = belief.model_copy(update={"state": "supported", "previous": before})
    with pytest.raises(ValueError, match="completed"):
        lab.record(padres_db, supported)

    class Future(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + timedelta(days=4)

    monkeypatch.setattr(lab, "datetime", Future)
    for e in (first, second):
        lab.record(padres_db, close(e))
    lab.record(padres_db, supported)
    review = lab.Review(
        kind="review",
        id="pitching",
        action="promote",
        exams=["x1", "x2"],
        reviewer="editor",
        reason="Independent check",
    )
    revision = lab.record(padres_db, review)
    assert lab.report(padres_db, TODAY)["registry"]["pitching"]["version"] == "candidate"
    card = lab.monthly(padres_db, TODAY)
    assert card["beliefs"][0]["usable"]
    assert card["drift"][0]["loss_change"] == 0
    transfer = exam(6).model_copy(
        update={"domain": "development", "memory": {"lift": lab.digest(supported)}}
    )
    lab.record(padres_db, transfer)
    assert lab.report(padres_db, TODAY)["exams"]["x6"]["transfers"] == ["lift"]
    assert not lab.report(padres_db, TODAY + timedelta(days=31))["beliefs"][0]["usable"]
    lab.record(padres_db, review.model_copy(update={"previous": revision, "action": "rollback"}))
    assert lab.report(padres_db, TODAY)["registry"]["pitching"]["version"] == "incumbent"


def test_historical_exam_keeps_nonreturners_visible(padres_db):
    for year in range(2015, 2026):
        padres_db.execute(
            """
            INSERT INTO statcast_batting_expected(player_id,player_name,year,pa,woba,est_woba)
            VALUES (1,'Returning',?,350,.3,.3),(?,'Other',?,301,.32,.34)
        """,
            [year, year, year],
        )
    result = lab.historical(padres_db)
    assert result["eligible"] == 16 and result["scored"] == 8


def _scored(n: int, incumbent: float, candidate: float, seed: int = 3) -> str:
    """Verdict on n cases; each arm is off the true chance by the given amount."""
    from random import Random

    rng, e = Random(seed), exam(n=n)
    e.minimum_gain = 0.02
    truth = {k: rng.uniform(0.35, 0.65) for k in e.blocks}
    off = {role: candidate if role == "candidate" else incumbent for role in e.arms}
    for role, arm in e.arms.items():
        arm.predictions = {k: p + off[role] * rng.choice((-1, 1)) for k, p in truth.items()}
    result = close(e)
    result.outcomes = {k: float(rng.random() < p) for k, p in truth.items()}
    return lab.evaluate(e, result)["verdict"]


def test_a_true_gain_can_be_confirmed_and_a_borderline_one_is_not():
    assert _scored(2500, incumbent=0.2236, candidate=0.0) == "improved"  # true gain .05
    assert _scored(2500, incumbent=0.2, candidate=0.2) == "inconclusive"
    borderline = [_scored(1000, 0.1414, 0.0, seed) for seed in range(20)]  # gain = the minimum
    assert "improved" not in borderline
