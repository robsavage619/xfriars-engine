from __future__ import annotations

import pytest

from padres_analytics.study import forecast_seal as fs

LEAGUE = 0.315


HIST = ((0.0, 0.3, 0.3),) * 3


def top(pool, league=LEAGUE):
    out = fs.lists(pool, league)
    assert out is not None
    return out


def hitters(n=14):
    return [
        fs.Hitter(i, 0.250 + i * 0.001, 0.260 + (n - i) * 0.001, 100.0 + i, HIST)
        for i in range(1, n + 1)
    ]


def test_lists_are_ordered_tiebroken_and_sized_ten():
    out = top(hitters())
    assert all(len(v) == 10 for v in out.values())
    assert out["actual"][0] == 14 and out["expected"][0] == 1
    tied = [fs.Hitter(i, 0.3, 0.3, 10.0, HIST) for i in (7, 3, 5, 9, 1, 2, 4, 6, 8, 10, 11)]
    assert top(tied)["actual"] == list(range(1, 11))


def test_small_pool_records_no_decision_and_above_mean_hitters_are_not_eligible():
    assert fs.lists(hitters(9), LEAGUE) is None
    mixed = [*hitters(10), fs.Hitter(99, 0.400, 0.400, 900.0, HIST)]
    assert 99 not in top(mixed)["actual"]


def test_a_later_row_cannot_move_a_sealed_list():
    base = hitters()
    sealed = fs.seal("2026-06-01", top(base))
    later = [fs.Hitter(h.id, h.actual, h.expected, h.trailing_pa, HIST) for h in base]
    assert fs.seal("2026-06-01", top(later)) == sealed
    moved = [*base[:-1], fs.Hitter(14, 0.2, 0.3, 500.0, HIST)]
    assert fs.seal("2026-06-01", top(moved)) != sealed


def test_multiyear_formula_and_missing_history_blocks():
    h = fs.Hitter(
        1, 0.3, 0.3, 1.0, ((600.0, 0.330, 0.320), (600.0, 0.310, 0.320), (100.0, 0.340, 0.310))
    )
    num = 1 * 600 * 0.010 + 2 * 600 * -0.010 + 3 * 100 * 0.030
    den = 600 + 1200 + 300
    assert fs.multiyear(h, 0.315) == pytest.approx(0.315 + num / (660 + den), abs=1e-12)
    assert fs.multiyear(fs.Hitter(2, 0.3, 0.3, 1.0, HIST), 0.315) == 0.315
    with pytest.raises(ValueError, match="lacks verified history"):
        fs.multiyear(fs.Hitter(3, 0.3, 0.3, 1.0, ()), 0.315)


def test_hits_gain_and_the_plan_example():
    out = {i: (80.0, 0.330) for i in range(1, 11)}
    out[3] = (40.0, 0.400)
    out[4] = (80.0, 0.300)
    assert fs.hits(list(range(1, 11)), out, 0.315) == 8
    with pytest.raises(ValueError, match="no verified outcome"):
        fs.hits([1, 99], out, 0.315)
    cand = [1, 2, 3, 4, 5, 6, 7, 8, 11, 12]
    base = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
    cmp = fs.comparison(cand, base)
    assert cmp == {"shared": [1, 2, 3, 4, 5, 6, 7, 8], "gained": [11, 12], "displaced": [9, 10]}
    assert fs.mean_gain([(8, 7), (6, 6)]) == pytest.approx(0.5)
    assert fs.mean_gain([(5, 5)]) == 0.0
    with pytest.raises(ValueError):
        fs.mean_gain([])


def test_a_repeated_name_is_refused_not_counted_again():
    out = {i: (80.0, 0.330) for i in range(1, 11)}
    assert fs.hits(list(range(1, 11)), out, 0.315) == 10
    with pytest.raises(ValueError, match="repeated"):
        fs.hits([1] * 10, out, 0.315)


@pytest.mark.parametrize(
    "unknown",
    [(None, 0.330), (90.0, None), (float("nan"), 0.330), (90.0, float("nan"))],
)
def test_an_unknown_outcome_blocks_instead_of_counting_as_a_miss(unknown):
    out = {i: (80.0, 0.330) for i in range(1, 11)}
    out[5] = unknown
    with pytest.raises(ValueError, match="unverified outcome"):
        fs.hits(list(range(1, 11)), out, 0.315)


def test_verified_zero_or_low_opportunity_is_a_missed_slot_not_a_block():
    out: dict[int, tuple[float | None, float | None]] = {i: (80.0, 0.330) for i in range(1, 11)}
    out[5] = (0.0, None)
    out[6] = (59.0, None)
    out[7] = (30.0, 0.500)
    assert fs.hits(list(range(1, 11)), out, 0.315) == 7
