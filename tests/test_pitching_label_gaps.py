"""Two ways a filed pitch name can mislead the shipped detectors. Every pitcher here is made up.

A fastball that slows on the day it is renamed has no single name with outings on both sides, and
two pitches filed as one from some day on look like more use of that one.
"""

from __future__ import annotations

from datetime import date, timedelta

import duckdb
import pytest

from padres_analytics.detect.pitching_change import (
    FastballVeloChangeDetector,
    PitchMixChangeDetector,
)
from padres_analytics.storage.schemas import initialize

OPENING, GAMES, CHANGE = date(2026, 4, 1), 24, 12
Arsenal = dict[str, tuple[float, float, float, int]]  # speed, side and rise in feet, pitches


def _run(detector, before: Arsenal, after: Arsenal, called: dict[str, str]) -> list[dict]:
    """Facts reported for one pitcher whose arsenal, or its names, change from the 13th outing."""
    conn = duckdb.connect()
    initialize(conn)
    conn.execute(
        "CREATE TABLE team_rosters (team_id INT, season INT, roster_type VARCHAR, "
        "player_id INT, player_name VARCHAR, position_code VARCHAR, status VARCHAR)"
    )
    conn.execute("INSERT INTO team_rosters VALUES (135, 2026, '40Man', 1, 'A, B', 'P', 'Active')")
    rows = []
    for g in range(GAMES):
        n = 0
        for kind, (speed, side, rise, count) in (after if g >= CHANGE else before).items():
            name = called.get(kind, kind) if g >= CHANGE else kind
            for _ in range(count):
                n += 1
                move = (side + (n % 3 - 1) * 0.15, rise + (n % 7 - 3) * 0.1)
                day = OPENING + timedelta(days=5 * g)
                rows.append((day, g + 1, n, name, speed + (n % 5 - 2) * 0.6, *move))
    conn.executemany(
        "INSERT INTO statcast_pitches (pitcher_id, pitcher_name, season, game_type, at_bat_number, "
        "description, game_date, game_pk, pitch_number, pitch_type, release_speed, pfx_x, pfx_z) "
        "VALUES (1, 'A, B', 2026, 'R', 1, 'ball', ?, ?, ?, ?, ?, ?, ?)",
        rows,
    )
    found = detector.run(conn, OPENING + timedelta(days=5 * (GAMES - 1)))
    return [c.facts_json["facts"] for c in found]


FASTBALL: Arsenal = {"FF": (95, -0.6, 1.3, 40), "SL": (86, 0.4, 0.2, 25)}
SLOWER = FASTBALL | {"FF": (93, -0.6, 1.3, 40)}
BREAKING: Arsenal = {
    "FF": (95, -0.6, 1.3, 40),
    "SL": (86, 0.3, 0.2, 18),
    "ST": (82, 1.1, 0.1, 14),
}


def test_a_fastball_that_slows_is_reported() -> None:
    (f,) = _run(FastballVeloChangeDetector(), FASTBALL, SLOWER, {})
    assert f["direction"] == "down" and f["delta_mph"] == 2.0


@pytest.mark.xfail(
    strict=True, reason="known gap: a rename on the day of the slowdown hides it"
)
def test_a_fastball_that_slows_the_day_it_is_renamed_is_reported() -> None:
    (f,) = _run(FastballVeloChangeDetector(), FASTBALL, SLOWER, {"FF": "SI"})
    assert f["direction"] == "down" and f["delta_mph"] == 2.0


def test_a_renamed_fastball_at_the_same_speed_is_silent() -> None:
    assert not _run(FastballVeloChangeDetector(), FASTBALL, FASTBALL, {"FF": "SI"})


def test_dropping_a_four_seamer_for_a_real_sinker_is_not_lost_speed() -> None:
    sinker: Arsenal = {"SI": (93, -1.4, 0.6, 40), "SL": FASTBALL["SL"]}
    assert not _run(FastballVeloChangeDetector(), FASTBALL, sinker, {})


@pytest.mark.xfail(
    strict=True,
    reason="known gap: merged names read as a usage change",
)
def test_two_pitches_filed_as_one_are_not_a_usage_change() -> None:
    assert not _run(PitchMixChangeDetector(), BREAKING, BREAKING, {"ST": "SL"})


def test_really_dropping_one_pitch_for_more_of_another_is_a_usage_change() -> None:
    dropped: Arsenal = {"FF": BREAKING["FF"], "SL": (86, 0.3, 0.2, 32)}
    assert _run(PitchMixChangeDetector(), BREAKING, dropped, {})
