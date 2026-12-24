from __future__ import annotations

import numpy as np
import pytest

from padres_analytics.study.neighbor_control import Comparison, Games, compare

HIM, HIS_CLUB, CUT = 0, 0, 40
SPANS = ((0, CUT - 1), (CUT, 79))


def league(seed: int = 1, *, own=0.0, ruler=0.0, club=0.0) -> Games:
    """Six clubs of nine play 80 days; everything added from day 40. He is player 0."""
    rng = np.random.default_rng(seed)
    level, rows = rng.normal(70, 2, 54), []
    for day in range(80):
        order = rng.permutation(6)
        for k, (home, road) in enumerate(order.reshape(-1, 2)):
            night = rng.normal(0, 0.3)
            for side in (home, road):
                for p in range(side * 9, side * 9 + 9):
                    late = day >= CUT
                    add = late * (own * (p == HIM) + ruler + club * (side == HIS_CLUB))
                    n = rng.integers(4, 10)
                    value = level[p] + night + add + rng.normal(0, 5.5 / np.sqrt(n))
                    rows.append((p, day * 10 + k, day, side, side == road, value, n))
    return Games(*(np.array(c) for c in zip(*rows, strict=True)))


def look(**kw: float) -> list[Comparison]:
    return [compare(league(s, **kw), HIM, *SPANS) for s in range(6)]


def left(cs: list[Comparison]) -> float:
    return float(np.mean([c.adjusted for c in cs if c.adjusted is not None]))


def test_a_ruler_that_moved_for_everyone_is_not_his_change() -> None:
    cs = look(ruler=1.0)
    assert np.mean([c.shift for c in cs]) > 0.7
    assert abs(left(cs)) < 0.35
    assert all(any("moved too" in w for w in c.warnings) for c in cs)


def test_his_own_change_survives_on_the_day_the_ruler_moved() -> None:
    assert left(look(own=1.5, ruler=1.0)) == pytest.approx(left(look(ruler=1.0)) + 1.5, abs=1e-6)


def test_his_own_change_never_enters_the_comparison() -> None:
    for quiet, moved in zip(look(), look(own=5.0), strict=True):
        assert moved.others == quiet.others
        assert moved.shift == pytest.approx(quiet.shift + 5.0)


def test_a_club_that_moved_alone_is_said_to_have() -> None:
    cs = look(club=1.5)
    assert np.mean([any("opponents did not" in w for w in c.warnings) for c in cs]) > 0.8
    assert not any(any("opponents did not" in w for w in c.warnings) for c in look(ruler=1.0))


def test_games_after_the_span_change_nothing() -> None:
    g = league()
    later = g.value.copy()
    later[g.day > 60] += 9
    a, b = (
        compare(Games(**{**vars(g), "value": v}), HIM, SPANS[0], (CUT, 60))
        for v in (g.value, later)
    )
    assert a == b


def test_too_few_others_gives_no_adjusted_answer() -> None:
    g = league(ruler=1.0)
    c = compare(g.only(g.player < 6), HIM, *SPANS)
    assert c.adjusted is None
    assert "cannot be told" in c.warnings[0]
