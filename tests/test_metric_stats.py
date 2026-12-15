from __future__ import annotations

import numpy as np
import pytest

from padres_analytics.detect import metric_stats as ms


def rng(seed=1):
    return np.random.Generator(np.random.PCG64(seed))


def test_weighted_corr_matches_numpy_and_refuses_undefined_cases():
    g = rng()
    x = g.normal(size=200)
    y = 0.5 * x + g.normal(size=200)
    assert ms.weighted_corr(x, y) == pytest.approx(np.corrcoef(x, y)[0, 1])
    for bad in (
        lambda: ms.weighted_corr([1, 1, 1], [1, 2, 3]),
        lambda: ms.weighted_corr([1, 2], [1, 2]),
        lambda: ms.weighted_corr([1, 2, 3], [1, 2, 3], [1, 0, 1]),
        lambda: ms.weighted_corr([1, 2, float("nan")], [1, 2, 3]),
    ):
        with pytest.raises(ValueError):
            bad()


def test_persistence_recovers_a_known_year_to_year_correlation_inside_its_interval():
    g = rng(2)
    skill = g.normal(size=600)
    now = skill + g.normal(scale=0.8, size=600)
    nxt = skill + g.normal(scale=0.8, size=600)
    true_r = 1 / (1 + 0.64)
    out = ms.persistence(now, nxt, draws=500)
    lo, hi = out["ci95"]
    assert lo <= true_r <= hi and out["n"] == 600
    assert out == ms.persistence(now, nxt, draws=500)


def test_split_half_applies_spearman_brown_and_floors_at_zero():
    out = ms.split_half([1, 2, 3, 4, 5], [1.1, 2.1, 2.9, 4.2, 4.8])
    assert out["reliability"] == pytest.approx(2 * out["half_r"] / (1 + out["half_r"]))
    flat = ms.split_half([1, 2, 3, 4, 5], [5, 3, 4, 1, 2])
    assert flat["half_r"] < 0 and flat["reliability"] == 0.0


def _panel(n=800):
    g = rng(3)
    base, real, junk = g.normal(size=(3, n))
    y = base + 0.7 * real + g.normal(scale=0.7, size=n)
    return np.column_stack([base, real, junk]), y


def test_a_truly_informative_candidate_gains_on_held_out_rows_and_noise_does_not():
    x, y = _panel(1600)
    tr, te = slice(0, 800), slice(800, 1600)
    real = ms.held_out_gain(x[tr], y[tr], x[te], y[te], [0], [1], draws=500)
    junk = ms.held_out_gain(x[tr], y[tr], x[te], y[te], [0], [2], draws=500)
    assert real["ci95"][0] > 0 and real["gain"] > 0.2
    assert junk["ci95"][0] <= 0 <= junk["ci95"][1] or abs(junk["gain"]) < 0.01


def test_group_bootstrap_widens_the_interval_when_rows_repeat_a_unit():
    g = rng(5)
    n = 300
    unit = g.normal(size=n)
    x = np.column_stack([np.zeros(n * 4), np.repeat(unit, 4)])
    y = np.repeat(unit, 4) * 0.2 + g.normal(size=n * 4)
    ids = np.repeat(np.arange(n), 4)
    tr, te = slice(0, 600), slice(600, 1200)
    rows = ms.held_out_gain(x[tr], y[tr], x[te], y[te], [0], [1], draws=400)
    cl = ms.held_out_gain(x[tr], y[tr], x[te], y[te], [0], [1], draws=400, groups=ids[te])
    assert cl["gain"] == pytest.approx(rows["gain"])
    assert cl["ci95"][1] - cl["ci95"][0] > rows["ci95"][1] - rows["ci95"][0]


def test_reliability_curve_rises_with_sample_size_and_matches_theory():
    g = rng(7)
    p = np.clip(g.normal(0.10, 0.04, size=400), 0.01, 0.4)
    series = [(g.random(300) < q).astype(float) for q in p]
    curve = ms.reliability_curve(series, [40, 100, 300], splits=20)
    rel = [c["reliability"] for c in curve]
    assert rel[0] < rel[1] < rel[2]
    var_true = np.var(p)
    var_noise = np.mean(p * (1 - p))
    theory = var_true / (var_true + var_noise / 100)
    assert abs(rel[1] - theory) < 0.08


def test_persistence_by_player_widens_the_interval_when_players_repeat():
    g = rng(11)
    n = 150
    skill = np.repeat(g.normal(size=n), 4)
    a = skill + g.normal(scale=0.5, size=n * 4)
    b = skill + g.normal(scale=0.5, size=n * 4)
    ids = np.repeat(np.arange(n), 4)
    rows = ms.persistence(a, b, draws=300)
    cl = ms.persistence(a, b, draws=300, groups=ids)
    assert cl["r"] == rows["r"]
    assert cl["ci95"][1] - cl["ci95"][0] > rows["ci95"][1] - rows["ci95"][0]
