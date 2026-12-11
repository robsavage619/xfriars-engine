from __future__ import annotations

import random
from datetime import UTC, datetime

from padres_analytics.study.oddities import (
    SYNODIC_DAYS,
    bh,
    moon_age,
    parse_games,
    permutation_p,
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
