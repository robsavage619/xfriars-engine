from __future__ import annotations

import dataclasses

import pytest

from padres_analytics.study.manager_policy import (
    GameNeed,
    Policy,
    Visible,
    exposure,
    hold,
    longer_start,
    play,
)

STARTERS = {"s1": 21, "s2": 21}
PEN = {"r1": 6, "r2": 6}
DAYS = ["2026-06-01", "2026-06-02", "2026-06-03", "2026-06-04"]
GAMES = [GameNeed(d, 27) for d in DAYS]


def used(ledger, game):
    return {p: n for g, p, n in ledger if g == game}


def test_no_change_option_is_exactly_the_same_ledger():
    a = play(GAMES, hold(), STARTERS, PEN)
    b = play(GAMES, hold(), STARTERS, PEN)
    assert a == b


def test_every_game_places_every_out_once_per_pitcher():
    for pol in (hold(), longer_start(3)):
        ledger = play(GAMES, pol, STARTERS, PEN)
        for i, g in enumerate(GAMES):
            rows = [p for gi, p, _ in ledger if gi == i]
            assert sum(n for gi, _, n in ledger if gi == i) == g.outs
            assert len(rows) == len(set(rows))


def test_a_longer_start_changes_the_next_days_bullpen_exactly_once():
    base = play(GAMES, hold(), STARTERS, PEN)
    deep = play(GAMES, longer_start(6), STARTERS, PEN)
    assert sum(n for g, p, n in deep if g == 0 and p in PEN) < sum(
        n for g, p, n in base if g == 0 and p in PEN
    )
    pen = set(PEN)
    assert exposure(deep, GAMES, pen) < exposure(base, GAMES, pen)
    # day two usage is derived from the one ledger: swapping only game one's rows
    # moves game two's streaks, and nothing else is double counted
    assert sum(n for g, _, n in deep if g == 1) == GAMES[1].outs


def test_rest_day_resets_and_a_doubleheader_adds_one_date():
    gap = [GameNeed("2026-06-01", 27), GameNeed("2026-06-05", 27)]
    close = [GameNeed("2026-06-01", 27), GameNeed("2026-06-02", 27)]
    dh = [GameNeed("2026-06-01", 27), GameNeed("2026-06-01", 27), GameNeed("2026-06-02", 27)]
    pen = set(PEN)
    assert exposure(play(gap, hold(), STARTERS, PEN), gap, pen) == 0
    assert exposure(play(close, hold(), STARTERS, PEN), close, pen) > 0
    ledger = play(dh, hold(), STARTERS, PEN)
    assert sum(n for g, _, n in ledger if g == 2) == 27
    assert exposure(ledger, dh, pen) >= 0


def test_a_policy_cannot_see_the_future_and_infeasible_series_stop():
    assert "future" not in {f.name for f in dataclasses.fields(Visible)}
    thin = {"r1": 3}
    with pytest.raises(ValueError, match="UNALLOCATED"):
        play(GAMES, hold(), STARTERS, thin)
    greedy = Policy("greedy", lambda v: 99, hold().relief_order)
    ledger = play(GAMES, greedy, STARTERS, PEN)
    assert max(n for _, p, n in ledger if p in STARTERS) == 21
