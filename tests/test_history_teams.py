"""games, team_seasons (with the 1920-1948 withholding) and checks C7, C13, C14."""

from __future__ import annotations

import duckdb
import pytest

from padres_analytics.storage.history import create_views, run_checks
from padres_analytics.storage.schemas import initialize


def team(conn: duckdb.DuckDBPyConnection, year: int, lg: str, tid: str, w: int, lost: int) -> None:
    conn.execute(
        "INSERT INTO lahman_teams (yearID, lgID, teamID, franchID, teamIDretro, name, G, W, L, R) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 100)",
        [year, lg, tid, tid, tid, tid, w + lost, w, lost],
    )


def game(conn: duckdb.DuckDBPyConnection, day: str, home: str, away: str, hs: int, vs: int) -> None:
    conn.execute(
        "INSERT INTO retrosheet_game_logs (game_date, season, source_file, game_number, h_team, "
        "v_team, h_score, v_score) VALUES (?, ?, ?, '0', ?, ?, ?, ?)",
        [day, int(day[:4]), day[:4], home, away, hs, vs],
    )


@pytest.fixture
def conn() -> duckdb.DuckDBPyConnection:
    c = duckdb.connect(":memory:")
    initialize(c)
    team(c, 1950, "NL", "SDN", 1, 0)
    team(c, 1950, "NL", "LAN", 0, 1)
    team(c, 1935, "NNL", "KCM", 40, 20)
    team(c, 1935, "NSL", "CAG", 30, 30)
    game(c, "1950-04-18", "SDN", "LAN", 3, 2)
    c.execute(
        "INSERT INTO negro_league_teams (team_id, season, name, league_id) "
        "VALUES (7, 1935, 'Monarchs', 1)"
    )
    return c


def rows(conn: duckdb.DuckDBPyConnection, sql: str) -> list[tuple[object, ...]]:
    create_views(conn, temporary=True)
    return conn.execute(sql).fetchall()


def test_games_get_a_winner_and_a_type(conn: duckdb.DuckDBPyConnection) -> None:
    assert rows(conn, "SELECT game_type, home_retro, winner_retro FROM games") == [
        ("regular_season", "SDN", "SDN")
    ]


def test_a_query_that_avoids_the_withheld_rows_runs(conn: duckdb.DuckDBPyConnection) -> None:
    assert rows(conn, "SELECT max(W) FROM team_seasons WHERE season >= 1949") == [(1,)]
    assert rows(
        conn, "SELECT team_key FROM team_seasons WHERE lg_id IN ('AL', 'NL') ORDER BY 1"
    ) == [("LAN",), ("SDN",)]


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT max(W) FROM team_seasons",
        "SELECT * FROM team_seasons",
        "SELECT R, RA FROM team_seasons WHERE season = 1935",
        "SELECT gl_w FROM team_seasons",
    ],
)
def test_a_read_that_reaches_a_withheld_row_fails(
    conn: duckdb.DuckDBPyConnection, sql: str
) -> None:
    create_views(conn, temporary=True)
    with pytest.raises(duckdb.Error, match="withheld"):
        conn.execute(sql).fetchall()


def test_identity_columns_of_withheld_rows_stay_readable(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    assert rows(
        conn,
        "SELECT team_key, mlb_official_major, in_retrosheet_major_logs "
        "FROM team_seasons WHERE season = 1935 ORDER BY 1",
    ) == [("CAG", True, False), ("KCM", True, False)]


def test_an_mlb_only_club_gets_a_row_once_reviewed(conn: duckdb.DuckDBPyConnection) -> None:
    conn.execute(
        "INSERT INTO negro_league_club_xw (season, mlb_team_id, reason) "
        "VALUES (1935, 7, 'MLB lists it, Lahman does not')"
    )
    assert rows(
        conn, "SELECT team_key, source, franch_id FROM team_seasons WHERE source = 'mlb_api'"
    ) == [("mlb:7", "mlb_api", None)]


def check(conn: duckdb.DuckDBPyConnection, name: str):
    create_views(conn, temporary=True)
    (result,) = run_checks(conn, (name,))
    return result


def test_c7_unlisted_difference_and_stale_entry(conn: duckdb.DuckDBPyConnection) -> None:
    conn.execute("DELETE FROM history_known_disagreements")
    assert check(conn, "C7").status == "pass"
    game(conn, "1950-04-19", "SDN", "LAN", 1, 5)
    conn.execute("INSERT INTO history_known_disagreements VALUES (1901, 'CLE', 'forfeit')")
    result = check(conn, "C7")
    assert result.status == "fail"
    assert {r[0] for r in result.sample} == {"unlisted difference", "stale known disagreement"}


def test_c13_names_unmapped_clubs_and_double_mappings(conn: duckdb.DuckDBPyConnection) -> None:
    result = check(conn, "C13")
    assert {r[0] for r in result.sample} == {
        "Lahman club-season missing from the crosswalk",
        "MLB club-season missing from the crosswalk",
    }
    conn.execute(
        "INSERT INTO negro_league_club_xw (season, mlb_team_id, lahman_team_id, reason) VALUES "
        "(1935, 7, 'KCM', 'same club'), (1935, NULL, 'CAG', 'MLB lacks it'), "
        "(1935, 7, 'CAG', 'wrong, double')"
    )
    result = check(conn, "C13")
    assert result.status == "fail"
    assert "MLB club mapped more than once" in {r[0] for r in result.sample}


def test_c14_flags_a_game_with_a_team_the_logs_do_not_cover(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    assert check(conn, "C14").status == "pass"
    game(conn, "1950-05-01", "SDN", "ZZZ", 1, 0)
    result = check(conn, "C14")
    assert (result.status, result.sample[0][2:]) == ("fail", ("SDN", "ZZZ"))


def test_c14_ignores_all_star_games(conn: duckdb.DuckDBPyConnection) -> None:
    conn.execute(
        "INSERT INTO retrosheet_game_logs (game_date, season, source_file, game_number, h_team, "
        "v_team, h_score, v_score) VALUES ('1950-07-11', 1950, 'as', '0', 'ALS', 'NLS', 4, 3)"
    )
    assert check(conn, "C14").status == "pass"


def _hist_game_logs(
    conn: duckdb.DuckDBPyConnection, rows: list[tuple[int, str, str, int, int]]
) -> None:
    conn.execute("ATTACH ':memory:' AS hist")
    conn.execute(
        "CREATE TABLE hist.game_logs (season INT, home_team_bref VARCHAR, "
        "visitor_team_bref VARCHAR, home_score INT, visitor_score INT)"
    )
    conn.executemany("INSERT INTO hist.game_logs VALUES (?, ?, ?, ?, ?)", rows)


def test_c10_proves_game_log_parity_for_the_padres(conn: duckdb.DuckDBPyConnection) -> None:
    game(conn, "1995-05-01", "SDN", "LAN", 3, 1)
    game(conn, "1995-05-02", "LAN", "SDN", 5, 2)
    _hist_game_logs(conn, [(1995, "SDP", "LAD", 3, 1), (1995, "LAD", "SDP", 5, 2)])
    assert check(conn, "C10").status == "pass"
    conn.execute("INSERT INTO hist.game_logs VALUES (1995, 'SDP', 'LAD', 4, 0)")
    result = check(conn, "C10")
    assert (result.status, result.sample[0][:3]) == ("fail", (1995, 3, 2))
