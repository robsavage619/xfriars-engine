"""Statcast views and check C12 against small fixtures (no real data)."""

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


def pitch(
    conn: duckdb.DuckDBPyConnection, day: str, description: str, speed: float | None = None
) -> None:
    conn.execute(
        "INSERT INTO statcast_all_pitches (game_pk, at_bat_number, pitch_number, game_date, "
        "game_type, batter, pitcher, description, bat_speed) "
        "VALUES ((SELECT count(*) FROM statcast_all_pitches), 1, 1, ?, 'R', 1, 2, ?, ?)",
        [day, description, speed],
    )


def test_automatic_calls_are_flagged_and_left_out_of_thrown_pitches(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    conn.execute(
        "INSERT INTO people_register (person_key, mlbam_id, register_commit) "
        "VALUES ('pa', 1, 'c'), ('pb', 2, 'c')"
    )
    pitch(conn, "2024-04-01", "ball")
    pitch(conn, "2024-04-01", "automatic_ball")
    pitch(conn, "2024-04-01", "automatic_strike")
    create_views(conn, temporary=True)
    assert conn.execute("SELECT count(*) FROM statcast_pitch_events").fetchone() == (3,)
    assert conn.execute("SELECT count(*) FROM statcast_thrown_pitches").fetchone() == (1,)
    assert conn.execute(
        "SELECT DISTINCT batter_key, pitcher_key FROM statcast_pitch_events"
    ).fetchall() == [("pa", "pb")]


def test_c12_a_partial_2023_passes_and_a_partial_2024_fails(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    pitch(conn, "2023-03-30", "ball")
    pitch(conn, "2023-08-01", "ball", 70.0)
    pitch(conn, "2023-10-01", "ball", 71.0)
    pitch(conn, "2024-03-28", "ball", 70.0)
    pitch(conn, "2024-09-29", "ball", 71.0)
    create_views(conn, temporary=True)
    (result,) = run_checks(conn, ("C12",))
    assert result.status == "pass"
    pitch(conn, "2024-03-20", "ball")
    pitch(conn, "2024-10-10", "ball")
    conn.execute("UPDATE statcast_all_pitches SET bat_speed = NULL WHERE game_date = '2024-03-28'")
    (result,) = run_checks(conn, ("C12",))
    assert (result.status, result.sample[0][0]) == ("fail", 2024)
