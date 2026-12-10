from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from padres_analytics.export import ExportError
from padres_analytics.export.case import export_case


def _pitches(
    conn: duckdb.DuckDBPyConnection, pid: int, season: int, whiffs: int, z: float = 3.2
) -> None:
    """300 four-seam swings in one month, the first ``whiffs`` of them misses."""
    conn.execute(
        "INSERT INTO statcast_batter_pitches (batter_id, season, game_type, game_date, game_pk,"
        " at_bat_number, pitch_number, pitch_type, plate_z, description)"
        " SELECT ?, ?, 'R', make_date(?, 5, 1), ?, i, 1, 'FF', ?,"
        " CASE WHEN i < ? THEN 'swinging_strike' ELSE 'foul' END FROM range(300) t(i)",
        [pid, season, season, pid * 10000 + season + int(z * 10), z, whiffs],
    )


def _line(conn: duckdb.DuckDBPyConnection, pid: int, year: int, xwoba: float) -> None:
    conn.execute(
        "INSERT INTO statcast_batting_expected (player_id, player_name, year, pa, woba, est_woba)"
        " VALUES (?, 'Bat, Al', ?, 500, 0.3, ?)",
        [pid, year, xwoba],
    )


def test_case_counts_bands_cohort_and_fallers(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    for z in (3.2, 2.5, 1.5):
        _pitches(padres_db, 7, 2025, 30, z)
        _pitches(padres_db, 7, 2026, 60, z)
    _pitches(padres_db, 8, 2025, 30)
    _pitches(padres_db, 8, 2026, 150)
    _pitches(padres_db, 9, 2025, 30)
    _pitches(padres_db, 9, 2026, 30)
    for year, x in [(2022, 0.36), (2024, 0.32), (2025, 0.33), (2026, 0.33)]:
        _line(padres_db, 7, year, x)
    rec = export_case(padres_db, 7, 2026, tmp_path)
    assert (rec.whiff.before, rec.whiff.after) == (0.1, 0.2)
    assert (rec.whiff.cohort, rec.whiff.rose_more) == (3, 1)
    assert [b.after.whiffs for b in rec.bands] == [60, 60, 60]
    assert rec.bands[0].label == "3 feet and up" and rec.bands[0].before.rate == 0.1
    assert [(m.label, m.swings) for m in rec.months] == [("May", 900)]
    f = rec.fallers
    assert (f.hitters, f.rose, f.back, f.rose_but_short, f.did_not_rise) == (1, 1, 0, 1, 0)
    assert rec.seasons[-1].under == 0.03 and rec.name == "Al Bat"


def test_hitter_outside_the_cohort_is_refused(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    _pitches(padres_db, 7, 2026, 60)
    _line(padres_db, 7, 2026, 0.33)
    with pytest.raises(ExportError):
        export_case(padres_db, 7, 2026, tmp_path)
