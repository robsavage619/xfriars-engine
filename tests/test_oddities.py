from __future__ import annotations

import random
from datetime import UTC, datetime

from padres_analytics.study.oddities import SYNODIC_DAYS, bh, moon_age, permutation_p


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
