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


LEAGUE = {"E": "AL", "C": "AL", "W": "AL"}
DIVS = {1: "E", 2: "E", 3: "E", 4: "C", 5: "C", 6: "C", 7: "W", 8: "W", 9: "W"}


def field(w):
    from padres_analytics.study.league_sim import playoff_field

    return playoff_field(dict(zip(range(1, 10), w, strict=True)), DIVS, LEAGUE)


def test_playoff_field_has_three_winners_three_wild_cards_and_two_byes():
    out = field([95, 88, 80, 90, 87, 70, 85, 86, 60])
    assert [c for c, s in out.items() if s == "bye"] == [1, 4]
    assert sorted(c for c, s in out.items() if s in ("in", "bye")) == [1, 2, 4, 5, 7, 8]
    assert out[7] == "in" and out[3] == out[6] == out[9] == "out"


def test_ties_that_change_a_result_stay_unresolved():
    bye_tie = field([95, 70, 60, 90, 65, 62, 90, 64, 61])
    assert bye_tie[1] == "bye" and bye_tie[4] == bye_tie[7] == "unresolved"
    wc_tie = field([95, 88, 80, 90, 87, 70, 85, 86, 60])
    assert "unresolved" not in wc_tie.values()
    edge = field([95, 88, 86, 90, 87, 86, 85, 70, 60])
    assert edge[2] == edge[5] == "in" and edge[3] == edge[6] == "unresolved"
    div_tie = field([95, 95, 80, 90, 70, 60, 85, 65, 61])
    assert div_tie[1] == div_tie[2] == "unresolved"


def test_playoff_statuses_sum_to_one_per_club():
    out = simulate(season(), {}, DIV, 200, "s", {"W": "NL", "E": "NL"})
    for c in DIV:
        assert sum(out.playoffs[c].values()) == 200


def test_head_to_head_splits_a_tie_and_unsplit_ties_stay_unresolved():
    from padres_analytics.study.league_sim import playoff_field

    wins = dict(zip(range(1, 10), [95, 70, 60, 90, 65, 62, 90, 64, 61], strict=True))
    split = playoff_field(wins, DIVS, LEAGUE, {(4, 7): 5, (7, 4): 2})
    assert split[1] == split[4] == "bye" and split[7] == "in"
    flat = playoff_field(wins, DIVS, LEAGUE, {(4, 7): 3, (7, 4): 3})
    assert flat[4] == flat[7] == "unresolved"
    assert playoff_field(wins, DIVS, LEAGUE)[4] == "unresolved"


def test_head_to_head_orders_three_tied_clubs_or_gives_up():
    from padres_analytics.study.league_sim import _h2h_order

    h = {(1, 2): 4, (2, 1): 1, (1, 3): 4, (3, 1): 1, (2, 3): 3, (3, 2): 2}
    assert _h2h_order([1, 2, 3], h) == [1, 2, 3]
    assert _h2h_order([1, 2, 3], {(1, 2): 1, (2, 1): 1}) is None
    assert _h2h_order([1, 2], None) is None


def test_simulated_games_feed_head_to_head():
    out = simulate(season(), {}, DIV, 50, "s", {"W": "NL", "E": "NL"}, h2h={})
    for c in DIV:
        assert sum(out.playoffs[c].values()) == 50
