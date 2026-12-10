"""Player percentile bars: stored values pass through, sorted, and gaps are named."""

from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pytest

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


def test_fractional_percentile_is_refused(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    _roster(padres_db, 1, "Bat, A")
    _ranks(padres_db, 1, "Bat, A", xwoba=44.5)
    with pytest.raises(ExportError):
        export_players(padres_db, tmp_path)
