"""Player percentile bars: stored values pass through, sorted, and gaps are named."""

from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pytest

from padres_analytics.config import PADRES_TEAM_ID
from padres_analytics.export import ExportError
from padres_analytics.export.players import check_players_dir, export_players


def _roster(conn: duckdb.DuckDBPyConnection, pid: int, name: str) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS team_rosters (team_id INTEGER, season INTEGER,"
        " roster_type VARCHAR, player_id INTEGER, player_name VARCHAR, position_code VARCHAR)"
    )
    conn.execute(
        "INSERT INTO team_rosters (team_id, season, roster_type, player_id, player_name,"
        " position_code) VALUES (135, 2027, '40Man', ?, ?, 'C')",
        [pid, name],
    )


def _ranks(conn: duckdb.DuckDBPyConnection, pid: int, name: str, **marks: float) -> None:
    cols = ", ".join(["player_id", "player_name", "year", "ingested_at", *marks])
    qs = ", ".join("?" * (4 + len(marks)))
    conn.execute(
        f"INSERT INTO statcast_batter_percentile_ranks ({cols}) VALUES ({qs})",
        [pid, name, 2026, "2026-12-09 00:00:00", *marks.values()],
    )


def test_bars_sorted_with_weakest_kept_and_gaps_named(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    for pid, name in [(1, "Bat, A"), (2, "Pitcher, B"), (3, "Empty, C")]:
        _roster(padres_db, pid, name)
    _ranks(padres_db, 1, "Bat, A", xwoba=44.0, chase_percent=9.0, brl_percent=100.0)
    _ranks(padres_db, 3, "Empty, C")
    res = export_players(padres_db, tmp_path)
    assert res == {
        "written": ["Bat, A"],
        "stale": [],
        "no_data": ["Pitcher, B"],
        "missing_bars": ["Empty, C"],
    }
    rec = json.loads((tmp_path / "1.json").read_text())
    assert [(m["key"], m["percentile"]) for m in rec["marks"]] == [
        ("brl_percent", 100),
        ("xwoba", 44),
        ("chase_percent", 9),
    ]
    assert check_players_dir(tmp_path) == 1


def test_ranked_counts_every_hitter_savant_ranked_on_that_mark(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    _roster(padres_db, 1, "Bat, A")
    _ranks(padres_db, 1, "Bat, A", xwoba=44.0, chase_percent=9.0)
    _ranks(padres_db, 7, "Other, D", xwoba=50.0, chase_percent=60.0)
    _ranks(padres_db, 8, "Slow, E", xwoba=10.0)
    export_players(padres_db, tmp_path)
    rec = json.loads((tmp_path / "1.json").read_text())
    assert {m["key"]: m["ranked"] for m in rec["marks"]} == {"xwoba": 3, "chase_percent": 2}


def test_fractional_percentile_is_refused(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    _roster(padres_db, 1, "Bat, A")
    _ranks(padres_db, 1, "Bat, A", xwoba=44.5)
    with pytest.raises(ExportError):
        export_players(padres_db, tmp_path)


def test_finding_skips_neutral_marks_and_uses_roster_name(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    _roster(padres_db, 1, "Al Bat")
    _ranks(padres_db, 1, "Bat, Al", xwoba=92.0, chase_percent=21.0, swing_length=99.0)
    padres_db.execute(
        "INSERT INTO statcast_batting_expected (player_id, player_name, year, pa, ba, est_ba,"
        " woba, est_woba) VALUES (1, 'Bat, Al', 2026, 600, 0.217, 0.243, 0.31, 0.328)"
    )
    padres_db.execute(
        "CREATE TABLE IF NOT EXISTS player_season_batting"
        " (player_id INTEGER, season INTEGER, team_id INTEGER, pa INTEGER)"
    )
    padres_db.execute(
        "INSERT INTO player_season_batting VALUES (1, 2026, ?, 450), (1, 2026, 999, 150)",
        [PADRES_TEAM_ID],
    )
    export_players(padres_db, tmp_path)
    rec = json.loads((tmp_path / "1.json").read_text())
    assert rec["name"] == "Al Bat"
    assert rec["finding"] == (
        "xwOBA is the high mark, in the 92nd percentile. Chase % is the low, in the 21st."
    )
    assert rec["results"] == {
        "pa": 600,
        "ba": 0.217,
        "est_ba": 0.243,
        "woba": 0.31,
        "est_woba": 0.328,
        "padres_pa": 450,
    }
    by_key = {m["key"]: m for m in rec["marks"]}
    assert by_key["swing_length"]["neutral"] and by_key["xwoba"]["gloss"]


def test_raw_value_and_denominator_come_from_the_leaderboard_that_holds_them(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    _roster(padres_db, 1, "Bat, A")
    _ranks(padres_db, 1, "Bat, A", brl=94.0, xba=70.0, oaa=50.0, sprint_speed=8.0)
    padres_db.execute(
        "INSERT INTO statcast_batter_exitvelo_barrels (player_id, player_name, year, attempts,"
        " barrels, ingested_at) VALUES (1, 'Bat, A', 2026, 460, 57, '2026-12-09')"
    )
    padres_db.execute(
        "INSERT INTO statcast_batting_expected (player_id, player_name, year, pa, est_ba,"
        " ingested_at) VALUES (1, 'Bat, A', 2026, 640, 0.27, '2026-12-09')"
    )
    padres_db.execute(
        "CREATE TABLE IF NOT EXISTS player_season_batting"
        " (player_id INTEGER, season INTEGER, team_id INTEGER, pa INTEGER)"
    )
    # left over from an older load: must not be paired with the newer percentile
    padres_db.execute(
        "INSERT INTO statcast_sprint_speed VALUES (1, 'Bat, A', 2026, 26.1, 90, '2026-11-01')"
    )
    export_players(padres_db, tmp_path)
    rec = json.loads((tmp_path / "1.json").read_text())
    got = {
        m["key"]: (m["value"], m["unit"], m["denominator"], m["denominator_label"])
        for m in rec["marks"]
    }
    assert got == {
        "brl": (57, "count", 460, "batted balls"),
        "xba": (0.27, "rate", None, None),
        "oaa": (None, None, None, None),
        "sprint_speed": (None, None, None, None),
    }
    assert "Baseball Savant exit velocity and barrels" in rec["sources"]
    assert "Baseball Savant sprint speed" not in rec["sources"]


def test_cohort_rank_compares_every_mark_within_the_qualified_hitters(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    _roster(padres_db, 1, "Bat, A")
    # three qualified hitters; a fourth is ranked on max EV only, and hits it hardest
    _ranks(padres_db, 1, "Bat, A", xwoba=50.0, max_ev=67.0, oaa=40.0)
    _ranks(padres_db, 2, "Two, B", xwoba=100.0, max_ev=33.0)
    _ranks(padres_db, 3, "Three, C", xwoba=1.0, max_ev=1.0)
    _ranks(padres_db, 4, "Bench, D", max_ev=100.0)
    for pid, speed in [(1, 114.0), (2, 110.0), (3, 108.0), (4, 120.0)]:
        padres_db.execute(
            "INSERT INTO statcast_batter_exitvelo_barrels (player_id, player_name, year,"
            " attempts, max_hit_speed, ingested_at) VALUES (?, 'x', 2026, 100, ?, '2026-12-09')",
            [pid, speed],
        )
    export_players(padres_db, tmp_path)
    marks = {m["key"]: m for m in json.loads((tmp_path / "1.json").read_text())["marks"]}
    got = {
        k: (m["percentile"], m["ranked"], m["cohort_percentile"], m["cohort_ranked"])
        for k, m in marks.items()
    }
    assert got == {
        "xwoba": (50, 3, 50, 3),
        "max_ev": (67, 4, 100, 3),
        "oaa": (40, 1, None, None),
    }


def test_swing_length_is_left_off_a_season_ranked_the_other_way(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    _roster(padres_db, 1, "Bat, A")
    _ranks(padres_db, 1, "Bat, A", xwoba=44.0, swing_length=90.0)
    padres_db.execute("UPDATE statcast_batter_percentile_ranks SET year = 2025")
    export_players(padres_db, tmp_path)
    rec = json.loads((tmp_path / "1.json").read_text())
    assert [m["key"] for m in rec["marks"]] == ["xwoba"]
