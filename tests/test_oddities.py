from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta

import pytest

from padres_analytics.study import oddities
from padres_analytics.study.oddities import (
    SYNODIC_DAYS,
    Game,
    bh,
    link_games,
    moon_age,
    parse_games,
    permutation_p,
    scan,
)


def test_moon_age_matches_a_known_full_moon() -> None:
    # Full moon: 2024-01-25 17:54 UTC.
    age = moon_age(datetime(2024, 1, 25, 17, 54, tzinfo=UTC))
    assert abs(age - SYNODIC_DAYS / 2) < 1.0


def test_bh_matches_hand_computed_q_values() -> None:
    assert [round(q, 3) for q in bh([0.01, 0.04, 0.03, 0.5])] == [0.04, 0.053, 0.053, 0.5]


def test_permutation_p_separates_signal_from_noise() -> None:
    rng = random.Random(1)
    labels = [i % 2 == 0 for i in range(80)]
    strata: list[tuple[object, ...]] = [(i // 40,) for i in range(80)]
    signal = [5.0 if x else 0.0 for x in labels]
    flat = [1.0] * 80
    assert permutation_p(labels, signal, strata, rng, 500) < 0.01
    assert permutation_p(labels, flat, strata, rng, 500) > 0.9


def test_parse_games_keeps_a_venue_the_feed_leaves_without_coordinates() -> None:
    game = {
        "gamePk": 1,
        "gameDate": "2023-04-29T20:05:00Z",
        "status": {"codedGameState": "F"},
        "teams": {
            "home": {"team": {"id": 137}, "score": 2},
            "away": {"team": {"id": 135}, "score": 6},
        },
        "venue": {
            "id": 5340,
            "location": {"city": "Mexico City"},
            "timeZone": {"id": "America/Mexico_City"},
        },
    }
    [g] = parse_games({"dates": [{"games": [game]}]}, 2023)
    assert g.elevation >= 5000
    assert round(g.lat) == 19


def _game(pk: int, start: datetime, runs: int = 4) -> Game:
    return Game(
        pk=pk, season=start.year, start=start, home=True, opponent=109, day=False, temp=70,
        wind="", condition="", lat=32.7, lon=-117.2, tz="America/Los_Angeles", elevation=15,
        runs_for=runs, runs_against=3, series_game=1, games_in_series=3, doubleheader=False,
    )  # fmt: skip


def test_a_day_game_after_a_west_coast_night_game_is_no_days_off() -> None:
    night = _game(1, datetime(2024, 5, 2, 2, 10, tzinfo=UTC))  # 7:10 p.m. on May 1
    day = _game(2, datetime(2024, 5, 2, 20, 10, tzinfo=UTC))  # 1:10 p.m. on May 2
    assert link_games([night, day])[1].rest_days == 0


def test_a_resumed_game_counts_once() -> None:
    game = {
        "gamePk": 1, "gameDate": "2021-07-17T23:05:00Z", "status": {"codedGameState": "F"},
        "teams": {"home": {"team": {"id": 120}, "score": 4},
                  "away": {"team": {"id": 135}, "score": 10}},
        "venue": {"id": 1, "timeZone": {"id": "America/New_York"},
                  "location": {"defaultCoordinates": {"latitude": 38.9, "longitude": -77.0}}},
    }  # fmt: skip
    again = {**game, "gameDate": "2021-07-18T17:05:00Z", "resumedFrom": "2021-07-17T23:05:00Z"}
    assert len(parse_games({"dates": [{"games": [game, again]}]}, 2021)) == 1


def test_the_search_penalty_covers_every_outcome(monkeypatch: pytest.MonkeyPatch) -> None:
    ps = iter([0.01] + [0.9] * 500)
    monkeypatch.setattr(oddities, "CONDITIONS", [("odd", lambda g: g.pk % 2 == 1)])
    monkeypatch.setattr(oddities, "permutation_p", lambda *a: next(ps))
    start = datetime(2015, 4, 5, 20, tzinfo=UTC)
    games = [_game(i, start + timedelta(days=i % 150)) for i in range(150)]
    results = scan(games, n_perm=1)
    assert len(results) == len(oddities.OUTCOMES)  # opening week has too few games
    assert min(r.q for r in results) == pytest.approx(0.01 * len(results))
