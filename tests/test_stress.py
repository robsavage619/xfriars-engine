from __future__ import annotations

import numpy as np
import pytest

from padres_analytics.study import paired_score as ps
from padres_analytics.study.stress import clearance_rate, panel


def test_panel_truth_is_what_the_scorer_measures():
    rng = np.random.default_rng(1)
    rows = panel(2.0, 4, 30, 5, 0.0, 0.0, rng)
    assert ps.score(rows)["pa_weighted"] == pytest.approx(2.0, abs=1e-9)
    assert len({r.season for r in rows}) == 4


def test_report_is_always_design_pending_and_unsigned():
    out = clearance_rate(0.0, 1.0, panels=5, draws=50)
    assert out["design_status"] == "design_pending" and out["signed_by"] is None


def test_clearance_is_rare_below_the_boundary_and_common_well_above_it():
    low = clearance_rate(0.0, 1.0, panels=30, draws=100)
    high = clearance_rate(5.0, 1.0, panels=30, draws=100)
    assert low["rate"] <= 0.2
    assert high["rate"] >= 0.8


def test_same_seed_reproduces():
    a = clearance_rate(1.0, 1.0, panels=10, draws=50)
    b = clearance_rate(1.0, 1.0, panels=10, draws=50)
    assert a == b
