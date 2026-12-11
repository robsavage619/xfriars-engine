from __future__ import annotations

from datetime import date
from pathlib import Path

import duckdb
import pytest

from padres_analytics.detect.park import ParkFactor
from padres_analytics.export import ExportError
from padres_analytics.export import case as case_module
from padres_analytics.export.case import export_case, export_real_case


def _pitches(
    conn: duckdb.DuckDBPyConnection,
    pid: int,
    season: int,
    whiffs: int,
    z: float = 3.2,
    month: int = 5,
) -> None:
    """300 four-seam swings in one month, the first ``whiffs`` of them misses."""
    conn.execute(
        "INSERT INTO statcast_batter_pitches (batter_id, season, game_type, game_date, game_pk,"
        " at_bat_number, pitch_number, pitch_type, plate_z, sz_top, bat_speed, description)"
        " SELECT ?, ?, 'R', make_date(?, ?, 1), ?, i, 1, 'FF', ?, ?, ?,"
        " CASE WHEN i < ? THEN 'swinging_strike' ELSE 'foul' END FROM range(300) t(i)",
        [
            pid,
            season,
            season,
            month,
            pid * 10000 + season + int(z * 10) + month * 7,
            z,
            3.5 if season == 2025 else 3.2,
            71.0 + (season - 2025) * 1.5,
            whiffs,
        ],
    )


def _line(conn: duckdb.DuckDBPyConnection, pid: int, year: int, xwoba: float) -> None:
    conn.execute(
        "INSERT INTO statcast_batting_expected (player_id, player_name, year, pa, woba, est_woba,"
        " ba, est_ba) VALUES (?, 'Bat, Al', ?, 500, 0.3, ?, 0.25, 0.24)",
        [pid, year, xwoba],
    )


def test_case_counts_bands_cohort_and_fallers(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_extras(padres_db, monkeypatch)
    for z in (3.2, 2.5, 1.5):
        _pitches(padres_db, 7, 2025, 30, z)
        _pitches(padres_db, 7, 2026, 60, z)
    _pitches(padres_db, 7, 2026, 30, 3.2, month=9)
    padres_db.execute(
        "INSERT INTO statcast_batter_pitches (batter_id, season, game_type, game_date, game_pk,"
        " at_bat_number, pitch_number, pitch_type, plate_z, description)"
        " VALUES (7, 2026, 'R', DATE '2026-09-27', 99, 1, 1, 'SL', 2.0, 'ball')"
    )
    _pitches(padres_db, 8, 2025, 30)
    _pitches(padres_db, 8, 2026, 150)
    _pitches(padres_db, 9, 2025, 30)
    _pitches(padres_db, 9, 2026, 30)
    for year, x in [(2022, 0.36), (2024, 0.32), (2025, 0.33), (2026, 0.33)]:
        _line(padres_db, 7, year, x)
    rec = export_case(padres_db, 7, 2026, tmp_path)
    assert (rec.whiff.before, rec.whiff.after) == (0.1, 0.175)
    assert (rec.whiff.cohort, rec.whiff.rose_more) == (3, 1)
    assert [b.after.whiffs for b in rec.bands] == [90, 60, 60]
    assert rec.bands[0].label == "3 feet and up" and rec.bands[0].before.rate == 0.1
    assert [(m.label, m.swings, m.near_prior) for m in rec.months] == [
        ("May", 900, False),
        ("September", 300, True),
    ]
    assert rec.peak_year == 2022
    assert (rec.rules.gap, rec.rules.fall, rec.rules.back_within, rec.rules.min_pa) == (
        0.02,
        0.03,
        0.015,
        400,
    )
    assert rec.through == date(2026, 9, 27)
    assert (rec.line.hr, rec.line.ops, rec.contact[-1].est_ba) == (20, 0.627, 0.24)
    assert [(p.year, p.so_rate, p.sb) for p in rec.profiles] == [(2025, 0.2, 10), (2026, 0.25, 15)]
    assert (rec.profiles[1].sprint, rec.profiles[1].sprint_pct, rec.profiles[1].ev) == (
        29.0,
        90,
        89.6,
    )
    assert (rec.profiles[1].squared_up_pct, rec.profiles[1].whiff_pct) == (10, 5)
    assert (rec.contact_rank.value, rec.contact_rank.median, rec.contact_rank.hitters) == (
        0.4,
        0.3,
        2,
    )
    assert (rec.popups.balls, rec.popups.share, rec.popups.league_share) == (300, 0.1, 0.05)
    w = rec.whiff_drop
    assert (w.hitters, w.improved, w.median_change, w.median_improved) == (2, 1, 5.0, 15.0)
    c = rec.club
    assert (c.club_hitters, c.club_change, c.other_hitters, c.other_change) == (1, 0.4, 2, 0.0375)
    assert c.spread == 0.2126
    assert (rec.park.old_factor, rec.park.new_factor) == (1.034, 0.912)
    assert (rec.park.home_xwoba, rec.park.road_xwoba) == (0.5, 0.3)
    assert (rec.zone_top.before, rec.zone_top.after) == (3.5, 3.2)
    assert (rec.bat_speed.before, rec.bat_speed.after) == (71.0, 72.5)
    assert rec.tracked_before == 3
    assert str(rec.trade_date) == "2026-12-01" and rec.league_woba == 0.3
    f = rec.fallers
    assert (f.hitters, f.rose, f.back, f.rose_but_short, f.did_not_rise) == (1, 1, 0, 1, 0)
    assert rec.seasons[-1].under == 0.03 and rec.name == "Al Bat"


def test_hitter_outside_the_cohort_is_refused(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_extras(padres_db, monkeypatch)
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


def _totals(conn: duckdb.DuckDBPyConnection, rows: list[tuple] | None = None) -> None:
    """Season totals; rows are (player_id, season, team_id, pa, hr, so, sb, avg, obp, slg, ops)."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS player_season_batting (player_id INT, player_name VARCHAR,"
        " season INT, team_id INT, pa INT, hr INT, so INT, sb INT, avg VARCHAR, obp VARCHAR,"
        " slg VARCHAR, ops VARCHAR)"
    )
    for r in rows or [(7, 2026, 135, 500, 21, 100, 5, ".295", ".363", ".502", ".865")]:
        conn.execute(
            "INSERT INTO player_season_batting VALUES (?, 'Bat, Al', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            list(r),
        )


def _seed_extras(conn: duckdb.DuckDBPyConnection, monkeypatch: pytest.MonkeyPatch) -> None:
    """Totals, ranks, batted balls, games and park factors for players 7 (Boston), 8 (SD), 9."""
    _totals(
        conn,
        [
            (7, 2025, 111, 500, 15, 100, 10, ".250", ".300", ".400", ".700"),
            (7, 2026, 111, 600, 20, 150, 15, ".207", ".266", ".361", ".627"),
            (8, 2025, 135, 400, 5, 80, 3, ".250", ".300", ".400", ".700"),
            (8, 2026, 135, 400, 5, 80, 3, ".250", ".300", ".400", ".700"),
            (9, 2025, 140, 400, 5, 80, 3, ".250", ".300", ".400", ".700"),
            (9, 2026, 140, 400, 5, 80, 3, ".250", ".300", ".400", ".700"),
        ],
    )
    conn.execute(
        "INSERT INTO statcast_sprint_speed (player_id, player_name, year, sprint_speed)"
        " VALUES (7, 'Bat, Al', 2026, 29.0)"
    )
    conn.execute(
        "INSERT INTO statcast_batter_exitvelo_barrels (player_id, player_name, year,"
        " avg_hit_speed, brl_percent) VALUES (7, 'Bat, Al', 2026, 89.6, 9.1)"
    )
    for pid, yr, sprint, sq, wh in [
        (7, 2026, 90, 10, 5),
        (21, 2022, None, None, 80),
        (21, 2023, None, None, 60),
        (21, 2024, None, None, 75),
        (22, 2022, None, None, 70),
        (22, 2023, None, None, 50),
        (22, 2024, None, None, 45),
        (23, 2022, None, None, 70),
        (23, 2023, None, None, 60),
        (23, 2024, None, None, 90),
        (7, 2022, None, None, 70),
        (7, 2023, None, None, 50),
        (7, 2024, None, None, 60),
    ]:
        conn.execute(
            "INSERT INTO statcast_batter_percentile_ranks (player_id, player_name, year,"
            " sprint_speed, squared_up_rate, whiff_percent) VALUES (?, 'X', ?, ?, ?, ?)",
            [pid, yr, sprint, sq, wh],
        )
    for pk, home in [(1, 111), (2, 140)]:
        conn.execute(
            "INSERT INTO game_schedule (game_pk, season, game_date, home_team_id, away_team_id)"
            " VALUES (?, 2026, '2026-06-01', ?, 135)",
            [pk, home],
        )
    for pid, x0, x1 in [(7, 0.5, 0.3), (8, 0.2, 0.2)]:
        conn.execute(
            "INSERT INTO statcast_batted_balls (player_id, player_name, season, game_type,"
            " game_date, game_pk, at_bat_number, pitch_number, bb_type, stand, estimated_woba)"
            " SELECT ?, 'X', 2026, 'R', DATE '2026-06-01', CASE WHEN i < 150 THEN 1 ELSE 2 END,"
            " i, 1, CASE WHEN i < 30 AND ? = 7 THEN 'popup' ELSE 'line_drive' END, 'L',"
            " CASE WHEN i < 150 THEN ? ELSE ? END FROM range(300) t(i)",
            [pid, pid, x0, x1],
        )

    conn.execute(
        "CREATE TABLE IF NOT EXISTS mlb_transactions (transaction_id INT, team_id INT,"
        " transaction_date DATE, type_code VARCHAR, type_desc VARCHAR, description VARCHAR,"
        " player_ids INT[], player_names VARCHAR[], ingested_at TIMESTAMP)"
    )
    conn.execute(
        "INSERT INTO mlb_transactions (transaction_id, team_id, transaction_date, type_code,"
        " type_desc, description, player_ids, player_names)"
        " VALUES (1, 135, DATE '2026-12-01', 'TR', 'Trade', 'x', [7, 99], ['A', 'B'])"
    )

    def pf(team: int, factor: float) -> ParkFactor:
        return ParkFactor(team, "P", 81, 81, 9.0, 9.0, factor, factor)

    monkeypatch.setattr(
        case_module, "compute_park_factors", lambda *_: {111: pf(111, 1.034), 135: pf(135, 0.912)}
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
    _pitches(padres_db, 7, 2025, 30, 3.6)
    _pitches(padres_db, 7, 2026, 60, 3.6)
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
    assert rec.rules.min_next_pa == 100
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
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """.282 minus .262 is .02 on the page but 0.019999999999999962 as a double."""
    _seed_extras(padres_db, monkeypatch)
    for pid in (8, 9):
        _pitches(padres_db, pid, 2025, 30)
        _pitches(padres_db, pid, 2026, 60)
    for z in (3.2, 2.5, 1.5):
        _pitches(padres_db, 7, 2025, 30, z)
        _pitches(padres_db, 7, 2026, 60, z)
    for year, x in [(2022, 0.36), (2024, 0.32), (2025, 0.33), (2026, 0.33)]:
        _line(padres_db, 7, year, x)
    _row(padres_db, 20, 2022, 0.262, 0.282)
    _row(padres_db, 20, 2023, 0.30, 0.30)
    for year, x in [(2022, 0.282), (2024, 0.252), (2025, 0.26)]:
        _row(padres_db, 21, year, 0.30, x)
    padres_db.execute(
        "INSERT INTO statcast_batting_expected (player_id, player_name, year, pa, woba, est_woba,"
        " ba, est_ba) VALUES (22, 'Bat, Al', 2022, 500, 0.30, 0.33, 0.25, 0.24),"
        " (22, 'Bat, Al', 2023, 150, 0.30, 0.30, 0.25, 0.24)"
    )
    rec = export_case(padres_db, 7, 2026, tmp_path)
    assert rec.gap_cohort.hitters == 3
    assert rec.gap_cohort.lenient_hitters == 4
    assert (rec.fallers.hitters, rec.fallers.rose) == (2, 2)


def test_real_case_counts_hitters_exactly_on_each_cutoff(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    _pitches(padres_db, 7, 2025, 30, 3.6)
    _pitches(padres_db, 7, 2026, 60, 3.6)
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


def test_over_cohort_reports_survivors_base_rate_and_eras(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    _pitches(padres_db, 7, 2025, 30, 3.6)
    _pitches(padres_db, 7, 2026, 60, 3.6)
    _balls(padres_db, 7, 2025, 0.30)
    _balls(padres_db, 7, 2026, 0.40)
    _totals(padres_db)
    _bat(padres_db, 7, 2025, 0.30, 0.30)
    _bat(padres_db, 7, 2024, 0.28, 0.30)
    _bat(padres_db, 7, 2026, 0.37, 0.32)
    for pid, y, a, b in [
        (1, 2022, (0.36, 0.32), (0.305, 0.32)),
        (2, 2022, (0.34, 0.31), (0.35, 0.31)),
        (3, 2022, (0.33, 0.32), (0.20, 0.32)),
        (5, 2016, (0.35, 0.31), (0.28, 0.31)),
    ]:
        _bat(padres_db, pid, y, *a)
        _bat(padres_db, pid, y + 1, *b)
    padres_db.execute(
        "INSERT INTO statcast_batting_expected (player_id, player_name, year, pa, woba, est_woba,"
        " ba, est_ba) VALUES (4, 'Bat, Al', 2022, 500, 0.34, 0.31, 0.25, 0.24),"
        " (4, 'Bat, Al', 2023, 150, 0.255, 0.31, 0.25, 0.24)"
    )
    rec = export_real_case(padres_db, 7, 2026, tmp_path)
    o = rec.over
    assert (rec.career.gap, rec.career.seasons, rec.career.pa) == (-0.01, 2, 1000)
    assert (rec.career.best_gap, rec.career.seasons_over) == (0.0, 0)
    assert rec.high_zone_whiff.cohort == 1 and rec.high_zone_whiff.after == rec.high_whiff.after
    assert o.hitters == 3
    assert (o.lenient_hitters, o.lenient_mean_change) == (4, -0.05)
    assert (o.base_hitters, o.base_fell, o.base_repeated) == (6, 3, 2)
    assert (o.gap_before, o.gap_after) == (0.037, -0.002)
    assert (o.early.hitters, o.early.fell, o.early.mean_change) == (1, 1, -0.07)
    assert (o.early.gap_before, o.early.gap_after) == (0.04, -0.03)
    assert o.recent.gap_before == 0.035
    assert o.recent.gap_after == pytest.approx(0.0125, abs=0.001)
    assert (o.recent.hitters, o.recent.fell, o.recent.mean_change) == (2, 1, -0.0225)


def test_lenient_faller_and_like_him_cohorts(padres_db: duckdb.DuckDBPyConnection) -> None:
    rows = [
        (41, 2022, 500, 0.30, 0.35), (41, 2024, 500, 0.28, 0.31), (41, 2025, 450, 0.30, 0.32),
        (42, 2022, 500, 0.30, 0.35), (42, 2024, 500, 0.31, 0.32), (42, 2025, 150, 0.30, 0.34),
        (43, 2022, 500, 0.30, 0.35), (43, 2024, 500, 0.28, 0.31), (43, 2025, 120, 0.26, 0.30),
    ]  # fmt: skip
    for pid, y, pa, w, x in rows:
        padres_db.execute(
            "INSERT INTO statcast_batting_expected (player_id, player_name, year, pa, woba,"
            " est_woba, ba, est_ba) VALUES (?, 'Bat, Al', ?, ?, ?, ?, 0.25, 0.24)",
            [pid, y, pa, w, x],
        )
    fl, like = case_module._faller_sets(padres_db)
    assert (fl.hitters, fl.back, fl.mean_change) == (3, 1, 0.0067)
    assert (like.hitters, like.mean_woba_change) == (1, 0.02)
    assert (like.lenient_hitters, like.lenient_mean_woba_change) == (2, 0.0)
