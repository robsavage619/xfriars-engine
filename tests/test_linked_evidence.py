"""One score from several hitter measures (offline, synthetic pitches)."""

from __future__ import annotations

from datetime import date

import duckdb
import numpy as np
import pandas as pd
import pytest

from padres_analytics.detect import linked_evidence as le
from padres_analytics.storage.schemas import initialize

GAMES, PITCHES = 120, 16  # four plate appearances of four pitches
OPENING = pd.Timestamp(2026, 4, 1)


def _hitter(pid: int, chase_after: float) -> pd.DataFrame:
    """A hitter who chases .30 through game 60 and ``chase_after`` from then on."""
    rng = np.random.default_rng(pid)
    size = GAMES * PITCHES
    game = np.repeat(np.arange(GAMES), PITCHES)
    outside = rng.random(size) < 0.5
    chase = np.where(game >= 60, chase_after, 0.30)
    swing = rng.random(size) < np.where(outside, chase, 0.68)
    miss = rng.random(size) < 0.25
    last = np.tile(np.arange(PITCHES) % 4 == 3, GAMES)
    description = np.where(
        ~swing, "ball", np.where(miss, "swinging_strike", np.where(last, "hit_into_play", "foul"))
    )
    return pd.DataFrame(
        {
            "batter_id": pid,
            "season": 2026,
            "game_type": "R",
            "game_date": (OPENING + pd.to_timedelta(game, unit="D")).date,
            "game_pk": pid * 1000 + game,
            "at_bat_number": np.tile(np.arange(PITCHES) // 4, GAMES),
            "pitch_number": np.tile(np.arange(PITCHES) % 4 + 1, GAMES),
            "pitch_type": np.where(rng.random(size) < 0.5, "FF", "SL"),
            "zone": np.where(outside, 13, 5),
            "description": description,
            "type": np.select([~swing, ~miss & last], ["B", "X"], "S"),
            "launch_speed": 88 + 14 * rng.normal(size=size),
            "estimated_woba": 0.36,
        }
    )


@pytest.fixture(scope="module")
def conn() -> duckdb.DuckDBPyConnection:
    c = duckdb.connect()
    initialize(c)
    rows = pd.concat([_hitter(1, 0.08)] + [_hitter(p, 0.30) for p in range(2, 14)])  # noqa: F841
    c.execute("CREATE OR REPLACE TABLE statcast_batter_pitches AS SELECT * FROM rows")
    c.execute(
        "CREATE OR REPLACE TABLE statcast_batted_balls AS SELECT batter_id AS player_id, * "
        "FROM rows WHERE type = 'X'"
    )
    c.execute(
        "CREATE TABLE player_game_batting (player_id INTEGER, season INTEGER, game_date DATE, "
        "game_pk INTEGER, ab INTEGER, hits INTEGER, bb INTEGER, hbp INTEGER)"
    )
    return c


def test_a_hitter_who_stops_chasing_is_found_and_nothing_is_said_about_results(conn) -> None:
    got = le.linked_change(conn, 1, 2026, date(2026, 8, 1))

    assert got["cleared"] and got["score"] > 0
    assert abs((date.fromisoformat(got["since"]) - date(2026, 5, 31)).days) <= 5
    chase = got["channels"][0]
    assert chase["source"] == "chase" and -0.30 < chase["estimate"] < -0.14
    assert "on-base" not in got["claim"]
    assert got["readout"]["estimate"] is None
    assert got["readout"]["missing_reason"] == "no game log on both sides"


def test_hitters_who_did_not_change_do_not_clear(conn) -> None:
    got = [le.linked_change(conn, p, 2026, date(2026, 7, 29))["cleared"] for p in range(2, 14)]

    assert got == [False] * 12


def test_later_pitches_do_not_change_an_earlier_answer(conn) -> None:
    day = date(2026, 7, 1)
    before = le.linked_change(conn, 1, 2026, day)
    conn.execute("BEGIN")
    conn.execute("UPDATE statcast_batter_pitches SET zone = 13 WHERE game_date > ?", [day])
    conn.execute("UPDATE statcast_batted_balls SET launch_speed = 120 WHERE game_date > ?", [day])
    after = le.linked_change(conn, 1, 2026, day)
    conn.execute("ROLLBACK")

    assert before["score"] is not None and after == before


def test_a_short_season_says_why_there_is_no_score(conn) -> None:
    got = le.linked_change(conn, 1, 2026, date(2026, 4, 20))

    assert got["score"] is None and not got["cleared"]
    assert got["missing_reason"] == "80 plate appearances, 200 needed for two stretches"


def test_the_same_measure_twice_adds_nothing() -> None:
    change, error = np.array([[-0.1, 0.02, 2.0, 0.03]]), np.array([[0.03, 0.03, 1.2, 0.04]])
    twice = np.ix_([0, 1, 2, 3, 0], [0, 1, 2, 3, 0])
    pick = twice[0].ravel()

    once = le.linked_score(change, error)
    copied = le.linked_score(
        change[:, pick], error[:, pick], le.TYPICAL_MOVE[pick], le.CORRELATION[twice]
    )
    assert copied == pytest.approx(once, rel=1e-9)


def test_missing_games_are_reported_and_never_a_change(conn) -> None:
    conn.execute("BEGIN")
    conn.execute(
        "INSERT INTO player_game_batting SELECT DISTINCT 1, 2026, game_date, game_pk, 8, 2, 0, 0 "
        "FROM statcast_batter_pitches WHERE batter_id = 1"
    )
    got = le.linked_change(conn, 1, 2026, date(2026, 8, 1))
    conn.execute("ROLLBACK")

    assert got["score"] >= le.BAR and not got["cleared"] and got["claim"] is None
    assert got["missing_reason"] == "pitches for 480 of 960 plate appearances"
    assert got["readout"]["estimate"] == 0
