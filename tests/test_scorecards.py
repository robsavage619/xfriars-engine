from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

import duckdb
import pytest

from padres_analytics.storage.schemas import initialize
from padres_analytics.study import scorecards as sc

FREEZE = datetime(2027, 1, 1)
NOW = datetime(2027, 6, 1)


@pytest.fixture
def db(tmp_path: Path) -> duckdb.DuckDBPyConnection:
    conn = duckdb.connect(str(tmp_path / "p.db"))
    initialize(conn)
    return conn


def put(db, method, subject, day, pred, obs, grp=None, lo=None, hi=None, set_id="s"):
    db.execute(
        "INSERT INTO lab_scored VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [set_id, method, subject, day, grp, pred, lo, hi, obs, NOW],
    )


def fill(db, n=40, inc_off=2.0, cand_off=1.0, cover=36, bad_group=None):
    for i in range(n):
        day = date(2027, 2, 1) + timedelta(days=i)
        grp = "a" if i % 2 else "b"
        put(db, "inc", f"p{i}", day, 10 + inc_off, 10, grp)
        off = cand_off if grp != bad_group else inc_off + 3
        put(db, "cand", f"p{i}", day, 10 + off, 10, grp,
            9.0 if i < cover else 11.5, 11.0 if i < cover else 12.0)  # fmt: skip


CHANGE = {
    "incumbent": "inc", "candidate": "cand", "input_snapshot": "snap1", "horizon": "30d",
    "min_improvement": 0.5, "max_subgroup_degradation": 0.1, "calibration_limit": 0.1,
    "nominal_coverage": 0.9, "rollback_rule": "revert to inc", "set_id": "s",
}  # fmt: skip


def frozen(db):
    cid = sc.freeze_change(db, CHANGE, now=FREEZE)["change_id"]
    for g in ("replication", "editor_review", "input_valid"):
        sc.record_gate(db, cid, g, True, "ok", NOW)
    return cid


def test_paired_comparison_uses_matched_keys_and_wins_positive(db):
    fill(db, 6)
    put(db, "inc", "extra", date(2027, 3, 1), 12, 10)
    card = sc.baseball(db, "s", "inc")
    pair = card["methods"]["cand"]["vs_baseline"]
    assert pair["n"] == 6 and pair["mean"] == pytest.approx(1.0)
    assert pair["dropped_base"] == 1 and pair["dropped_method"] == 0
    assert card["methods"]["inc"]["bias"] == pytest.approx(2.0)
    with pytest.raises(sc.ScorecardError):
        sc.baseball(db, "s", "nope")


def test_load_csv_is_all_or_nothing(db, tmp_path):
    f = tmp_path / "x.csv"
    f.write_text(
        "set_id,method,subject,as_of,predicted,observed\ns,m,p1,2027-02-01,1,2\n"
        "s,m,p2,not-a-date,1,2\ns,m,p3,2027-02-03,,2\n"
    )
    with pytest.raises(sc.ScorecardError, match=r"line 3.*line 4"):
        sc.load_csv(db, "scored", f, NOW)
    assert db.execute("SELECT COUNT(*) FROM lab_scored").fetchone()[0] == 0
    f.write_text("set_id,method,subject,as_of,predicted,observed\ns,m,p1,2027-02-01,1,2\n")
    assert sc.load_csv(db, "scored", f, NOW) == 1


def run(db, i, arm, net=0, blind=True, accepted=True):
    db.execute(
        "INSERT INTO lab_agent_runs VALUES (?, ?, 'pk', ?, ?, 0, 0, 0, 10, 1.0, ?, ?)",
        [f"{arm}{i}", arm, accepted, net, blind, NOW],
    )


def test_agents_flag_no_gain_and_exclude_unblind(db):
    for i in range(10):
        run(db, i, "engine", net=1)
        run(db, i, "engine_researcher", net=1)
        run(db, i, "full_team", net=3)
    run(db, 99, "full_team", net=100, blind=False)
    run(db, 50, "engine_researcher", net=0, accepted=False)
    a = sc.agents(db)["arms"]
    assert a["engine"]["flag"] == "ok"
    assert a["engine_researcher"]["flag"] == "no_gain"
    assert a["full_team"]["flag"] == "ok"
    assert a["full_team"]["unblind_excluded"] == 1
    assert a["full_team"]["net_value_per_run"] == pytest.approx(3.0)
    assert sc.agents(db, min_runs=50)["arms"]["engine"]["flag"] == "insufficient"


def test_journalism_counts_rates_and_no_engagement(db):
    rows = [("a", "published_item", None), ("b", "published_item", None),
            ("c", "correction", None), ("d", "understanding_check", True),
            ("e", "understanding_check", False)]  # fmt: skip
    for item, kind, passed in rows:
        db.execute(
            "INSERT INTO lab_journalism VALUES (?, ?, NULL, ?, ?)", [item, kind, passed, NOW]
        )
    j = sc.journalism(db)
    assert j["corrections_per_published"] == 0.5 and j["understanding_pass_rate"] == 0.5
    assert "engagement" not in str(j).lower()


def test_freeze_requires_every_field_and_a_reason_to_change(db):
    with pytest.raises(sc.ScorecardError, match="rollback_rule"):
        sc.freeze_change(db, {**CHANGE, "rollback_rule": ""}, now=FREEZE)
    first = sc.freeze_change(db, CHANGE, now=FREEZE)
    assert sc.freeze_change(db, CHANGE, now=FREEZE)["duplicate"]
    with pytest.raises(sc.ScorecardError, match="reason"):
        sc.freeze_change(db, {**CHANGE, "min_improvement": 0.1}, now=FREEZE)
    second = sc.freeze_change(db, {**CHANGE, "min_improvement": 0.1}, "typo in threshold", NOW)
    assert (first["revision"], second["revision"]) == (1, 2)


def test_eligible_only_when_everything_holds_and_nothing_is_promoted(db):
    fill(db)
    cid = frozen(db)
    out = sc.evaluate(db, cid)
    assert out["verdict"] == "promote_eligible" and out["failed"] == []
    assert out["prospective"]["n"] == 40


@pytest.mark.parametrize(
    ("kw", "expect"),
    [
        ({"n": 10}, "prospective_sample"),
        ({"cand_off": 1.9}, "improvement_ci_low"),
        ({"bad_group": "a"}, "subgroup_degradation"),
        ({"cover": 20}, "calibration"),
    ],
)
def test_hold_names_each_failure(db, kw, expect):
    fill(db, **kw)
    out = sc.evaluate(db, frozen(db))
    assert out["verdict"] == "hold" and any(expect in f for f in out["failed"])


def test_missing_human_gate_holds_and_bad_input_reverts(db):
    fill(db)
    cid = sc.freeze_change(db, CHANGE, now=FREEZE)["change_id"]
    out = sc.evaluate(db, cid)
    assert out["verdict"] == "hold" and "gate_replication" in out["failed"]
    sc.record_gate(db, cid, "input_valid", False, "coverage broke", NOW)
    out = sc.evaluate(db, cid)
    assert out["verdict"] == "revert" and out["rollback_rule"] == "revert to inc"
    with pytest.raises(sc.ScorecardError):
        sc.record_gate(db, cid, "vibes", True, "x", NOW)
    with pytest.raises(sc.ScorecardError, match="evidence"):
        sc.record_gate(db, cid, "replication", True, " ", NOW)


def test_rehearsal_rows_never_decide(db):
    for i in range(40):
        day = date(2026, 6, 1) + timedelta(days=i)
        put(db, "inc", f"p{i}", day, 12, 10)
        put(db, "cand", f"p{i}", day, 11, 10)
    out = sc.evaluate(db, frozen(db))
    assert out["rehearsal"]["n"] == 40 and out["prospective"]["n"] == 0
    assert out["verdict"] == "hold" and "prospective_sample" in out["failed"][0]


def test_paired_interval_matches_the_rehearsal_bootstrap(db):
    from padres_analytics.study import forecast_rehearsal as fr

    rng = __import__("random").Random(7)
    rows = []
    for i in range(60):
        batter = i % 12
        a, e = rng.random() * 0.08, rng.random() * 0.08
        rows.append({"batter": batter, "pa_out": 50.0, "e_actual": a, "e_expected": e,
                     "e_league": 0.0})  # fmt: skip
        day = date(2027, 2, 1) + timedelta(days=i)
        put(db, "actual", f"b{batter:02d}", day, a, 0.0)
        put(db, "expected", f"b{batter:02d}", day, e, 0.0)
    theirs = fr.summarize(rows)["vs_actual"]["ci95_points"]
    ours = sc.baseball(db, "s", "actual")["methods"]["expected"]["vs_baseline"]["ci95"]
    assert [round(v * 1000, 3) for v in ours] == theirs


def _unrecorded(db, gates):
    cid = sc.freeze_change(db, CHANGE, now=FREEZE)["change_id"]
    for g in gates:
        sc.record_gate(db, cid, g, True, "ok", NOW)
    return cid


def test_promotion_needs_an_input_validity_approval(db):
    fill(db)
    out = sc.evaluate(db, _unrecorded(db, ("replication", "editor_review")))
    assert out["verdict"] == "hold" and "gate_input_valid" in out["failed"]


def test_promotion_needs_calibration_intervals_and_subgroup_labels(db):
    for i in range(40):
        day = date(2027, 2, 1) + timedelta(days=i)
        put(db, "inc", f"p{i}", day, 12, 10)
        put(db, "cand", f"p{i}", day, 11, 10)
    out = sc.evaluate(db, frozen(db))
    assert out["verdict"] == "hold"
    assert any("calibration_missing" in f for f in out["failed"])
    assert any("subgroup_missing" in f for f in out["failed"])


def test_a_changed_threshold_does_not_inherit_earlier_approvals(db):
    fill(db)
    cid = frozen(db)
    assert sc.evaluate(db, cid)["verdict"] == "promote_eligible"
    later = datetime(2027, 7, 1)
    sc.freeze_change(db, {**CHANGE, "min_improvement": 0.1}, "looser after seeing results", later)
    out = sc.evaluate(db, cid)
    assert out["verdict"] == "hold" and "gate_replication" in out["failed"]
    for g in ("replication", "editor_review", "input_valid"):
        sc.record_gate(db, cid, g, True, "reapproved", later)
    out = sc.evaluate(db, cid)
    assert out["verdict"] == "hold" and any("prospective_sample" in f for f in out["failed"])


def test_competing_methods_must_share_the_observed_outcome(db):
    fill(db)
    db.execute(
        "UPDATE lab_scored SET observed = observed + 1 WHERE method = 'cand' AND subject = 'p3'"
    )
    out = sc.evaluate(db, frozen(db))
    assert out["verdict"] == "hold" and any("observed_mismatch" in f for f in out["failed"])


def test_agents_without_blind_runs_or_with_different_packets_are_insufficient(db):
    for i in range(10):
        run(db, i, "engine", net=1, blind=False)
    assert sc.agents(db)["arms"]["engine"]["flag"] == "insufficient"
    for i in range(100, 110):
        run(db, i, "engine", net=1)
    for i in range(10):
        run(db, i, "engine_researcher", net=1)
        db.execute("UPDATE lab_agent_runs SET packet_id = 'other' WHERE run_id = ?",
                   [f"engine_researcher{i}"])  # fmt: skip
    for i in range(10):
        run(db, i, "full_team", net=3)
    cards = sc.agents(db)["arms"]
    assert cards["engine_researcher"]["flag"] == "packets_differ"


def test_a_point_forecast_change_can_declare_no_intervals(db):
    for i in range(40):
        day = date(2027, 2, 1) + timedelta(days=i)
        grp = "a" if i % 2 else "b"
        put(db, "inc", f"p{i}", day, 12, 10, grp)
        put(db, "cand", f"p{i}", day, 11, 10, grp)
    sc.freeze_change(db, {**CHANGE, "nominal_coverage": 0.0}, now=FREEZE)
    cid = sc.freeze_change(db, {**CHANGE, "nominal_coverage": 0.0}, now=FREEZE)["change_id"]
    for g in sc.GATES:
        sc.record_gate(db, cid, g, True, "ok", NOW)
    out = sc.evaluate(db, cid)
    assert out["calibration"] == "not_declared"
    assert out["verdict"] == "promote_eligible", out["failed"]


def test_evaluate_reports_the_authority_and_an_effect_curve_without_a_winner(db):
    fill(db)
    out = sc.evaluate(db, frozen(db))
    assert out["authority"] == "scorecards"
    assert out["effect_curve"]["winner"] is None
    assert out["effect_curve"]["approved_threshold"] is None
    assert [r["points"] for r in out["effect_curve"]["curve"]] == [0.0, 0.5, 1.0, 2.0]


def test_an_arm_missing_a_player_the_other_arm_has_holds(db):
    fill(db)
    db.execute("DELETE FROM lab_scored WHERE method = 'cand' AND subject = 'p7'")
    out = sc.evaluate(db, frozen(db))
    assert out["verdict"] == "hold" and any("cohort_mismatch" in f for f in out["failed"])


def test_declared_intervals_must_cover_every_prospective_row(db):
    fill(db)
    db.execute(
        "UPDATE lab_scored SET lo = NULL, hi = NULL WHERE method = 'cand' "
        "AND subject IN (SELECT subject FROM lab_scored WHERE method = 'cand' "
        "ORDER BY as_of LIMIT 30)"
    )
    out = sc.evaluate(db, frozen(db))
    assert out["verdict"] == "hold" and any("interval_coverage" in f for f in out["failed"])


def test_a_revised_threshold_cannot_use_observations_from_before_its_own_freeze(db):
    fill(db)
    cid = frozen(db)
    later = datetime(2027, 7, 1)
    sc.freeze_change(db, {**CHANGE, "min_improvement": 0.1}, "retuned", later)
    for g in sc.GATES:
        sc.record_gate(db, cid, g, True, "reapproved", later)
    out = sc.evaluate(db, cid)
    assert out["prospective"]["n"] == 0 and out["verdict"] == "hold"
    assert sc.evaluate(db, cid, 1)["verdict"] == "promote_eligible"  # sealed evidence unchanged


def test_a_wording_only_correction_keeps_the_original_prospective_window(db):
    fill(db)
    cid = frozen(db)
    later = datetime(2027, 7, 1)
    sc.freeze_change(
        db, {**CHANGE, "rollback_rule": "revert to inc, then notify"}, "wording", later
    )
    for g in sc.GATES:
        sc.record_gate(db, cid, g, True, "reapproved", later)
    out = sc.evaluate(db, cid)
    assert out["prospective"]["n"] == 40 and out["verdict"] == "promote_eligible", out["failed"]


def test_subgroup_labels_must_exist_and_match_on_the_candidate_arm(db):
    fill(db)
    db.execute("UPDATE lab_scored SET grp = NULL WHERE method = 'cand'")
    out = sc.evaluate(db, frozen(db))
    assert out["verdict"] == "hold" and any("subgroup_missing" in f for f in out["failed"])
    fill_db = db
    fill_db.execute("UPDATE lab_scored SET grp = 'z' WHERE method = 'cand'")
    out = sc.evaluate(db, sc.freeze_change(db, CHANGE, now=FREEZE)["change_id"])
    assert any("subgroup_mismatch" in f for f in out["failed"])
