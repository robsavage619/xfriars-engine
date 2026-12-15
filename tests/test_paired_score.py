from __future__ import annotations

import random

import pytest

from padres_analytics.study.paired_score import (
    Row,
    crossed_bootstrap,
    effective_weight,
    score,
)

TOL = 1e-10


def row(h, a, x, y, p, d, season=2020, cutoff="c1"):
    return Row(hitter=h, cutoff=cutoff, season=season, a=a, x=x, y=y, p=p, d=d)


def golden():
    return [row(1, 0.31, 0.30, 0.30, 10, 9), row(2, 0.30, 0.302, 0.30, 90, 90)]


def test_golden_case():
    s = score(golden())
    assert s["equal_row"] == pytest.approx(4.0, abs=TOL)
    assert s["pa_weighted"] == pytest.approx(-0.8, abs=TOL)
    assert s["denominator_weighted"] == pytest.approx(-90 / 99, abs=TOL)


def test_covariance_identity_invariances_and_sign_reversal():
    rng = random.Random(1)
    rows = [
        row(i % 7, rng.random() * 0.1 + 0.28, rng.random() * 0.1 + 0.28,
            rng.random() * 0.2 + 0.25, rng.randint(1, 140), rng.randint(1, 140), 2016 + i % 3,
            f"c{i % 4}")
        for i in range(60)
    ]  # fmt: skip
    s = score(rows)
    assert s["pa_weighted"] - s["equal_row"] == pytest.approx(s["covariance_gap"], abs=1e-9)
    shuffled = rows[::-1]
    assert score(shuffled)["pa_weighted"] == pytest.approx(s["pa_weighted"], abs=TOL)
    scaled = [Row(**{**r.__dict__, "p": r.p * 7.5}) for r in rows]
    assert score(scaled)["pa_weighted"] == pytest.approx(s["pa_weighted"], abs=TOL)
    swapped = [Row(**{**r.__dict__, "a": r.x, "x": r.a}) for r in rows]
    assert score(swapped)["pa_weighted"] == pytest.approx(-s["pa_weighted"], abs=TOL)


def test_zero_opportunity_rows_are_not_rate_observations_and_never_score():
    from padres_analytics.study.paired_score import PanelError

    with pytest.raises(PanelError):
        score([row(1, 0.31, 0.30, 0.30, 0, 0), row(2, 0.30, 0.302, 0.30, 0, 0)])
    with pytest.raises(PanelError):
        score([*golden(), row(3, 0.35, 0.30, 0.30, 0, 0)])
    zero_denominator = score([row(1, 0.31, 0.30, 0.30, 5, 0)])
    assert zero_denominator["pa_weighted"] is not None
    assert zero_denominator["denominator_weighted"] is None
    with pytest.raises(ValueError):
        score([])
    with pytest.raises(ValueError):
        score([row(1, 0.3, 0.3, 0.3, -1, 1)])


def test_crossed_bootstrap_reproduces_and_the_shared_shock_has_no_spread():
    rows = [
        row(h, 0.31, 0.30, 0.30, 50, 50, s, f"{s}-{c}")
        for h in range(4) for s in (2016, 2017) for c in (1, 2)
    ]  # fmt: skip
    one = crossed_bootstrap(rows, "season", draws=300)
    assert one == crossed_bootstrap(rows, "season", draws=300)
    assert one["interval"] == pytest.approx([10.0, 10.0])
    zero = [row(1, 0.31, 0.3, 0.3, 5, 5, 2016, "a"), row(2, 0.31, 0.3, 0.3, 5, 5, 2017, "b")]
    assert crossed_bootstrap(zero, "season", draws=200)["interval"] is None
    assert effective_weight(golden()) == pytest.approx(100**2 / (100 + 8100), abs=TOL)


def test_bands_add_up_to_g_and_split_by_season():
    rows = [
        Row(1, "c1", 2020, 0.31, 0.30, 0.30, 10, 9, 150),
        Row(2, "c1", 2020, 0.30, 0.302, 0.30, 90, 90, 300),
        Row(3, "c2", 2021, 0.32, 0.30, 0.30, 45, 45, 500),
    ]
    from padres_analytics.study.paired_score import (
        band_contributions,
        by_season,
        group_check,
        interval_score,
        leave_one_season_out,
        opportunity_mae,
        shared_shock_clearance,
    )

    g = score(rows)["pa_weighted"]
    assert sum(band_contributions(rows).values()) == pytest.approx(g, abs=TOL)
    assert set(band_contributions(rows)) == {"1-29", "30-59", "90+"}
    assert sum(band_contributions(rows, future=False).values()) == pytest.approx(g, abs=TOL)
    s = by_season(rows)
    assert s[2020] == pytest.approx(-0.8, abs=TOL) and s[2021] == pytest.approx(20.0, abs=TOL)
    loo = leave_one_season_out(rows)
    assert loo[2021] == pytest.approx(-0.8, abs=TOL)
    assert loo[2020] == pytest.approx(20.0, abs=TOL)
    assert leave_one_season_out([rows[0]])[2020] is None
    assert interval_score(0.28, 0.34, 0.30) == pytest.approx(0.06)
    assert interval_score(0.28, 0.34, 0.40) == pytest.approx(0.06 + 10 * 0.06)
    assert opportunity_mae([10, 0], [14, 3]) == pytest.approx(3.5)
    chk = group_check(rows, {1: "a", 2: "a", 3: "b"})
    assert chk["a"]["thin"] and chk["a"]["rows"] == 2 and not chk["a"]["degraded"]
    assert shared_shock_clearance() == pytest.approx(1 / 16, abs=TOL)
    with pytest.raises(ValueError):
        interval_score(1.0, 0.0, 0.5)


def test_effect_curve_names_no_winner_and_never_defaults_to_zero():
    from padres_analytics.study.paired_score import effect_curve

    out = effect_curve(1.2, (0.6, 1.8))
    assert out["approved_threshold"] is None and out["winner"] is None
    by = {r["points"]: r for r in out["curve"]}
    assert [by[t]["interval_above"] for t in (0.0, 0.5, 1.0, 2.0)] == [True, True, False, False]
    assert [by[t]["estimate_above"] for t in (0.0, 0.5, 1.0, 2.0)] == [True, True, True, False]
    assert effect_curve(None, None)["curve"][0]["estimate_above"] is None


def test_t_table_matches_scipy_and_rounds_up_between_rows():
    from padres_analytics.study.paired_score import t_quantile_975

    stats = pytest.importorskip("scipy.stats")
    for df in (1, 2, 3, 5, 10, 12, 20, 30):
        assert t_quantile_975(df) == pytest.approx(stats.t.ppf(0.975, df), abs=1e-3)
    for df in (13, 14, 17, 25, 31, 100):
        assert t_quantile_975(df) >= stats.t.ppf(0.975, df)
    assert t_quantile_975(100) == t_quantile_975(30)
    with pytest.raises(ValueError):
        t_quantile_975(0)


def _seasons(gains: list[float], per: int = 6):
    return [
        Row(h, "c", 2020 + s, 0.30 + 0.05 + g / 1000, 0.35, 0.30, 50.0, 100.0)
        for s, g in enumerate(gains)
        for h in range(per)
    ]


def test_jackknife_t_interval_uses_cluster_df_and_withholds_one_cluster():
    from padres_analytics.study.paired_score import jackknife_t_interval

    out = jackknife_t_interval(_seasons([1.0, 3.0]))
    assert out["df"] == 1 and out["t"] == 12.706 and out["g"] == pytest.approx(2.0)
    assert out["se"] == pytest.approx(1.0)
    assert out["interval"][0] == pytest.approx(2.0 - 12.706)
    assert jackknife_t_interval(_seasons([1.0]))["interval"] is None
    flat = jackknife_t_interval(_seasons([2.0, 2.0, 2.0]))
    assert flat["se"] == pytest.approx(0.0) and flat["df"] == 2


def test_two_way_uses_the_smaller_cluster_count_and_never_a_negative_variance():
    from padres_analytics.study.paired_score import jackknife_t_interval

    rows = _seasons([1.0, 3.0, 2.0, 4.0], per=3)
    out = jackknife_t_interval(rows, two_way=True)
    assert out["df"] == 2 and out["se"] >= 0.0 and out["interval"] is not None


def test_two_way_jackknife_holds_the_boundary_rate_near_nominal():
    from padres_analytics.study.stress import Scenario, clearance_rate

    sc = Scenario(hitter_sd=3.0, hitter_season_sd=2.0)
    out = clearance_rate(1.0, 1.0, 300, sc, method="jackknife_t2", centered=True)
    assert out["wilson95"][0] <= 0.05 and out["rate"] <= 0.06


def test_row_problems_flags_missing_labels_bad_numbers_and_repeats():
    from padres_analytics.study.paired_score import row_problems

    good = Row(1, "2020-0", 2020, 0.3, 0.3, 0.3, 50.0, 100.0)
    assert row_problems([good, Row(2, "2020-0", 2020, 0.3, 0.3, 0.3, 50.0, 100.0)]) == []
    assert row_problems([]) == ["no rows"]
    assert any("missing" in w for w in row_problems([Row(1, "", 2020, 0.3, 0.3, 0.3, 5.0, 1.0)]))
    nan = Row(1, "c", 2020, float("nan"), 0.3, 0.3, 5.0, 1.0)
    assert any("nonfinite" in w for w in row_problems([nan]))
    assert any(
        "nonpositive" in w for w in row_problems([Row(1, "c", 2020, 0.3, 0.3, 0.3, 0.0, 1.0)])
    )
    assert any("repeated" in w for w in row_problems([good, good]))


def test_missing_cells_names_a_missed_date():
    from padres_analytics.study.paired_score import missing_cells

    rows = [Row(1, "2020-0", 2020, 0.3, 0.3, 0.3, 50.0, 100.0)]
    assert missing_cells(rows, {(2020, "2020-0"), (2020, "2020-1")}) == [(2020, "2020-1")]
    assert missing_cells(rows, {(2020, "2020-0")}) == []


def _panel():
    return [
        Row(h, f"c{c}", 2020 + (c % 2), 0.31 + 0.002 * h, 0.30, 0.32 + 0.001 * c, 50.0 + h, 40.0)
        for h in range(4)
        for c in range(3)
    ]


def test_a_duplicated_observation_cannot_change_a_result_it_must_be_refused():
    from padres_analytics.study import paired_score as ps

    rows = _panel()
    dup = [*rows, rows[0]]
    for call in (
        lambda r: ps.score(r),
        lambda r: ps.crossed_bootstrap(r, by="season", draws=50),
        lambda r: ps.jackknife_t_interval(r),
        lambda r: ps.band_contributions(r),
        lambda r: ps.by_season(r),
        lambda r: ps.leave_one_season_out(r),
        lambda r: ps.group_check(r, {h: "g" for h in range(4)}),
    ):
        call(rows)
        with pytest.raises(ps.PanelError):
            call(dup)


@pytest.mark.parametrize(
    "bad",
    [
        Row(1, "", 2020, 0.3, 0.3, 0.3, 50.0, 40.0),
        Row(1, "c9", 2020, float("nan"), 0.3, 0.3, 50.0, 40.0),
        Row(1, "c9", 2020, 0.3, 0.3, 0.3, 0.0, 40.0),
        Row(1, "c9", 2020, 0.3, 0.3, 0.3, 50.0, -1.0),
        Row(1, "c9", 2020, 0.3, 0.3, 0.3, float("inf"), 40.0),
    ],
)
def test_invalid_rows_are_refused_at_every_scoring_entry(bad):
    from padres_analytics.study import paired_score as ps

    rows = [*_panel(), bad]
    with pytest.raises(ps.PanelError):
        ps.score(rows)
    with pytest.raises(ps.PanelError):
        ps.jackknife_t_interval(rows)


def test_an_incomplete_expected_panel_is_refused_when_the_expectation_is_given():
    from padres_analytics.study import paired_score as ps

    rows = _panel()
    expected = {(r.season, r.cutoff) for r in rows} | {(2020, "c9")}
    ps.score(rows)
    with pytest.raises(ps.PanelError):
        ps.score(rows, expected=expected)
