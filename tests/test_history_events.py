"""Event-game views and checks C11 and C15 against small fixtures (no real data)."""

from __future__ import annotations

import duckdb
import pytest

from padres_analytics.storage.history import create_views, run_checks
from padres_analytics.storage.schemas import initialize


@pytest.fixture
def conn() -> duckdb.DuckDBPyConnection:
    c = duckdb.connect(":memory:")
    initialize(c)
    return c


def log(conn: duckdb.DuckDBPyConnection, day: str, home: str, number: str, file: str) -> None:
    conn.execute(
        "INSERT INTO retrosheet_game_logs (game_date, season, source_file, game_number, h_team, "
        "h_league) VALUES (?, ?, ?, ?, ?, 'NL')",
        [day, int(day[:4]), file, number, home],
    )


def event(conn: duckdb.DuckDBPyConnection, game_id: str, season: int) -> None:
    conn.execute(
        "INSERT INTO retrosheet_events (GAME_ID, EVENT_ID, season) VALUES (?, 1, ?)",
        [game_id, season],
    )


def by_season(conn: duckdb.DuckDBPyConnection) -> tuple[object, ...]:
    row = conn.execute(
        "SELECT games, games_with_events, postseason_games_with_events, "
        "allstar_games_with_events, unmatched_games_with_events, other_games_with_events, "
        "complete FROM retrosheet_events_by_season WHERE season = 1935"
    ).fetchone()
    assert row is not None
    return row


def test_game_classes_and_the_season_counts(conn: duckdb.DuckDBPyConnection) -> None:
    log(conn, "1935-04-16", "SDN", "0", "1935")
    log(conn, "1935-07-08", "SDN", "0", "as")
    log(conn, "1935-10-02", "SDN", "0", "ws")
    for gid in ("SDN193504160", "SDN193507080", "SDN193510020", "KCM193506010"):
        event(conn, gid, 1935)
    assert by_season(conn) == (1, 1, 1, 1, 1, 3, True)
    classes = dict(
        conn.execute("SELECT GAME_ID, game_class FROM retrosheet_event_games").fetchall()
    )
    assert classes == {
        "SDN193504160": "regular_season",
        "SDN193507080": "all_star",
        "SDN193510020": "postseason",
        "KCM193506010": "unmatched",
    }
    assert conn.execute("SELECT GAME_ID FROM retrosheet_events_matched").fetchall() == [
        ("SDN193504160",)
    ]


def test_a_postseason_game_cannot_offset_a_missing_regular_season_game(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    log(conn, "1935-04-16", "SDN", "0", "1935")
    log(conn, "1935-04-17", "SDN", "0", "1935")
    log(conn, "1935-10-02", "SDN", "0", "ws")
    for gid in ("SDN193504160", "SDN193510020"):
        event(conn, gid, 1935)
    games, with_events, *_, complete = by_season(conn)
    assert (games, with_events, complete) == (2, 1, False)


def test_a_doubleheader_with_events_for_one_game_counts_once(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    log(conn, "1935-04-16", "SDN", "1", "1935")
    log(conn, "1935-04-16", "SDN", "2", "1935")
    event(conn, "SDN193504161", 1935)
    event(conn, "SDN193504161", 1935)
    games, with_events, *_ = by_season(conn)
    assert (games, with_events) == (2, 1)


def failing(conn: duckdb.DuckDBPyConnection, name: str):
    create_views(conn, temporary=True)
    (result,) = run_checks(conn, (name,))
    return result


def test_c11_fails_a_modern_season_with_a_missing_game_and_passes_a_complete_one(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    log(conn, "1935-04-16", "SDN", "0", "1935")
    log(conn, "1935-04-17", "SDN", "0", "1935")
    event(conn, "SDN193504160", 1935)
    result = failing(conn, "C11")
    assert (result.status, result.sample[0][0]) == ("fail", 1935)
    event(conn, "SDN193504170", 1935)
    assert failing(conn, "C11").status == "pass"


def test_c15_needs_every_unmatched_game_to_resolve_or_be_reviewed(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    conn.execute(
        "INSERT INTO lahman_teams (yearID, lgID, teamID, franchID, teamIDretro) "
        "VALUES (1935, 'NNL2', 'KCM', 'KCM', 'KCM')"
    )
    conn.execute("INSERT INTO team_franchise_seed VALUES ('KCM', 999, 'KCM')")
    event(conn, "KCM193506010", 1935)
    event(conn, "ZZZ193506010", 1935)
    result = failing(conn, "C15")
    assert [r[1:] for r in result.sample] == [("ZZZ193506010", "ZZZ", "unknown")]
    conn.execute(
        "INSERT INTO xw_allowlist (source, source_id, reason) "
        "VALUES ('events_unmatched', 'ZZZ193506010', 'unknown club, reviewed')"
    )
    assert failing(conn, "C15").status == "pass"
