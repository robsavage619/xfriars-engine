"""Isolation fixture: a provider rename on the day a pitcher really adds a pitch.

``NewPitchDetector`` keeps one candidate per pitcher, the least likely. A renamed slider used in
every outing beats a real curve used in all but one, so the curve is never reported. The held fix
(33d00cf) withholds the renamed one and still does not go on to the real one.
"""

from __future__ import annotations

from datetime import date, timedelta

import duckdb
import pytest

from padres_analytics.detect.pitching_change import NewPitchDetector
from padres_analytics.storage.schemas import initialize

OPENING, CHANGE = date(2026, 4, 1), 12
# Speed, sideways and vertical movement, and pitches an outing.
ARSENAL = {"FF": (95, -0.5, 1.4, 40), "SL": (87, 0.3, 0.2, 20), "CH": (86, -1.4, 0.4, 15)}
CURVE = (81, 0.3, -1.2, 8)


def _named(*, renamed: bool, curve: bool) -> set[str]:
    """Pitch types reported as new for one pitcher over 24 outings, changes from the thirteenth."""
    conn = duckdb.connect()
    initialize(conn)
    conn.execute(
        "CREATE TABLE team_rosters (team_id INT, season INT, roster_type VARCHAR, "
        "player_id INT, player_name VARCHAR, position_code VARCHAR, status VARCHAR)"
    )
    conn.execute("INSERT INTO team_rosters VALUES (135, 2026, '40Man', 1, 'A, B', 'P', 'Active')")
    rows = []
    for g in range(24):
        kinds = dict(ARSENAL)
        if renamed and g >= CHANGE:
            kinds["ST"] = kinds.pop("SL")
        if curve and g > CHANGE:
            kinds["KC"] = CURVE
        n = 0
        for kind, (speed, side, rise, count) in kinds.items():
            for _ in range(count):
                n += 1
                day = OPENING + timedelta(days=5 * g)
                move = (side + (n % 3 - 1) * 0.15, rise + (n % 7 - 3) * 0.1)
                rows.append((day, g + 1, n, kind, speed + (n % 5 - 2) * 0.6, *move))
    conn.executemany(
        "INSERT INTO statcast_pitches (pitcher_id, pitcher_name, season, game_type, at_bat_number, "
        "description, game_date, game_pk, pitch_number, pitch_type, release_speed, pfx_x, pfx_z) "
        "VALUES (1, 'A, B', 2026, 'R', 1, 'ball', ?, ?, ?, ?, ?, ?, ?)",
        rows,
    )
    found = NewPitchDetector().run(conn, OPENING + timedelta(days=5 * 23))
    return {c.facts_json["facts"]["pitch_type"] for c in found}


def test_a_real_new_curve_is_named_when_nothing_is_renamed() -> None:
    assert _named(renamed=False, curve=True) == {"KC"}


@pytest.mark.xfail(strict=True, reason="main reads the provider's new name as a new pitch")
def test_a_rename_alone_names_nothing() -> None:
    assert _named(renamed=True, curve=False) == set()


@pytest.mark.xfail(strict=True, reason="the renamed slider hides the real curve")
def test_a_real_new_curve_is_named_on_the_day_sliders_are_renamed() -> None:
    assert _named(renamed=True, curve=True) == {"KC"}
