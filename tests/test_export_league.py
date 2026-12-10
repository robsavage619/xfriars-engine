"""The league-field export: PA floor, sort and rank, club tags."""

from __future__ import annotations

from typing import TYPE_CHECKING

from padres_analytics.export.league import export_league

if TYPE_CHECKING:
    from pathlib import Path

    import duckdb


def test_league_field_filters_sorts_and_tags(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    """Low-PA hitters drop out, rank follows expected wOBA, clubs come from the roster."""
    for pid, nm, pa, xw in [
        (1, "Bat, Al", 600, 0.300),
        (2, "Low, Lou", 100, 0.500),
        (3, "Top, Tim", 400, 0.400),
        (4, "New, Ned", 500, 0.250),
    ]:
        padres_db.execute(
            "INSERT INTO statcast_batting_expected (player_id, player_name, year, pa, est_woba)"
            " VALUES (?, ?, 2026, ?, ?)",
            [pid, nm, pa, xw],
        )
    padres_db.execute(
        "CREATE TABLE IF NOT EXISTS team_rosters (team_id INT, season INT, roster_type VARCHAR,"
        " player_id INT, player_name VARCHAR)"
    )
    padres_db.execute(
        "INSERT INTO team_rosters (team_id, season, roster_type, player_id, player_name)"
        " VALUES (135, 2026, '40Man', 1, 'Al Bat')"
    )
    rec = export_league(padres_db, 2026, tmp_path, incoming=(4,))
    assert [(h.player_id, h.rank, h.club) for h in rec.hitters] == [
        (3, 1, None),
        (1, 2, "padres"),
        (4, 3, "incoming"),
    ]
    assert rec.hitters[0].name == "Tim Top"
    assert rec.median_est_woba == 0.3
    assert (rec.padres_in_field, rec.padres_above_median) == (1, 0)
    assert (tmp_path / "league-2026.json").exists()
