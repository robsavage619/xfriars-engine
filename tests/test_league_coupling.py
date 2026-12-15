from __future__ import annotations

import pytest

from padres_analytics.study.league_coupling import Contrast, CouplingError, apply
from padres_analytics.study.league_sim import Game, simulate

DIV = {1: "W", 2: "W", 3: "E", 4: "E"}
PAIRS = ((1, 2), (2, 1), (3, 4), (4, 3), (1, 3), (3, 1), (2, 4), (4, 2)) * 5
GAMES = [Game(pk, h, a, 0.5) for pk, (h, a) in enumerate(PAIRS, start=1)]
HOME1 = [g.pk for g in GAMES if g.home == 1]


def mean_wins(out, club):
    return sum(k * m for k, m in out.wins[club].items()) / out.draws


def test_no_change_gives_exactly_zero_paired_gain():
    same, _ = apply(GAMES, [Contrast(pk, 0.55, 0.55) for pk in HOME1], validated=True)
    assert simulate(same, {}, DIV, 200, "s") == simulate(GAMES, {}, DIV, 200, "s")


def test_increment_moves_both_clubs_and_conserves_wins():
    new, adj = apply(GAMES, [Contrast(pk, 0.5, 0.6) for pk in HOME1], validated=True)
    assert adj == frozenset(HOME1)
    assert all(a.p_home > b.p_home for a, b in zip(new, GAMES, strict=True) if a.pk in adj)
    assert all(a == b for a, b in zip(new, GAMES, strict=True) if a.pk not in adj)
    n = 2000
    base, act = simulate(GAMES, {}, DIV, n, "s"), simulate(new, {}, DIV, n, "s")
    gain = mean_wins(act, 1) - mean_wins(base, 1)
    assert 0 < gain < len(HOME1)
    others = sum(mean_wins(act, c) - mean_wins(base, c) for c in (2, 3, 4))
    assert gain + others == pytest.approx(0.0, abs=1e-9)
    assert others < 0


def test_refusals():
    ok = [Contrast(1, 0.5, 0.6)]
    with pytest.raises(CouplingError, match="not validated"):
        apply(GAMES, ok, validated=False)
    with pytest.raises(CouplingError, match="not in the schedule"):
        apply(GAMES, [Contrast(999, 0.5, 0.6)], validated=True)
    with pytest.raises(CouplingError, match="duplicate"):
        apply(GAMES, ok + ok, validated=True)
    _, adj = apply(GAMES, ok, validated=True)
    with pytest.raises(CouplingError, match="second increment"):
        apply(GAMES, ok, validated=True, adjusted=adj)
    for bad in (0.0, 1.0):
        with pytest.raises(CouplingError, match="outside"):
            apply(GAMES, [Contrast(1, 0.5, bad)], validated=True)
