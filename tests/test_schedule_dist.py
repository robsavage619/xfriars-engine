from __future__ import annotations

import math
import random

import pytest

from padres_analytics.study.schedule_dist import (
    TOL,
    moments,
    series_win_probability,
    shifted_mixture,
    tail,
    win_distribution,
)


def test_two_games_and_conservation():
    d = win_distribution([0.6, 0.4])
    assert d == pytest.approx([0.24, 0.52, 0.24], abs=TOL)
    probs = [0.55, 0.3, 0.8, 0.5, 0.65] * 12
    d = win_distribution(probs)
    mean, var = moments(d)
    assert sum(d) == pytest.approx(1.0, abs=TOL)
    assert mean == pytest.approx(sum(probs), abs=1e-9)
    assert var == pytest.approx(sum(p * (1 - p) for p in probs), abs=1e-9)


def test_identical_probabilities_match_the_binomial():
    n, p = 78, 0.5
    d = win_distribution([p] * n)
    for k in (0, 30, 39, 78):
        assert d[k] == pytest.approx(math.comb(n, k) * p**k * (1 - p) ** (n - k), abs=1e-12)


def test_best_of_three_and_order_dependence():
    assert series_win_probability([0.6] * 3, 2) == pytest.approx(3 * 0.36 - 2 * 0.216, abs=TOL)
    assert series_win_probability([0.9, 0.5, 0.1], 2) == pytest.approx(0.5, abs=TOL)
    with pytest.raises(ValueError):
        series_win_probability([0.5], 2)


def test_persistent_shift_keeps_the_mean_and_fattens_the_tail():
    probs = [0.5] * 78
    fixed = win_distribution(probs)
    mix = shifted_mixture(probs, [0.05, -0.05], [0.5, 0.5])
    assert moments(mix)[0] == pytest.approx(moments(fixed)[0], abs=1e-9)
    assert moments(mix)[1] - moments(fixed)[1] == pytest.approx(78 * 77 * 0.05**2, abs=1e-9)
    assert tail(mix, 50) > tail(fixed, 50)
    with pytest.raises(ValueError):
        shifted_mixture([0.99], [0.05], [1.0])
    with pytest.raises(ValueError):
        shifted_mixture(probs, [0.0], [0.5])


def test_fresh_seed_simulation_agrees_within_monte_carlo_error():
    probs = [0.45, 0.55, 0.6, 0.5, 0.35] * 6
    exact = tail(win_distribution(probs), 16)
    rng = random.Random(20261216)
    n = 40000
    hits = sum(sum(rng.random() < p for p in probs) >= 16 for _ in range(n))
    se = math.sqrt(exact * (1 - exact) / n)
    assert abs(hits / n - exact) < 4 * se
