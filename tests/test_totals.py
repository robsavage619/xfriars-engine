from __future__ import annotations

from pathlib import Path

import duckdb

from padres_analytics.ingest import totals

HITTING = "CREATE TABLE player_season_batting (season INT, team_id INT, pa INT, hr INT)"
PITCHING = "CREATE TABLE player_season_pitching (season INT, team_id INT, tbf INT, hr INT)"
LEAGUE = {team: (100, 5) for team in range(1, 31)}


def stored(tmp_path: Path, rows: str) -> totals.Stored:
    conn = duckdb.connect(str(tmp_path / "t.db"))
    conn.execute(HITTING)
    conn.execute(PITCHING)
    conn.execute(f"INSERT INTO player_season_batting VALUES {rows}")
    return totals.stored_totals(conn)


def test_a_club_short_a_player_or_missing_is_named(tmp_path: Path) -> None:
    # Club 1 is whole across two players, club 2 is short, and 3 to 30 are absent.
    ours = stored(tmp_path, "(2025, 1, 60, 3), (2025, 1, 40, 2), (2025, 2, 90, 5)")
    bad = totals.check(ours, lambda *_: LEAGUE)
    assert len(bad) == 29
    assert bad[0] == ("hitting 2025 team 2: stored {'pa': 90, 'hr': 5}, MLB {'pa': 100, 'hr': 5}")
    assert "team 3: stored nothing" in bad[1]


def test_before_the_league_loads_only_stored_clubs_are_checked(tmp_path: Path) -> None:
    ours = stored(tmp_path, "(1998, 1, 100, 5)")
    assert totals.check(ours, lambda *_: LEAGUE) == []


def test_no_answer_from_mlb_is_not_a_pass(tmp_path: Path) -> None:
    ours = stored(tmp_path, "(2025, 1, 100, 5)")
    assert totals.check(ours, lambda *_: {}) == ["hitting 2025: MLB answered for 0 clubs"]
