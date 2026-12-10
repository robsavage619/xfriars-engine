"""Tests for the one-run history detector."""

from __future__ import annotations

from datetime import date

import duckdb
import pytest

from padres_analytics.detect import drought
from padres_analytics.detect.drought import OneRunHistoryDetector

AS_OF = date(2026, 12, 10)


def _conn(*, now_games: int = 160) -> duckdb.DuckDBPyConnection:
    c = duckdb.connect()
    c.execute("CREATE SCHEMA hist")
    c.execute(
        "CREATE TABLE hist.game_logs (season INT, home_team_bref VARCHAR, visitor_team_bref "
        "VARCHAR, home_score INT, visitor_score INT)"
    )
    c.execute(
        "CREATE TABLE game_schedule (season INT, game_type VARCHAR, status VARCHAR, "
        "home_team_id INT, away_team_id INT, home_score INT, away_score INT)"
    )
    for season, wins in ((2022, 30), (2023, 9)):  # one-run wins; losses fill the rest
        for i in range(160):
            win = i < wins
            c.execute(
                "INSERT INTO hist.game_logs VALUES (?,?,?,?,?)",
                [season, "SDP", "LAD", 3 if win else 2, 2 if win else 3] if i < 50
                else [season, "SDP", "LAD", 8, 1],
            )  # fmt: skip
    for i in range(now_games):
        c.execute(
            "INSERT INTO game_schedule VALUES (2026,'R','F',135,119,?,?)",
            [4, 3] if i < 26 else ([3, 4] if i < 48 else [9, 2]),
        )
    return c


@pytest.fixture(autouse=True)
def _covered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(drought, "_supported", lambda *_: True)


def test_record_rank_and_worst_season() -> None:
    (cand,) = OneRunHistoryDetector().run(_conn(), AS_OF)
    f = cand.facts_json["facts"]
    assert (f["wins"], f["losses"]) == (26, 22)
    assert f["worst_season"] == 2023 and (f["worst_wins"], f["worst_losses"]) == (9, 41)
    assert f["rank"] == 2 and f["seasons_compared"] == 3
    assert cand.claim_scope == "since_1990"


def test_a_short_current_season_makes_no_claim() -> None:
    assert OneRunHistoryDetector().run(_conn(now_games=100), AS_OF) == []


def test_blocked_by_coverage_returns_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(drought, "_supported", lambda *_: False)
    assert OneRunHistoryDetector().run(_conn(), AS_OF) == []
