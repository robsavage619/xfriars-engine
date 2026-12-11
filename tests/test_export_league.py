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


def test_a_padre_on_the_injured_list_is_not_tagged_or_counted(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    """The availability rule: out for the season means no gold dot and not in the count."""
    for pid, nm, xw in [(1, "Bat, Al", 0.400), (2, "Hurt, Hal", 0.350), (3, "Mid, Moe", 0.300)]:
        padres_db.execute(
            "INSERT INTO statcast_batting_expected (player_id, player_name, year, pa, est_woba)"
            " VALUES (?, ?, 2026, 500, ?)",
            [pid, nm, xw],
        )
    padres_db.execute(
        "CREATE TABLE IF NOT EXISTS team_rosters (team_id INT, season INT, roster_type VARCHAR,"
        " player_id INT, player_name VARCHAR, status VARCHAR)"
    )
    for pid, status in [(1, "Active"), (2, "Injured 60-Day")]:
        padres_db.execute(
            "INSERT INTO team_rosters VALUES (135, 2026, '40Man', ?, 'x', ?)", [pid, status]
        )
    rec = export_league(padres_db, 2026, tmp_path)
    assert [(h.player_id, h.club) for h in rec.hitters] == [(1, "padres"), (2, None), (3, None)]
    assert rec.padres_in_field == 1


def test_league_expected_woba_is_pa_weighted_over_the_300_pa_cohort(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    """A 600-PA hitter counts twice a 300-PA one; a 299-PA hitter does not count at all."""
    for pid, pa, xw in [(1, 600, 0.400), (2, 300, 0.250), (3, 299, 0.900)]:
        padres_db.execute(
            "INSERT INTO statcast_batting_expected (player_id, player_name, year, pa, est_woba)"
            " VALUES (?, 'P, Q', 2026, ?, ?)",
            [pid, pa, xw],
        )
    padres_db.execute(
        "CREATE TABLE IF NOT EXISTS team_rosters (team_id INT, season INT, roster_type VARCHAR,"
        " player_id INT, player_name VARCHAR)"
    )
    rec = export_league(padres_db, 2026, tmp_path)
    assert rec.league_est_woba_pa_weighted == 0.35
    assert rec.median_est_woba == 0.325
    assert (rec.league_est_woba_min_pa, rec.league_est_woba_hitters) == (300, 2)
