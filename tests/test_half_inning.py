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


def test_shrinkage_blends_counts_and_prior_and_refuses_zero_support():
    from padres_analytics.study.half_inning import KernelError, shrunk_kernel

    q = {"out": 0.7, "walk": 0.1, "single": 0.1, "double": 0.05, "triple": 0.0, "hr": 0.05}
    k = shrunk_kernel({"out": 6, "hr": 2}, q, 10.0)
    assert sum(k.values()) == pytest.approx(1.0)
    assert k["out"] == pytest.approx((6 + 7) / 18) and k["hr"] == pytest.approx((2 + 0.5) / 18)
    assert k["triple"] == 0.0
    assert shrunk_kernel({}, q, 5.0) == pytest.approx(q)
    with pytest.raises(KernelError):
        shrunk_kernel({}, q, 0.0)
    with pytest.raises(KernelError):
        shrunk_kernel({"bunt": 1}, q, 1.0)


def test_kappa_trusts_the_prior_when_folds_are_noisy_and_the_counts_when_stable():
    from padres_analytics.study.half_inning import choose_kappa

    q = {"out": 0.7, "walk": 0.1, "single": 0.1, "double": 0.05, "triple": 0.0, "hr": 0.05}
    stable = [{"out": 70, "walk": 10, "single": 10, "double": 5, "hr": 5}] * 4
    assert choose_kappa(stable, q, (0.0, 1.0, 1000.0)) in (0.0, 1.0)
    flip = [{"out": 10}, {"walk": 10}, {"out": 10}, {"walk": 10}]
    assert choose_kappa(flip, q, (0.0, 1000.0)) == 1000.0


def test_the_next_batter_carries_across_innings():
    from padres_analytics.study.half_inning import KernelError, lineup_game

    outs = {"out": 1.0}
    runs, pa = lineup_game([outs] * 9, 3, 1)
    assert runs == 0 and pa == [1] * 9
    runs, pa = lineup_game([outs] * 9, 4, 1)
    assert pa == [2, 2, 2, 1, 1, 1, 1, 1, 1] and sum(pa) == 12
    hr = {"hr": 1.0, "out": 0.0}
    with pytest.raises(KernelError):
        lineup_game([hr] * 9, 1, 1)


def test_non_pa_events_follow_the_stated_rules():
    from padres_analytics.study.half_inning import KernelError, non_pa_transition

    assert non_pa_transition((1, 1, 1, 0), "wild_pitch") == ((0, 1, 1, 0), 1)
    assert non_pa_transition((1, 0, 0, 1), "steal_second") == ((0, 1, 0, 1), 0)
    assert non_pa_transition((1, 0, 1, 1), "caught_stealing_second") == ((0, 0, 1, 2), 0)
    assert non_pa_transition((1, 0, 0, 2), "caught_stealing_second") == (None, 0)
    for state, event in [((0, 0, 0, 0), "wild_pitch"), ((0, 0, 0, 0), "steal_second"),
                         ((1, 1, 0, 0), "steal_second"), ((1, 0, 0, 0), "balk")]:  # fmt: skip
        with pytest.raises(KernelError):
            non_pa_transition(state, event)


def test_non_pa_events_conserve_runners():
    from itertools import product

    from padres_analytics.study.half_inning import STATES, KernelError, non_pa_transition

    for st, ev in product(STATES, ("wild_pitch", "steal_second")):
        try:
            nxt, runs = non_pa_transition(st, ev)
        except KernelError:
            continue
        assert nxt is not None
        assert sum(st[:3]) == sum(nxt[:3]) + runs


def test_walk_off_stops_the_count_at_the_winning_run():
    from padres_analytics.study.half_inning import walk_off_runs

    assert walk_off_runs(0, 4) == 1  # tied, grand slam: only the winning run counts
    assert walk_off_runs(2, 4) == 3  # down two, ties then wins on the third
    assert walk_off_runs(3, 1) == 1  # still behind: all runs count
    assert walk_off_runs(-1, 2) == 0  # already ahead: no further play
    with pytest.raises(ValueError):
        walk_off_runs(0, -1)
