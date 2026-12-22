"""One row per move, and other clubs' pitching never reads as a Padres line."""

from __future__ import annotations

from datetime import date
from typing import Any

import duckdb
import pytest

from padres_analytics import predict
from padres_analytics.ingest.mlb_api import MlbStatsClient


def test_a_trade_listed_per_player_is_one_transaction(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake(self: MlbStatsClient, path: str, **params: Any) -> dict[str, Any]:
        move = {"id": 9, "date": "2026-12-01", "typeCode": "TR", "description": "trade"}
        return {
            "transactions": [
                {**move, "person": {"id": pid, "fullName": name}}
                for pid, name in ((1, "A"), (2, "B"))
            ]
        }

    monkeypatch.setattr(MlbStatsClient, "_get", fake)
    with MlbStatsClient() as client:
        rows = client.transactions(135, date(2026, 12, 1), date(2026, 12, 8))

    assert [(r["transaction_id"], r["player_ids"]) for r in rows] == [(9, [1, 2])]


def test_pitching_grade_reads_the_padres_row() -> None:
    conn = duckdb.connect()
    conn.execute(
        "CREATE TABLE player_season_pitching (player_id INT, season INT, team_id INT, era VARCHAR,"
        " ingested_at TIMESTAMP DEFAULT '2026-08-01')"
    )
    conn.execute("INSERT INTO player_season_pitching VALUES (1, 2026, 111, '9.00', '2026-07-01')")
    conn.execute("INSERT INTO player_season_pitching VALUES (1, 2026, 135, '2.00', '2026-08-01')")

    grade = predict._GRADABLE["pitcher_luck"]

    assert predict._remeasure(conn, grade, 1, 2026) == (2.0, date(2026, 8, 1))
