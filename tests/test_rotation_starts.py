"""Tests for the rotation starts detector."""

from __future__ import annotations

import json
from datetime import date, timedelta

import duckdb
import pytest

from padres_analytics.detect import rotation_starts
from padres_analytics.detect.rotation_starts import RotationStartsDetector

AS_OF = date(2026, 12, 10)
START = date(2026, 6, 11)  # nine games before the cutoff, eleven from it on


def _conn(
    *, drop_starter: bool = False, double_starter: bool = False, opener_game: int | None = None
) -> duckdb.DuckDBPyConnection:
    c = duckdb.connect()
    c.execute(
        "CREATE TABLE game_box (game_pk INT, game_date DATE, home_team_id INT, away_team_id INT)"
    )
    c.execute(
        "CREATE TABLE player_game_logs (game_pk INT, player_id INT, team_id INT, game_date DATE, "
        "group_type VARCHAR, stats_json VARCHAR)"
    )
    c.execute(
        "CREATE TABLE player_season_pitching (player_id INT, player_name VARCHAR, season INT)"
    )
    for pid, name in ((1, "Nick Pivetta"), (2, "Michael King"), (3, "Randy Vasquez")):
        c.execute("INSERT INTO player_season_pitching VALUES (?,?,2026)", [pid, name])
    c.execute("INSERT INTO player_season_pitching VALUES (2, 'Michael King', 2026)")  # second stint
    for g in range(20):
        day = START + timedelta(days=g)
        c.execute("INSERT INTO game_box VALUES (?, ?, 135, 119)", [g, day])
        starter = (1 if g % 2 == 0 else 2) if g < 9 else (3 if g % 2 else 1)
        for pid, outs, gs in ((starter, 3 if g == opener_game else 18, 1), (9, 3, 0)):
            if drop_starter and g == 5 and gs:
                continue
            c.execute(
                "INSERT INTO player_game_logs VALUES (?,?,135,?,'pitching',?)",
                [g, pid, day, json.dumps({"outs": outs, "gamesStarted": gs})],
            )
        if double_starter and g == 5:
            c.execute(
                "INSERT INTO player_game_logs VALUES (?,8,135,?,'pitching',?)",
                [g, day, json.dumps({"outs": 3, "gamesStarted": 1})],
            )
    return c


@pytest.fixture(autouse=True)
def _covered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rotation_starts, "_supported", lambda *_: True)
    monkeypatch.setattr(rotation_starts, "available_subset", lambda _c, ids, _s: set(ids))


def test_starts_innings_and_rest_before_and_after_the_cutoff() -> None:
    (cand,) = RotationStartsDetector().run(_conn(), AS_OF)
    f = cand.facts_json["facts"]
    assert (f["games_before"], f["games_after"]) == (9, 11)
    assert (f["pivetta_starts_before"], f["pivetta_starts_after"]) == (5, 5)
    assert (f["king_starts_before"], f["king_starts_after"]) == (4, 0)
    assert f["pivetta_ip_per_start"] == 6.0
    assert f["pivetta_rest_before"] == 1.0 and f["pivetta_rest_after"] == 1.0
    assert "since" in cand.facts_json["headline"]


def test_a_game_without_a_starter_makes_no_claim() -> None:
    assert RotationStartsDetector().run(_conn(drop_starter=True), AS_OF) == []


def test_a_game_with_two_starters_makes_no_claim() -> None:
    assert RotationStartsDetector().run(_conn(double_starter=True), AS_OF) == []


def test_blocked_by_coverage_returns_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rotation_starts, "_supported", lambda *_: False)
    assert RotationStartsDetector().run(_conn(), AS_OF) == []


def test_a_short_start_still_counts_and_is_disclosed() -> None:
    (cand,) = RotationStartsDetector().run(_conn(opener_game=4), AS_OF)  # Pivetta, before
    f = cand.facts_json["facts"]
    assert (f["short_starts_before"], f["short_starts_after"]) == (1, 0)
    assert f["pivetta_starts_before"] == 5
    assert "1 starts before" in cand.facts_json["subtitle"]
