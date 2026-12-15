from __future__ import annotations

import math
import random

import pytest

from padres_analytics.study.acquisition_cohort import (
    Line,
    Pitcher,
    Trade,
    contrast,
    count_change,
    first_trades,
    kbb_rate,
    match,
    offset,
    pool,
    rate_change,
    window,
)


def test_window_edges():
    got = {d: window(d) for d in (-91, -90, -46, -45, -1, 0, 1, 45, 46)}
    assert got == {
        -91: None, -90: "history", -46: "history", -45: "baseline", -1: "baseline",
        0: None, 1: "follow_up", 45: "follow_up", 46: None,
    }  # fmt: skip


def test_2025_deadline_example_offsets():
    day0 = "2025-07-31"
    assert offset("2025-06-16", day0) == -45 and window(-45) == "baseline"
    assert offset("2025-09-14", day0) == 45 and window(45) == "follow_up"
    assert offset("2025-05-02", day0) == -90 and window(-90) == "history"
    assert window(offset("2025-09-15", day0)) is None


def test_first_trade_per_pitcher_and_season():
    rows = [
        Trade(1, 2025, None, "2025-07-31", 135, 110),
        Trade(1, 2025, "2025-07-29", "2025-07-31", 135, 110),
        Trade(1, 2025, "2025-08-20", "2025-08-20", 120, 135),
        Trade(2, 2025, "2025-07-01", "2025-07-01", 135, 110, ambiguous=True),
        Trade(3, 2025, "2025-07-01", "2025-07-01", 135, 110, pending=True),
        Trade(1, 2026, None, "2026-04-02", 135, 110),
    ]
    got = first_trades(rows)
    assert got == {(1, 2025): ("2025-07-29", "effective"), (1, 2026): ("2026-04-02", "transaction")}
    assert first_trades(rows[::-1]) == got


def test_zero_bf_is_never_a_rate():
    assert kbb_rate(Line(0, 0, 0)) is None
    assert rate_change(Line(0, 0, 0), Line(40, 10, 2)) is None
    assert rate_change(Line(40, 10, 2), Line(0, 0, 0)) is None
    assert rate_change(Line(40, 10, 2), Line(50, 12, 7)) == pytest.approx(10.0 - 20.0)
    assert count_change(Line(40, 10, 2), Line(0, 0, 0)) == -8
    assert pool([Line(10, 3, 1), Line(30, 7, 1)]) == Line(40, 10, 2)


def ctl(i, age=28.0, bf=100, il=0.0, change=0.0, hand="R", role="SP"):
    return Pitcher(i, hand, role, age, bf, il, change)


def test_tie_breaks_on_mlb_id_and_equal_distance_is_stable():
    controls = [ctl(30, age=27.0), ctl(20, age=29.0), ctl(10, age=26.0), ctl(40, age=30.0),
                ctl(5, age=32.0)]  # fmt: skip
    t = [ctl(1, age=28.0, change=1.0)]
    sets, used = match(t, controls)
    # ages 27 and 29 tie at distance 1, 26 and 30 at 2: ID 20 sorts before 30
    assert sets[0].controls == (20, 30, 10)
    assert used == {20: 1, 30: 1, 10: 1}


def test_zero_sd_dimension_is_dropped_but_requires_equality():
    controls = [ctl(i, age=25.0 + i) for i in range(1, 6)]
    same = ctl(99, age=28.0, il=0.0)
    sets, _ = match([same], controls)
    assert len(sets) == 1
    off = ctl(98, age=28.0, il=5.0)
    assert match([off], controls)[0] == []


def test_incomplete_set_hand_role_and_sd_limit_are_enforced():
    controls = [ctl(1, age=27.0), ctl(2, age=29.0), ctl(3, age=60.0), ctl(4, hand="L", age=28.0),
                ctl(5, role="RP", age=28.0)]  # fmt: skip
    assert match([ctl(99, age=28.0)], controls)[0] == []


def make_pools(shift=0.0):
    rng = random.Random(7)
    controls = [
        ctl(100 + i, age=24 + rng.random() * 8, bf=int(80 + rng.random() * 60),
            il=float(rng.randint(0, 3)), change=rng.random() * 4 - 2)
        for i in range(40)
    ]  # fmt: skip
    treated = [
        ctl(i, age=26 + i * 0.3, bf=100 + 3 * i, il=float(i % 2), change=3.0 + shift)
        for i in range(1, 9)
    ]  # fmt: skip
    return treated, controls


def test_contrast_estimate_and_row_order_invariance():
    treated, controls = make_pools()
    out = contrast(treated, controls)
    assert out["verdict"] == "estimate" and out["matched_sets"] == 8
    sets, _ = match(treated, controls)
    by = {c.id: c for c in controls}
    hand = sum(3.0 - sum(by[i].change or 0.0 for i in s.controls) / 3 for s in sets) / len(sets)
    assert out["matched_contrast"] == pytest.approx(hand, abs=1e-12)
    shuffled = contrast(treated[::-1], controls[::-1])
    assert shuffled["matched_contrast"] == pytest.approx(out["matched_contrast"], abs=1e-12)
    assert shuffled["control_reuse"] == out["control_reuse"]


def test_alarm_returns_counts_without_a_verdict():
    treated, controls = make_pools()
    far = [ctl(500 + i, age=45.0, bf=300, change=1.0) for i in range(4)]
    out = contrast(treated[:4] + far, controls)
    assert out["verdict"] is None and out["coverage"] == pytest.approx(0.5)
    assert "matched_contrast" not in out and out["alarms"] and out["matched_sets"] == 4
    skew = [ctl(i, age=24.0, bf=90, il=0.0, change=1.0) for i in range(1, 6)]
    low = contrast(skew, controls)
    assert (low["verdict"] is None) == bool(low["alarms"])
    assert contrast([], controls)["verdict"] is None
    assert math.isfinite(out["coverage"])  # type: ignore[arg-type]
