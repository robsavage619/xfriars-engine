"""The real stat shown beside each percentile comes straight from SQL."""

from __future__ import annotations

from datetime import date

import duckdb
import pytest

from padres_analytics.detect.statcast import (
    StatcastProfileDetector,
    _profile_subtitle,
    _profile_takeaway,
    _raw_values,
    _season_pa,
)
from padres_analytics.storage.schemas import initialize


def test_raw_values_format_sum_stints_and_skip_missing() -> None:
    conn = duckdb.connect()
    initialize(conn)
    conn.execute(  # created by the MLB ingest, not by initialize()
        "CREATE TABLE player_season_batting (player_id INTEGER, season INTEGER, "
        "team_id INTEGER, pa INTEGER, so INTEGER)"
    )
    conn.execute(
        "INSERT INTO statcast_batting_expected (player_id, player_name, year, est_woba, "
        "ingested_at) VALUES (1, 'A', 2026, 0.351, now())"
    )
    conn.execute(
        "INSERT INTO statcast_batter_exitvelo_barrels (player_id, player_name, year, "
        "avg_hit_speed, ingested_at) VALUES (1, 'A', 2026, 92.44, now())"
    )
    for team, pa, so in ((135, 300, 60), (109, 100, 40)):
        conn.execute(
            "INSERT INTO player_season_batting VALUES (1, 2026, ?, ?, ?)",
            [team, pa, so],
        )

    got = _raw_values(conn, 2026, [1])

    assert got["xwoba"][1] == ".351"
    assert got["exit_velocity"][1] == "92.4 mph"
    assert got["k_percent"][1] == "25.0% strikeouts"
    assert got["hard_hit_percent"] == {}  # never ingested: shown as nothing, not zero


def test_profile_takeaway_names_the_point() -> None:
    elite = [
        ("xwOBA", 97.0),
        ("Exit Velo", 96.0),
        ("Barrel %", 85.0),
        ("Strikeout Avoidance", 66.0),
    ]
    assert _profile_takeaway(elite)[0] == "2 of 4 tools in MLB's top 10%"
    strong = [
        ("xwOBA", 80.0),
        ("Exit Velo", 76.0),
        ("Barrel %", 40.0),
        ("Strikeout Avoidance", 30.0),
    ]
    assert _profile_takeaway(strong)[0] == "2 of 4 tools in MLB's top 25%"
    one = [("Sprint Speed", 94.0), ("xwOBA", 40.0), ("Exit Velo", 55.0), ("Barrel %", 60.0)]
    assert _profile_takeaway(one)[0] == "Sprint Speed in MLB's top 10%"
    weak = [("xwOBA", 20.0), ("Exit Velo", 35.0), ("Barrel %", 60.0), ("Strikeout Avoidance", 70.0)]
    assert _profile_takeaway(weak)[0] == "2 of 4 tools below the league middle"
    middling = [
        ("xwOBA", 60.0),
        ("Exit Velo", 72.0),
        ("Barrel %", 55.0),
        ("Strikeout Avoidance", 45.0),
    ]
    text, counts = _profile_takeaway(middling)
    assert text == "Best tool: Exit Velo, 72nd percentile"
    assert counts["tools_shown"] == 4


def test_season_pa_sums_stints_and_is_none_without_the_table_or_player() -> None:
    conn = duckdb.connect()
    assert _season_pa(conn, 2026, 1) is None  # no table at all
    conn.execute(
        "CREATE TABLE player_season_batting (player_id INTEGER, season INTEGER, "
        "team_id INTEGER, pa INTEGER, so INTEGER)"
    )
    for team, pa in ((135, 300), (109, 100)):
        conn.execute("INSERT INTO player_season_batting VALUES (1, 2026, ?, ?, 0)", [team, pa])
    assert _season_pa(conn, 2026, 1) == 400
    assert _season_pa(conn, 2026, 2) is None


def test_profile_subtitle_says_how_far_through_the_season_and_the_sample() -> None:
    assert (
        _profile_subtitle(2026, date(2026, 7, 19), 312) == "2026 Statcast · Through Jul 19 · 312 PA"
    )
    assert _profile_subtitle(2026, date(2026, 12, 9), 640) == "2026 Statcast · 640 PA"
    assert _profile_subtitle(2026, date(2026, 7, 19), None) == "2026 Statcast · Through Jul 19"


def test_profile_detector_reads_the_available_40_man_not_bwar() -> None:
    conn = duckdb.connect()
    initialize(conn)
    conn.execute(  # created by the MLB ingest, not by initialize()
        "CREATE TABLE team_rosters (team_id INTEGER, season INTEGER, roster_type VARCHAR, "
        "player_id INTEGER, player_name VARCHAR, status VARCHAR)"
    )
    for pid, status in ((1, "Active"), (2, "Injured 60-Day")):
        conn.execute(
            "INSERT INTO team_rosters VALUES (135, 2026, '40Man', ?, ?, ?)",
            [pid, f"P{pid}", status],
        )
        conn.execute(
            "INSERT INTO statcast_batter_percentile_ranks (player_id, player_name, year, "
            "xwoba, brl_percent, exit_velocity, hard_hit_percent, sprint_speed, k_percent) "
            "VALUES (?, ?, 2026, 90, 80, 70, 60, 50, 40)",
            [pid, f"P{pid}"],
        )

    got = StatcastProfileDetector().run(conn, date(2026, 12, 9))

    assert [c.subject for c in got] == ["SDP|1|2026"]  # no bwar table, injured player dropped


@pytest.mark.parametrize(
    ("detector", "table"),
    [
        ("sprint_speed", "statcast_sprint_speed"),
        ("barrel_rate", "statcast_batter_exitvelo_barrels"),
    ],
)
def test_last_seasons_table_is_stale_not_an_empty_answer(padres_db, detector, table) -> None:
    from padres_analytics.detect.inventory import run_standing

    padres_db.execute(
        f"INSERT INTO {table} (player_id, player_name, year, ingested_at) "
        "VALUES (1, 'Runner, Fast', 2025, '2025-10-01')"
    )
    august = {o.name: o for o in run_standing(padres_db, date(2026, 8, 15), names=[detector])}
    assert august[detector].status == "stale"
    winter = {o.name: o for o in run_standing(padres_db, date(2026, 1, 15), names=[detector])}
    assert winter[detector].status != "stale"
