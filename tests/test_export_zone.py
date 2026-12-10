from __future__ import annotations

from datetime import date
from pathlib import Path

import duckdb
import pytest

from padres_analytics.export import ExportError
from padres_analytics.export.zone import export_zone


def _pitch(
    conn: duckdb.DuckDBPyConnection, n: int, desc: str, zone: int, gt: str = "R", z: float = 4.0
) -> None:
    conn.execute(
        "INSERT INTO statcast_batter_pitches (batter_id, batter_name, season, game_type, game_date,"
        " game_pk, at_bat_number, pitch_number, description, zone, plate_x, plate_z,"
        " sz_top, sz_bot)"
        " VALUES (7, 'Bat, Al', 2026, ?, ?, 1, ?, 1, ?, ?, 1.0, ?, 3.5, 1.5)",
        [gt, date(2026, 5, 1), n, desc, zone, z],
    )


def test_counts_rules_and_zone_relative_height(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    _pitch(padres_db, 1, "swinging_strike", 12)
    _pitch(padres_db, 2, "foul_tip", 11)
    _pitch(padres_db, 3, "hit_into_play", 13, z=2.5)
    padres_db.execute(
        "INSERT INTO statcast_batted_balls (player_id, season, game_pk, at_bat_number,"
        " pitch_number, events) VALUES (7, 2026, 1, 3, 1, 'single')"
    )
    _pitch(padres_db, 4, "ball", 14)
    _pitch(padres_db, 5, "swinging_strike", 5)
    _pitch(padres_db, 6, "swinging_strike", 12, gt="S")
    rec = export_zone(padres_db, 7, 2026, tmp_path)
    assert (rec.outside_pitches, rec.taken, rec.missed, rec.fouled, rec.in_play) == (4, 1, 1, 1, 1)
    assert rec.name == "Al Bat" and rec.in_play_hits == 1 and rec.foul_tips == 1
    assert [s.z for s in rec.swings if s.outcome == "in_play"] == [0.5]


def test_no_outside_pitches_is_refused(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    _pitch(padres_db, 1, "swinging_strike", 5)
    with pytest.raises(ExportError):
        export_zone(padres_db, 7, 2026, tmp_path)


def test_taken_pitches_are_split_and_the_foul_tip_alternative_is_exported(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    for n, d in enumerate(
        [
            "ball",
            "blocked_ball",
            "called_strike",
            "hit_by_pitch",
            "foul_tip",
            "foul",
            "swinging_strike",
        ],
        start=1,
    ):
        _pitch(padres_db, n, d, 12)
    rec = export_zone(padres_db, 7, 2026, tmp_path)
    assert (rec.taken, rec.taken_balls, rec.called_strikes, rec.hit_by_pitch) == (4, 2, 1, 1)
    assert (rec.missed, rec.fouled, rec.foul_tips) == (1, 2, 1)
    assert (rec.missed_with_tips, rec.fouled_without_tips) == (2, 1)


def test_an_unknown_taken_description_is_refused(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    _pitch(padres_db, 1, "automatic_ball", 12)
    with pytest.raises(ExportError, match="neither"):
        export_zone(padres_db, 7, 2026, tmp_path)
