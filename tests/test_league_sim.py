from __future__ import annotations

import math

import pytest

from padres_analytics.study.league_sim import Game, simulate
from padres_analytics.study.schedule_dist import tail, win_distribution

DIV = {1: "W", 2: "W", 3: "E", 4: "E"}


def season():
    pairs = ((1, 2), (2, 1), (3, 4), (4, 3), (1, 3), (3, 1), (2, 4), (4, 2)) * 5
    return [Game(pk, h, a, 0.55) for pk, (h, a) in enumerate(pairs, start=1)]


def test_conservation_and_division_probabilities_sum_to_one():
    out = simulate(season(), {}, DIV, 400, "s")
    for counts in out.division_first.values():
        assert sum(counts.values()) == 400
    for c in DIV:
        assert sum(out.wins[c].values()) == 400


def test_order_of_games_and_clubs_cannot_change_a_result():
    g = season()
    a = simulate(g, {}, DIV, 100, "s")
    b = simulate(g[::-1], {}, {k: DIV[k] for k in (4, 3, 2, 1)}, 100, "s")
    assert a == b


def test_one_club_agrees_with_the_exact_distribution_within_monte_carlo_error():
    g = season()
    probs = [x.p_home if x.home == 1 else 1 - x.p_home for x in g if 1 in (x.home, x.away)]
    # the club's games are not independent of the other clubs' only through shared
    # outcomes of other games, so its own marginal is exact
    exact = tail(win_distribution(probs), 12)
    n = 3000
    out = simulate(g, {}, DIV, n, "fresh")
    hit = sum(m for k, m in out.wins[1].items() if k >= 12) / n
    assert abs(hit - exact) < 4 * math.sqrt(exact * (1 - exact) / n)


def test_bad_inputs_are_refused():
    g = season()
    with pytest.raises(ValueError, match="duplicate"):
        simulate([g[0], g[0]], {}, DIV, 1, "s")
    with pytest.raises(ValueError, match="division"):
        simulate(g, {}, {1: "W"}, 1, "s")
    with pytest.raises(ValueError, match="bad game"):
        simulate([Game(1, 1, 2, 1.5)], {}, DIV, 1, "s")
