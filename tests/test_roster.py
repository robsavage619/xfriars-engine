"""A finished season keeps its own roster; today's 40-man belongs to the next one."""

from __future__ import annotations

from datetime import date
from typing import Any, ClassVar

import duckdb
import pytest

from padres_analytics.detect.sql import available_padre_ids, available_roster_ids
from padres_analytics.ingest import mlb_api
from padres_analytics.storage.schemas import initialize


class _Client:
    asked: ClassVar[list[dict[str, Any]]] = []

    def __enter__(self) -> _Client:
        return self

    def __exit__(self, *_: object) -> None: ...

    def roster(
        self, team_id: int, season: int | None, roster_type: str, on: date | None = None
    ) -> list[dict[str, Any]]:
        _Client.asked.append({"season": season, "on": on})
        player = {"position_code": "OF", "position_name": "OF", "jersey_number": "1"}
        return [{**player, "player_id": 1, "player_name": "A", "status": "Active"}]


def _db(wins: int, losses: int, games: int) -> duckdb.DuckDBPyConnection:
    conn = duckdb.connect()
    initialize(conn)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS standings (season INT, team_id INT, wins INT, losses INT)"
    )
    conn.execute(
        "INSERT INTO standings (season, team_id, wins, losses) VALUES (2026, 135, ?, ?)",
        [wins, losses],
    )
    conn.executemany(
        "INSERT INTO game_box (game_pk, game_date, home_team_id, away_team_id) "
        "VALUES (?, DATE '2026-09-27', 135, 1)",
        [[i] for i in range(games)],
    )
    return conn


@pytest.fixture(autouse=True)
def _fake_api(monkeypatch: pytest.MonkeyPatch) -> None:
    _Client.asked.clear()
    monkeypatch.setattr(mlb_api, "MlbStatsClient", _Client)


def test_finished_season_asks_for_the_roster_on_its_last_game() -> None:
    mlb_api.ingest_roster(_db(91, 71, 162), 2026)
    assert _Client.asked == [{"season": 2026, "on": date(2026, 9, 27)}]


def test_live_roster_ignores_the_season() -> None:
    mlb_api.ingest_roster(_db(91, 71, 162), 2027, live=True)
    assert _Client.asked == [{"season": None, "on": None}]


def test_readers_do_not_mix_seasons() -> None:
    conn = duckdb.connect()
    conn.execute(
        "CREATE TABLE team_rosters (team_id INT, season INT, roster_type VARCHAR, "
        "player_id INT, status VARCHAR)"
    )
    conn.execute(
        "INSERT INTO team_rosters VALUES "
        "(135, 2026, '40Man', 1, 'Injured 60-Day'), "
        "(135, 2026, '40Man', 2, 'Active'), "
        "(135, 2027, '40Man', 1, 'Active'), "
        "(135, 2027, '40Man', 3, 'Active')"
    )
    assert available_roster_ids(conn, 2026) == [2]
    assert available_padre_ids(conn, 2026) == {2}
