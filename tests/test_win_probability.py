from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import duckdb
import pytest

from padres_analytics.detect.win_probability import win_probability_facts
from padres_analytics.ingest import win_probability
from padres_analytics.ingest.mlb_api import MlbApiError
from padres_analytics.storage.schemas import initialize

_FIXTURE = Path(__file__).parent / "fixtures" / "win_probability_849825.json"
_PLAYS: list[dict[str, Any]] = json.loads(_FIXTURE.read_text(encoding="utf-8"))


class _Client:
    def __init__(self, feeds: dict[int, Any]) -> None:
        self._feeds = feeds

    def __enter__(self) -> _Client:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def win_probability(self, game_pk: int) -> list[dict[str, Any]]:
        feed = self._feeds[game_pk]
        if isinstance(feed, Exception):
            raise feed
        return feed


def _pitch(conn: duckdb.DuckDBPyConnection, pitcher: int, game_pk: int) -> None:
    conn.execute(
        "INSERT INTO statcast_pitches (pitcher_id, season, game_type, game_date, game_pk, "
        "at_bat_number, pitch_number) VALUES (?, 2026, 'D', '2026-10-04', ?, 1, 1)",
        [pitcher, game_pk],
    )


def _conn() -> duckdb.DuckDBPyConnection:
    conn = duckdb.connect()
    initialize(conn)
    away_pitchers = {
        p["matchup"]["pitcher"]["id"] for p in _PLAYS if p["about"]["halfInning"] == "bottom"
    }
    for pid in away_pitchers:
        _pitch(conn, pid, 849825)
    _pitch(conn, 1, 849826)
    _pitch(conn, 2, 849827)
    return conn


def _run(monkeypatch: pytest.MonkeyPatch, conn: duckdb.DuckDBPyConnection) -> tuple[int, list[int]]:
    feeds = {849825: _PLAYS, 849826: MlbApiError("HTTP 500"), 849827: _PLAYS}
    monkeypatch.setattr(win_probability, "MlbStatsClient", lambda: _Client(feeds))
    return win_probability.ingest_win_probability(conn, 2026)


def test_writes_good_games_and_names_the_ones_it_could_not_read(monkeypatch) -> None:
    conn = _conn()
    rows, missed = _run(monkeypatch, conn)

    assert rows == 75 and missed == [849826, 849827]
    assert conn.execute(
        "SELECT COUNT(*), MIN(padres_side), MAX(padres_side) FROM game_win_probability"
    ).fetchone() == (75, "away", "away")


def test_rerun_upserts_instead_of_duplicating(monkeypatch) -> None:
    conn = _conn()
    _run(monkeypatch, conn)
    _run(monkeypatch, conn)

    assert conn.execute("SELECT COUNT(*) FROM game_win_probability").fetchone() == (75,)


def test_facts_read_the_padres_side_from_stored_rows(monkeypatch) -> None:
    conn = _conn()
    _run(monkeypatch, conn)

    f = win_probability_facts(conn, 849825)

    assert (f["last_half_start"], f["before_final"], f["end"], f["final_swing"]) == (
        79.6,
        71.8,
        0.0,
        71.8,
    )
    assert f["wp"][f["cut"]] == 88.5 and (f["last_inning"], f["last_half"]) == (9, "bottom")
    assert (f["lead_score"], f["final_score"], f["result"]) == ("3-2", "4-3", "lost")
    assert {v["points"] for v in f["earlier"].values()} == {16.3, 11.0}
    assert f["lev"][0] is None and f["lev"][-1] == 9.99
    with pytest.raises(ValueError):
        win_probability_facts(conn, 1)
