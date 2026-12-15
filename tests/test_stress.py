from __future__ import annotations

import numpy as np
import pytest

from padres_analytics.study import paired_score as ps
from padres_analytics.study.stress import (
    SCENARIOS,
    Scenario,
    clearance_rate,
    feasibility,
    panel,
    real_hitting,
    suite,
    wilson,
)


def test_panel_truth_is_what_the_scorer_measures():
    rng = np.random.default_rng(1)
    rows = panel(2.0, Scenario(hitters=30, cutoffs=5, shock_sd=0.0, noise_sd=0.0), rng)
    assert ps.score(rows)["pa_weighted"] == pytest.approx(2.0, abs=1e-9)
    assert len({r.season for r in rows}) == 4


def test_every_scenario_builds_and_changes_the_panel():
    rng = np.random.default_rng(2)
    sizes = {n: len(panel(1.0, sc, rng)) for n, sc in SCENARIOS.items()}
    assert sizes["two_seasons"] < sizes["base"] < sizes["six_seasons"]
    assert sizes["unbalanced"] < sizes["base"]


def test_heavy_tail_noise_keeps_its_standard_deviation():
    rng = np.random.default_rng(3)
    from padres_analytics.study.stress import _draw

    x = _draw(rng, 4.0, 5.0, 200_000)
    assert np.std(x) == pytest.approx(4.0, rel=0.05)


def test_floor_binds_when_noise_is_large():
    rng = np.random.default_rng(4)
    rows = panel(0.0, SCENARIOS["binding_floor"], rng)
    assert min((r.a - r.x) * 1000 for r in rows) == pytest.approx(-20.0, abs=1e-6)


def test_wilson_and_reports_are_design_pending_and_reproducible():
    lo, hi = wilson(5, 100)
    assert lo < 0.05 < hi
    a = clearance_rate(1.0, 1.0, 10, draws=50)
    assert a == clearance_rate(1.0, 1.0, 10, draws=50)
    assert a["design_status"] == "design_pending" and a["signed_by"] is None
    assert a["withheld"] == 0 and len(a["wilson95"]) == 2


def test_clearance_is_rare_below_the_boundary_and_common_well_above_it():
    assert clearance_rate(0.0, 1.0, 40, draws=100)["rate"] <= 0.1
    assert clearance_rate(6.0, 1.0, 40, draws=100)["rate"] >= 0.8


def test_suite_runs_every_scenario():
    out = suite(panels=3, draws=30)
    assert set(out) == set(SCENARIOS)


def test_swapped_arms_flip_the_gain_and_identical_arms_zero_it():
    from padres_analytics.study import paired_score as ps
    from padres_analytics.study.stress import identical_arms, panel, swap_arms

    rows = panel(2.0, Scenario(), np.random.Generator(np.random.PCG64(1)))
    g = ps.score(rows)["pa_weighted"]
    assert ps.score(swap_arms(rows))["pa_weighted"] == pytest.approx(-g)
    assert ps.score(identical_arms(rows))["pa_weighted"] == pytest.approx(0.0, abs=1e-12)


def test_swapped_and_identical_arms_never_clear_the_boundary():
    from padres_analytics.study import paired_score as ps
    from padres_analytics.study.stress import identical_arms, panel, swap_arms

    rng = np.random.Generator(np.random.PCG64(2))
    for _ in range(100):
        rows = panel(1.0, Scenario(), rng)
        for variant in (swap_arms(rows), identical_arms(rows)):
            iv = ps.jackknife_t_interval(variant, "season", True)["interval"]
            assert iv is None or iv[0] <= 1.0


def test_two_period_decision_clears_less_often_than_one_period():
    from padres_analytics.study.stress import two_period_clearance

    one = clearance_rate(2.0, 1.0, 200, Scenario(), method="jackknife_t2")
    two = two_period_clearance(2.0, 1.0, 200, Scenario())
    assert two["rate"] <= one["rate"] + 0.1 and two["design_status"] == "design_pending"


def test_risk_report_uses_bonferroni_z_and_fails_a_bad_row():
    from padres_analytics.study.stress import risk_report

    ok = {"a": {"cleared": 0, "panels": 1000, "rate": 0.0}}
    bad = {"a": ok["a"], "b": {"cleared": 200, "panels": 1000, "rate": 0.2}}
    one, two = risk_report(ok), risk_report(bad)
    assert one["ok"] and not two["ok"] and two["rows"]["b"]["passes"] is False
    assert two["z"] > one["z"] == pytest.approx(1.96, abs=1e-3)
    with pytest.raises(ValueError):
        risk_report({})


def test_power_report_fails_a_scenario_that_cannot_detect_twice_the_boundary():
    from padres_analytics.study.stress import power_report

    out = power_report(panels=30)
    assert set(out["rows"]) == set(SCENARIOS) and out["ok"] is False
    assert out["rows"]["two_seasons"]["power"] < 0.2 and out["signed_by"] is None


def test_feasibility_power_rises_with_gain_and_seasons_and_is_labeled_pending():
    rows = feasibility(seasons=(3, 8), gains=(1.0, 4.0), shock_sds=(1.9,), panels=30)
    by = {(r["seasons"], r["true_gain"]): r["power"] for r in rows}
    assert by[(8, 4.0)] >= by[(3, 4.0)] - 0.2 and by[(8, 4.0)] > by[(8, 1.0)]
    assert all(r["design_status"] == "design_pending" for r in rows)


def test_real_hitting_keeps_the_variance_of_the_hitter_average():
    sc = real_hitting(4)
    assert sc.noise_sd**2 / sc.hitters == pytest.approx(17.9**2 / 300)
    assert sc.hitter_sd**2 / sc.hitters == pytest.approx(1.6**2 / 300)
