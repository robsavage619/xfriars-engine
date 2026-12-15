from __future__ import annotations

import pytest

from padres_analytics.detect.rate_change import TOL, decompose


def test_barrel_rate_rises_while_barrels_per_pa_fall():
    """6 barrels on 60 balls then 5 on 40, 100 PA each: 10% to 12.5% per ball, 6% to 5% per PA."""
    per_ball = (6 / 60, 5 / 40)
    contact = (60 / 100, 40 / 100)
    assert per_ball[1] > per_ball[0]
    assert per_ball[0] * contact[0] == pytest.approx(0.06, abs=TOL)
    assert per_ball[1] * contact[1] == pytest.approx(0.05, abs=TOL)
    d = decompose(
        {"contact": 0.6, "other": 0.4}, {"contact": 0.1, "other": 0.0},
        {"contact": 0.4, "other": 0.6}, {"contact": 0.125, "other": 0.0},
    )  # fmt: skip
    assert d.within == pytest.approx(0.0125, abs=TOL)
    assert d.mix == pytest.approx(-0.0225, abs=TOL)
    assert d.mix + d.within == pytest.approx(d.delta, abs=TOL)


def test_mix_only_change():
    d = decompose(
        {"a": 0.25, "b": 0.75}, {"a": 0.30, "b": 0.10},
        {"a": 0.75, "b": 0.25}, {"a": 0.30, "b": 0.10},
    )  # fmt: skip
    assert d.delta == pytest.approx(0.10, abs=TOL)
    assert d.mix == pytest.approx(0.10, abs=TOL)
    assert d.within == pytest.approx(0.0, abs=TOL)


def test_absent_category_is_unsupported_and_bad_shares_refuse():
    d = decompose({"a": 1.0}, {"a": 0.2}, {"a": 0.5, "n": 0.5}, {"a": 0.2, "n": 0.4})
    assert d.unsupported == pytest.approx(0.2, abs=TOL)
    with pytest.raises(ValueError):
        decompose({"a": 0.5}, {"a": 0.1}, {"a": 1.0}, {"a": 0.1})


def test_standardizing_to_the_first_mix_removes_the_mix_effect():
    from padres_analytics.detect.rate_change import standardize

    s0 = {"a": 0.5, "b": 0.5}
    s1 = {"a": 0.2, "b": 0.8}
    r = {"a": 0.4, "b": 0.1}
    out = standardize(s0, r, s1, r)
    assert not out.suppressed
    assert out.raw1 < out.raw0
    assert out.adjusted0 == pytest.approx(out.adjusted1)
    assert out.retained0 == out.retained1 == pytest.approx(1.0)


def test_adjusted_comparison_is_withheld_below_ninety_percent_retained_mass():
    from padres_analytics.detect.rate_change import standardize

    s0 = {"a": 0.85, "b": 0.15}
    s1 = {"a": 0.85, "c": 0.15}
    out = standardize(s0, {"a": 0.3, "b": 0.2}, s1, {"a": 0.35, "c": 0.9})
    assert out.suppressed and out.adjusted0 is None and out.adjusted1 is None
    assert out.retained0 == pytest.approx(0.85) and out.categories == ("a",)
    kept = standardize(
        {"a": 0.95, "b": 0.05}, {"a": 0.3, "b": 0.2}, {"a": 0.95, "c": 0.05},
        {"a": 0.35, "c": 0.9},
    )  # fmt: skip
    assert kept.adjusted0 is not None and kept.adjusted1 is not None
    assert not kept.suppressed and kept.adjusted1 - kept.adjusted0 == pytest.approx(0.05)


def test_thin_cells_leave_the_support_and_bad_shares_are_refused():
    from padres_analytics.detect.rate_change import standardize

    s = {"a": 0.5, "b": 0.5}
    r = {"a": 0.3, "b": 0.2}
    out = standardize(s, r, s, r, {"a": 100, "b": 3}, {"a": 100, "b": 100}, min_n=10)
    assert out.categories == ("a",) and out.suppressed
    with pytest.raises(ValueError):
        standardize({"a": 0.9}, r, s, r)
