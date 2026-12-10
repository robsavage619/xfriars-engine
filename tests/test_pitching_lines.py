from __future__ import annotations

import json
from typing import Any

import duckdb

from padres_analytics.ingest import pitching_lines
from padres_analytics.ingest.mlb_api import MlbApiError
from padres_analytics.storage.schemas import initialize


def _box(away_id: int = 135) -> dict[str, Any]:
    def p(pid: int, started: int, ip: str, note: str | None = None) -> dict[str, Any]:
        st: dict[str, Any] = {
            "inningsPitched": ip,
            "outs": 12,
            "earnedRuns": 5,
            "numberOfPitches": 81,
            "gamesStarted": started,
            "summary": "dropped",
        }
        if note:
            st["note"] = note
        return {"stats": {"pitching": st}}

    return {
        "teams": {
            "home": {"team": {"id": 119}, "pitchers": [1], "players": {"ID1": p(1, 1, "1.0")}},
            "away": {
                "team": {"id": away_id},
                "pitchers": [650633, 593974],
                "players": {
                    "ID650633": p(650633, 1, "4.0", "(L, 12-10)"),
                    "ID593974": p(593974, 0, "2.0"),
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
    for pk, d in ((1, "2026-09-22"), (2, "2026-09-23"), (3, "2026-09-24")):
        c.execute(
            "INSERT INTO game_box (game_pk, game_date, home_team_id, away_team_id) "
            "VALUES (?, ?, 119, 135)",
            [pk, d],
        )
    return c


def test_writes_only_team_pitchers_and_names_games_it_could_not_read(monkeypatch) -> None:
    conn = _conn()
    boxes = {1: _box(), 2: MlbApiError("HTTP 500"), 3: _box(away_id=999)}
    monkeypatch.setattr(pitching_lines, "MlbStatsClient", lambda: _Client(boxes))

    rows, missed = pitching_lines.ingest_pitching_lines(conn, 2026)

    assert (rows, missed) == (2, [2, 3])
    got = dict(conn.execute("SELECT player_id, stats_json FROM player_game_logs").fetchall())
    king = json.loads(got[650633])
    assert king["earnedRuns"] == 5 and king["note"] == "(L, 12-10)"
    assert "summary" not in king and set(got) == {650633, 593974}


def test_rerun_upserts_instead_of_duplicating(monkeypatch) -> None:
    conn = _conn()
    monkeypatch.setattr(pitching_lines, "MlbStatsClient", lambda: _Client({1: _box()}))
    conn.execute("DELETE FROM game_box WHERE game_pk > 1")

    pitching_lines.ingest_pitching_lines(conn, 2026)
    pitching_lines.ingest_pitching_lines(conn, 2026)

    assert conn.execute("SELECT COUNT(*) FROM player_game_logs").fetchone() == (2,)


def test_opposing_pitcher_names_stored_apart_from_pitching_lines(monkeypatch) -> None:
    box = _box()
    home = box["teams"]["home"]
    home["players"]["ID1"]["person"] = {"id": 1, "fullName": "Opp Starter"}
    for pid, name in ((2, "Opp Mid"), (3, "Opp Late")):
        home["pitchers"].append(pid)
        home["players"][f"ID{pid}"] = {
            "person": {"id": pid, "fullName": name},
            "stats": {"pitching": {"gamesStarted": 0}},
        }
    conn = _conn()
    conn.execute("DELETE FROM game_box WHERE game_pk > 1")
    monkeypatch.setattr(pitching_lines, "MlbStatsClient", lambda: _Client({1: box}))

    assert pitching_lines.opposing_pitcher_names(box, 135) == {
        1: {"name": "Opp Starter", "order": 0, "started": True},
        2: {"name": "Opp Mid", "order": 1, "started": False},
        3: {"name": "Opp Late", "order": 2, "started": False},
    }
    rows, _ = pitching_lines.ingest_pitching_lines(conn, 2026)

    assert rows == 2
    assert conn.execute(
        "SELECT player_id, json_extract_string(stats_json, '$.name'),"
        " json_extract_string(stats_json, '$.order'),"
        " json_extract_string(stats_json, '$.started') FROM player_game_logs "
        "WHERE group_type = 'pitcher_name' ORDER BY player_id"
    ).fetchall() == [
        (1, "Opp Starter", "0", "true"),
        (2, "Opp Mid", "1", "false"),
        (3, "Opp Late", "2", "false"),
    ]
    assert conn.execute(
        "SELECT COUNT(*) FROM player_game_logs WHERE group_type = 'pitching'"
    ).fetchone() == (2,)
