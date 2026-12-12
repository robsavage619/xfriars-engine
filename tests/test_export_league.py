"""The league-field export: PA floor, sort and rank, club tags."""

from __future__ import annotations

from typing import TYPE_CHECKING

from padres_analytics.export.league import export_league, league_references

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
    assert (rec.padres_in_field, rec.padres_above_league) == (1, 0)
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
    assert (rec.league_est_woba_min_pa, rec.league_est_woba_hitters) == (300, 2)


def test_league_references_come_from_the_engine_cohorts(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """Barrels per batted ball over 300+ PA hitters, sprint over 10+ run runners, ERA by season."""
    assert league_references(padres_db, 2026) == {}
    for pid, pa, xw in [(1, 600, 0.400), (2, 300, 0.250), (3, 299, 0.900)]:
        padres_db.execute(
            "INSERT INTO statcast_batting_expected (player_id, player_name, year, pa, est_woba)"
            " VALUES (?, 'P, Q', 2026, ?, ?)",
            [pid, pa, xw],
        )
    for pid, att, brl in [(1, 400, 40), (2, 100, 0), (3, 100, 100)]:
        padres_db.execute(
            "INSERT INTO statcast_batter_exitvelo_barrels (player_id, player_name, year, attempts,"
            " barrels) VALUES (?, 'P, Q', 2026, ?, ?)",
            [pid, att, brl],
        )
    for pid, speed, runs in [(1, 27.0, 10), (2, 29.0, 30), (3, 35.0, 9)]:
        padres_db.execute(
            "INSERT INTO statcast_sprint_speed (player_id, player_name, year, sprint_speed,"
            " competitive_runs) VALUES (?, 'P, Q', 2026, ?, ?)",
            [pid, speed, runs],
        )
    padres_db.execute(
        "CREATE TABLE league_pitching_constants (season INT, fip_const DOUBLE, lg_era DOUBLE,"
        " lg_ip DOUBLE)"
    )
    padres_db.execute(
        "INSERT INTO league_pitching_constants VALUES (2025, 3.1, 4.5, 1), (2026, 3.1, 4.123, 1)"
    )
    refs = {k: text for k, (text, _) in league_references(padres_db, 2026).items()}
    assert refs == {
        "xwoba": ".350 (2026, PA-weighted, hitters with 300+ PA)",
        "era": "4.12 (2026 MLB ERA)",
        "fip": "4.12 (2026 MLB ERA, which league FIP equals by construction)",
        "barrel_pct": "8.0% (2026, per batted ball, hitters with 300+ PA)",
        "barrel_rate": "8.0% (2026, per batted ball, hitters with 300+ PA)",
        "sprint_speed": "28.0 ft/s (2026, average of runners with 10+ competitive runs)",
    }
