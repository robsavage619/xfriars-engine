from __future__ import annotations

import pytest

from padres_analytics.study.half_inning import (
    EVENTS,
    STATES,
    KernelError,
    expected_runs,
    simulate,
    transition,
)


def test_fixtures_from_the_plan():
    assert expected_runs({"out": 1.0}) == pytest.approx(0.0, abs=1e-10)
    assert expected_runs({"out": 0.75, "hr": 0.25}) == pytest.approx(1.0, abs=1e-10)
    with pytest.raises(KernelError, match="absorbed"):
        expected_runs({"walk": 1.0})
    with pytest.raises(KernelError):
        expected_runs({"out": 0.5, "hr": 0.4})
    with pytest.raises(KernelError):
        expected_runs({"steal": 1.0})


def test_runner_rules():
    assert transition((1, 1, 1, 0), "hr") == ((0, 0, 0, 0), 4)
    assert transition((1, 1, 1, 1), "walk") == ((1, 1, 1, 1), 1)
    assert transition((1, 0, 1, 0), "walk") == ((1, 1, 1, 0), 0)
    assert transition((0, 1, 0, 0), "walk") == ((1, 1, 0, 0), 0)
    assert transition((0, 0, 0, 2), "out") == (None, 0)
    assert transition((0, 1, 1, 0), "single") == ((1, 0, 1, 0), 1)


def test_every_event_conserves_runners_in_every_state():
    for s in STATES:
        for ev in EVENTS:
            nxt, runs = transition(s, ev)
            if ev == "out":
                assert runs == 0
            else:
                assert nxt is not None and sum(s[:3]) + 1 == sum(nxt[:3]) + runs


def test_analytic_matches_a_fresh_seed_simulation():
    kernel = {"out": 0.68, "walk": 0.08, "single": 0.15, "double": 0.05, "hr": 0.04}
    runs = simulate(kernel, 60_000, seed=20261216)
    mean = sum(runs) / len(runs)
    var = sum((r - mean) ** 2 for r in runs) / (len(runs) - 1)
    assert abs(mean - expected_runs(kernel)) < 4 * (var / len(runs)) ** 0.5
