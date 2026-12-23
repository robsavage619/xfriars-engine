"""The hitter-change test: one hitter's move, not his club's, and nothing after the date asked."""

from __future__ import annotations

from datetime import date, timedelta
from typing import TYPE_CHECKING

import numpy as np
import pytest

from padres_analytics.detect.season_change import BARS, Shift, plate_shifts

if TYPE_CHECKING:
    import duckdb

START = date(2026, 4, 1)
COLD, HOT = [1, 1, 1, 0], [2, 2, 2, 1]  # .188 and .438 over four-game cycles
STEADY = [1, 2, 0, 1]


def _store(conn: duckdb.DuckDBPyConnection, hits: dict[int, list[int]]) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS team_rosters (player_id INTEGER, player_name VARCHAR)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS player_game_batting (player_id INTEGER, season INTEGER, "
        "game_date DATE, game_pk INTEGER, ab INTEGER, hits INTEGER, bb INTEGER, hbp INTEGER)"
    )
    for pid, games in hits.items():
        conn.execute("INSERT INTO team_rosters VALUES (?, ?)", [pid, f"Test, T{pid}"])
        conn.executemany(
            "INSERT INTO player_game_batting VALUES (?, 2026, ?, ?, 4, ?, 0, 0)",
            [(pid, START + timedelta(days=i), i, h) for i, h in enumerate(games)],
        )


def _last_season(conn: duckdb.DuckDBPyConnection, obp: dict[int, float]) -> None:
    conn.execute(
        "CREATE TABLE player_season_batting (player_id INTEGER, season INTEGER, pa INTEGER, "
        "bb INTEGER, so INTEGER, obp VARCHAR)"
    )
    conn.execute(
        "INSERT INTO player_season_batting "
        "SELECT 1000 + i, 2025, 400, 34, 88, '.250' FROM range(320) t(i)"
    )
    for pid, x in obp.items():
        conn.execute(
            "INSERT INTO player_season_batting VALUES (?, 2025, 600, 51, 132, ?)", [pid, f"{x:.3f}"]
        )


def _on_base(conn: duckdb.DuckDBPyConnection, pid: int, as_of: date) -> Shift:
    return next(s for s in plate_shifts(conn, pid, 2026, as_of) if s.measure == "on_base")


def test_a_move_the_whole_lineup_made_is_not_one_hitters_change(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    moved, asked = COLD * 15 + HOT * 12, date(2026, 7, 18)
    _store(padres_db, {1: moved} | {i: STEADY * 27 for i in range(2, 11)})
    alone = _on_base(padres_db, 1, asked)
    assert alone.cleared and alone.z > 0
    padres_db.execute("DELETE FROM player_game_batting")
    padres_db.execute("DELETE FROM team_rosters")
    _store(padres_db, {i: moved for i in range(1, 11)})
    together = _on_base(padres_db, 1, asked)
    assert not together.cleared
    assert together.recent - together.before > 0.1  # what is printed stays his own raw rates


def test_a_club_better_than_last_season_all_year_is_not_ten_changes(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """Everyone runs 60 points over last season from day one, with a small rise for hitter 1."""
    _store(
        padres_db,
        {1: [1, 1, 2, 1] * 16 + [2, 1, 2, 2] * 15} | {i: [1, 1, 2, 1] * 31 for i in range(2, 11)},
    )
    _last_season(padres_db, {i: 0.250 for i in range(1, 11)})
    assert not _on_base(padres_db, 1, date(2026, 8, 5)).cleared


def test_how_much_the_whole_club_beat_last_season_does_not_decide_one_hitter(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """Same games, with everyone on the club expected 0, 20 or 50 points lower beforehand."""
    his = [1, 1, 1, 1] * 16 + [2, 2, 2, 1] * 15
    _store(padres_db, {1: his} | {i: [1, 1, 2, 1] * 31 for i in range(2, 7)})
    z = []
    for short in (0.0, 0.02, 0.05):
        padres_db.execute("DROP TABLE IF EXISTS player_season_batting")
        _last_season(padres_db, {i: 0.3125 - short for i in range(1, 7)})
        z.append(_on_base(padres_db, 1, date(2026, 8, 5)).z)
    assert max(z) - min(z) < 0.2


def test_later_games_of_teammates_change_nothing(padres_db: duckdb.DuckDBPyConnection) -> None:
    asked = START + timedelta(days=99)
    _store(padres_db, {1: COLD * 15 + HOT * 12} | {i: STEADY * 27 for i in range(2, 11)})
    _last_season(padres_db, {1: 0.260})
    then = plate_shifts(padres_db, 1, 2026, asked)
    padres_db.execute("UPDATE player_game_batting SET hits = 4 WHERE game_date > ?", [asked])
    assert plate_shifts(padres_db, 1, 2026, asked) == then


def test_teammates_are_whoever_batted_beside_him(padres_db: duckdb.DuckDBPyConnection) -> None:
    """Cutting a hitter afterwards changes nothing, nor does a newcomer's time elsewhere."""
    asked = START + timedelta(days=110)
    _store(padres_db, {1: COLD * 15 + HOT * 12} | {i: STEADY * 27 for i in range(2, 11)})
    _last_season(padres_db, {i: 0.15 + i / 50 for i in range(1, 11)})
    then = plate_shifts(padres_db, 1, 2026, asked)
    padres_db.execute("DELETE FROM team_rosters WHERE player_id > 5")
    padres_db.execute("INSERT INTO team_rosters VALUES (99, 'Test, New')")
    padres_db.executemany(
        "INSERT INTO player_game_batting VALUES (99, 2026, ?, ?, 4, 4, 0, 0)",
        [(START + timedelta(days=i), 5000 + i) for i in range(60)],
    )
    assert plate_shifts(padres_db, 1, 2026, asked) == then


def test_a_log_holding_both_clubs_is_refused(padres_db: duckdb.DuckDBPyConnection) -> None:
    """Opponents counted as teammates would turn the club's level into the league's."""
    _store(padres_db, {i: STEADY * 27 for i in range(1, 10)})
    assert _on_base(padres_db, 1, date(2026, 7, 18))
    _store(padres_db, {i: STEADY * 27 for i in range(101, 110)})
    with pytest.raises(ValueError, match="more than one club"):
        plate_shifts(padres_db, 1, 2026, date(2026, 7, 18))


def test_quiet_clubs_rarely_clear_the_lower_on_base_bar(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """A season-end look at 12 clubs of steady hitters, through the store."""
    rng = np.random.default_rng(11)
    fired = 0
    _last_season(padres_db, {})
    for _ in range(12):
        padres_db.execute("DROP TABLE IF EXISTS player_game_batting")
        padres_db.execute("DROP TABLE IF EXISTS team_rosters")
        rates = rng.normal(0.25, 0.027, 10)
        _store(padres_db, {i + 1: rng.binomial(4, p, 130).tolist() for i, p in enumerate(rates)})
        fired += any(_on_base(padres_db, i, date(2026, 8, 8)).cleared for i in range(1, 11))
    assert fired <= 1


def test_walks_need_more_than_on_base() -> None:
    """Walks bunch: ten-game totals vary 1.13 times what independent trials would."""
    assert BARS["walks"] > BARS["strikeouts"] == BARS["contact"] > BARS["on_base"]
