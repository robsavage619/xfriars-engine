from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from padres_analytics.export import ExportError
from padres_analytics.export.case import export_case, export_real_case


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


def _balls(conn: duckdb.DuckDBPyConnection, pid: int, season: int, xwoba: float) -> None:
    """Ten balls in play, all rated ``xwoba``."""
    conn.execute(
        "INSERT INTO statcast_batter_pitches (batter_id, season, game_type, game_date, game_pk,"
        " at_bat_number, pitch_number, pitch_type, plate_z, description, estimated_woba)"
        " SELECT ?, ?, 'R', make_date(?, 6, 1), ?, i, 1, 'SL', 2.0, 'hit_into_play', ?"
        " FROM range(10) t(i)",
        [pid, season, season, pid * 10000 + season + 777, xwoba],
    )


def _totals(conn: duckdb.DuckDBPyConnection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS player_season_batting (player_id INT, player_name VARCHAR,"
        " season INT, team_id INT, pa INT, hr INT, avg VARCHAR, obp VARCHAR, slg VARCHAR)"
    )
    conn.execute(
        "INSERT INTO player_season_batting VALUES (7, 'Bat, Al', 2026, 135, 500, 21, '.295',"
        " '.363', '.502')"
    )


def _bat(conn: duckdb.DuckDBPyConnection, pid: int, year: int, woba: float, xwoba: float) -> None:
    conn.execute(
        "INSERT INTO statcast_batting_expected (player_id, player_name, year, pa, woba, est_woba,"
        " ba, est_ba) VALUES (?, 'Bat, Al', ?, 500, ?, ?, 0.25, 0.24)",
        [pid, year, woba, xwoba],
    )


def test_real_case_counts_the_over_expected_cohort(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    _pitches(padres_db, 7, 2025, 30)
    _pitches(padres_db, 7, 2026, 60)
    _balls(padres_db, 7, 2025, 0.30)
    _balls(padres_db, 7, 2026, 0.40)
    _balls(padres_db, 8, 2026, 0.20)
    _totals(padres_db)
    _bat(padres_db, 7, 2025, 0.30, 0.30)
    _bat(padres_db, 7, 2026, 0.37, 0.32)
    for pid, a, b in [(1, (0.36, 0.32), (0.305, 0.32)), (2, (0.34, 0.31), (0.35, 0.31))]:
        _bat(padres_db, pid, 2022, *a)
        _bat(padres_db, pid, 2023, *b)
    _bat(padres_db, 3, 2022, 0.33, 0.32)
    _bat(padres_db, 3, 2023, 0.20, 0.32)
    rec = export_real_case(padres_db, 7, 2026, tmp_path)
    o = rec.over
    assert (o.hitters, o.fell, o.fell_by_gap, o.repeated, o.bigger_gap) == (2, 1, 1, 1, 0)
    assert o.mean_change == -0.0225
    assert [(b.lo, b.n) for b in o.bins] == [(-0.06, 1), (0.0, 1)]
    assert rec.seasons[-1].under == -0.05 and rec.contact[-1].est_ba == 0.24
    assert (rec.line.hr, rec.line.avg, rec.line.slg) == (21, 0.295, 0.502)
    assert (rec.rules.gap, rec.rules.min_pa, rec.rules.split_swings) == (0.02, 400, 25)
    cw = rec.contact_woba
    assert (cw.before, cw.after, cw.league, cw.league_hitters) == (0.3, 0.4, 0.3, 2)
    assert rec.high_whiff.cohort == 1 and rec.fastball_whiff.after == 0.2


def test_real_case_refuses_a_hitter_who_did_not_beat_expected(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    _pitches(padres_db, 7, 2025, 30)
    _pitches(padres_db, 7, 2026, 60)
    _bat(padres_db, 7, 2026, 0.31, 0.32)
    with pytest.raises(ExportError):
        export_real_case(padres_db, 7, 2026, tmp_path)


def _row(conn: duckdb.DuckDBPyConnection, pid: int, year: int, woba: float, xwoba: float) -> None:
    conn.execute(
        "INSERT INTO statcast_batting_expected (player_id, player_name, year, pa, woba, est_woba,"
        " ba, est_ba) VALUES (?, 'Bat, Al', ?, 500, ?, ?, 0.25, 0.24)",
        [pid, year, woba, xwoba],
    )


def test_a_hitter_exactly_on_a_threshold_counts_at_display_precision(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    """.282 minus .262 is .02 on the page but 0.019999999999999962 as a double."""
    for z in (3.2, 2.5, 1.5):
        _pitches(padres_db, 7, 2025, 30, z)
        _pitches(padres_db, 7, 2026, 60, z)
    for year, x in [(2022, 0.36), (2024, 0.32), (2025, 0.33), (2026, 0.33)]:
        _line(padres_db, 7, year, x)
    _row(padres_db, 20, 2022, 0.262, 0.282)
    _row(padres_db, 20, 2023, 0.30, 0.30)
    for year, x in [(2022, 0.282), (2024, 0.252), (2025, 0.26)]:
        _row(padres_db, 21, year, 0.30, x)
    rec = export_case(padres_db, 7, 2026, tmp_path)
    assert rec.gap_cohort.hitters == 3
    assert (rec.fallers.hitters, rec.fallers.rose) == (2, 2)


def test_real_case_counts_hitters_exactly_on_each_cutoff(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    _pitches(padres_db, 7, 2025, 30)
    _pitches(padres_db, 7, 2026, 60)
    _balls(padres_db, 7, 2025, 0.30)
    _balls(padres_db, 7, 2026, 0.40)
    _totals(padres_db)
    _bat(padres_db, 7, 2025, 0.30, 0.30)
    _bat(padres_db, 7, 2026, 0.37, 0.32)
    for pid, a, b in [
        (31, (0.282, 0.262), (0.262, 0.282)),
        (32, (0.34, 0.31), (0.282, 0.262)),
        (33, (0.37, 0.32), (0.35, 0.32)),
    ]:
        _bat(padres_db, pid, 2022, *a)
        _bat(padres_db, pid, 2023, *b)
    o = export_real_case(padres_db, 7, 2026, tmp_path).over
    assert (o.hitters, o.fell, o.fell_by_gap, o.repeated, o.bigger_gap) == (3, 3, 3, 2, 0)
