"""History-layer views and join checks against small fixtures (no real data)."""

from __future__ import annotations

import duckdb
import pytest

from padres_analytics.storage.history import create_views, run_checks
from padres_analytics.storage.schemas import initialize


@pytest.fixture
def conn() -> duckdb.DuckDBPyConnection:
    c = duckdb.connect(":memory:")
    initialize(c)
    c.execute(
        "CREATE TABLE lahman_teams (yearID INTEGER, lgID VARCHAR, teamID VARCHAR, "
        "franchID VARCHAR, teamIDBR VARCHAR, teamIDretro VARCHAR, W INTEGER, L INTEGER)"
    )
    c.execute(
        "INSERT INTO lahman_teams SELECT y.range, 'NL', f.franch_id, f.franch_id, "
        "f.franch_id, f.franch_id, 81, 81 FROM team_franchise_seed f, range(2010, 2026) y"
    )
    c.execute(
        "CREATE TABLE standings (team_id INTEGER, season INTEGER, wins INTEGER, losses INTEGER)"
    )
    c.execute(
        "INSERT INTO standings SELECT f.mlb_team_id, y.range, 81, 81 "
        "FROM team_franchise_seed f, range(2010, 2026) y"
    )
    return c


def c6(conn: duckdb.DuckDBPyConnection):
    assert create_views(conn, temporary=True) == []
    (result,) = run_checks(conn, ("C6",))
    return result


def test_seed_is_thirty_distinct_franchises(conn: duckdb.DuckDBPyConnection) -> None:
    row = conn.execute(
        "SELECT count(*), count(DISTINCT mlb_team_id), count(DISTINCT statcast_abbr) "
        "FROM team_franchise_seed"
    ).fetchone()
    assert row == (30, 30, 30)
    assert conn.execute(
        "SELECT mlb_team_id, statcast_abbr FROM team_franchise_seed WHERE franch_id = 'SDP'"
    ).fetchone() == (135, "SD")


def test_c6_passes_on_matching_records(conn: duckdb.DuckDBPyConnection) -> None:
    assert c6(conn).status == "pass"


def test_c6_names_a_wl_difference(conn: duckdb.DuckDBPyConnection) -> None:
    conn.execute("UPDATE standings SET wins = 82 WHERE team_id = 135 AND season = 2024")
    result = c6(conn)
    assert result.status == "fail"
    assert result.sample == [(2024, 135, "W-L 82-81 vs Lahman 81-81")]


def test_c6_fails_on_an_unseeded_franchise(conn: duckdb.DuckDBPyConnection) -> None:
    conn.execute("DELETE FROM team_franchise_seed WHERE franch_id = 'SDP'")
    result = c6(conn)
    assert result.status == "fail"
    assert any("Lahman SDP has no standings row" in str(r[2]) for r in result.sample)


def test_c6_fails_on_a_missing_season(conn: duckdb.DuckDBPyConnection) -> None:
    conn.execute("DELETE FROM standings WHERE season = 2020")
    conn.execute("DELETE FROM lahman_teams WHERE yearID = 2020")
    result = c6(conn)
    assert result.status == "fail"
    assert result.sample == [(2020, None, "0 standings rows, 0 Lahman rows (want 30 each)")]


def test_c6_fails_when_two_lahman_teams_share_a_franchise(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    conn.execute("INSERT INTO lahman_teams VALUES (2015, 'NL', 'SD2', 'SDP', 'x', 'x', 81, 81)")
    assert c6(conn).status == "fail"


def test_missing_inputs_mean_not_run_never_pass() -> None:
    c = duckdb.connect(":memory:")
    initialize(c)
    assert create_views(c, temporary=True) == ["xw_team_season"]
    (result,) = run_checks(c, ("C6",))
    assert result.status == "not_run"
