"""Tests for the lineup ingest. A recorded boxscore shape, no network."""

from __future__ import annotations

import json
from typing import Any

import duckdb

from padres_analytics.ingest import lineups
from padres_analytics.ingest.mlb_api import MlbApiError
from padres_analytics.storage.schemas import initialize


def _player(order: str, *positions: str, name: str = "x", started: int | None = None) -> Any:
    p: dict[str, Any] = {
        "person": {"id": 0, "fullName": name},
        "battingOrder": order,
        "allPositions": [{"abbreviation": a} for a in positions],
        "stats": {"pitching": {"gamesStarted": started}} if started is not None else {},
    }
    return p


def _box(team_id: int = 135) -> dict[str, Any]:
    return {
        "teams": {
            "home": {
                "team": {"id": 119},
                "pitchers": [9, 10],
                "players": {
                    "ID9": _player("", name="Opp Starter", started=1),
                    "ID10": _player("", name="Opp Relief", started=0),
                },
            },
            "away": {
                "team": {"id": team_id},
                "battingOrder": [11, 12, 13],
                "players": {
                    "ID11": _player("100", "SS"),
                    "ID12": _player("200", "LF", "CF"),  # started in left, slid to center
                    "ID13": _player("201", "PH", "LF"),  # a pinch hitter, not a starter
                    "ID14": _player("300", "RF"),  # replaced by 13's slot-mate; not in battingOrder
                },
            },
        }
    }


class _Client:
    def __init__(self, boxes: dict[int, Any]) -> None:
        self._boxes = boxes

    def __enter__(self) -> _Client:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def boxscore(self, game_pk: int) -> dict[str, Any]:
        box = self._boxes[game_pk]
        if isinstance(box, Exception):
            raise box
        return box


def _conn() -> duckdb.DuckDBPyConnection:
    c = duckdb.connect()
    initialize(c)
    for pk in (1, 2, 3):
        c.execute(
            "INSERT INTO game_box (game_pk, game_date, home_team_id, away_team_id) "
            "VALUES (?, '2026-09-22', 119, 135)",
            [pk],
        )
    return c


def test_starters_only_with_first_position_and_opposing_starter(monkeypatch) -> None:
    conn = _conn()
    boxes = {1: _box(), 2: MlbApiError("HTTP 500"), 3: _box(team_id=999)}
    monkeypatch.setattr(lineups, "MlbStatsClient", lambda: _Client(boxes))

    rows, missed = lineups.ingest_lineups(conn, 2026)

    assert (rows, missed) == (3, [2, 3])
    got = {
        r[0]: json.loads(r[1])
        for r in conn.execute(
            "SELECT player_id, stats_json FROM player_game_logs WHERE group_type = 'lineup'"
        ).fetchall()
    }
    assert got == {
        11: {"slot": 1, "position": "SS", "opp_starter_id": 9},
        12: {"slot": 2, "position": "LF", "opp_starter_id": 9},
        14: {"slot": 3, "position": "RF", "opp_starter_id": 9},
    }


def test_rerun_upserts_instead_of_duplicating(monkeypatch) -> None:
    conn = _conn()
    conn.execute("DELETE FROM game_box WHERE game_pk > 1")
    monkeypatch.setattr(lineups, "MlbStatsClient", lambda: _Client({1: _box()}))

    lineups.ingest_lineups(conn, 2026)
    lineups.ingest_lineups(conn, 2026)

    assert conn.execute(
        "SELECT COUNT(*) FROM player_game_logs WHERE group_type = 'lineup'"
    ).fetchone() == (3,)
