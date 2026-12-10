"""Tests for the second-slot batting order detector."""

from __future__ import annotations

import json
import random
from datetime import date

import duckdb
import pytest

from padres_analytics.detect import batting_order
from padres_analytics.detect.batting_order import SecondSlotDetector

AS_OF = date(2026, 12, 10)
EARLY, LATE = "2026-06-01", "2026-07-01"


def _conn(
    *, short_game: bool = False, tied: bool = False, order: list[int] | None = None
) -> duckdb.DuckDBPyConnection:
    c = duckdb.connect()
    c.execute(
        "CREATE TABLE game_box (game_pk INT, game_date DATE, home_team_id INT, away_team_id INT)"
    )
    c.execute(
        "CREATE TABLE player_game_logs (game_pk INT, player_id INT, team_id INT, game_date DATE, "
        "group_type VARCHAR, stats_json VARCHAR)"
    )
    c.execute("CREATE TABLE player_season_batting (player_id INT, player_name VARCHAR, season INT)")
    for pid, name in ((1, "Fernando Tatis Jr."), (2, "Jake Cronenworth"), (3, "Jackson Merrill")):
        c.execute("INSERT INTO player_season_batting VALUES (?,?,2026)", [pid, name])
    c.execute("INSERT INTO player_season_batting VALUES (2, 'Jake Cronenworth', 2026)")  # dup stint
    for g in range(1, 21):
        day = EARLY if g <= 10 else LATE
        c.execute("INSERT INTO game_box VALUES (?, ?, 135, 119)", [g, day])
        second = 1 if g <= 10 else (2 if g <= 17 else 3)
        if tied:
            second = 2 if g % 2 else 3
        n = 8 if short_game and g == 20 else 9
        for slot in range(1, n + 1):
            pid = second if slot == 2 else 50 + slot
            c.execute(
                "INSERT INTO player_game_logs VALUES (?,?,135,?,'lineup',?)",
                [g, pid, day, json.dumps({"slot": slot, "position": "SS"})],
            )
    return c


@pytest.fixture(autouse=True)
def _covered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(batting_order, "_supported", lambda *_: True)
    monkeypatch.setattr(batting_order, "available_subset", lambda _c, ids, _s: set(ids))


def test_second_slot_starts_before_and_after_the_cutoff() -> None:
    (cand,) = SecondSlotDetector().run(_conn(), AS_OF)
    f = cand.facts_json["facts"]
    assert (f["games_before"], f["games_after"]) == (10, 10)
    assert (f["tatis_second_before"], f["tatis_second_after"]) == (10, 0)
    assert (f["cronenworth_second_before"], f["cronenworth_second_after"]) == (0, 7)
    assert (f["merrill_second_after"], f["others_before"], f["others_after"]) == (3, 0, 0)
    assert "since June 20" in cand.facts_json["headline"]


def test_incomplete_lineups_make_no_claim() -> None:
    assert SecondSlotDetector().run(_conn(short_game=True), AS_OF) == []


def test_blocked_by_coverage_returns_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(batting_order, "_supported", lambda *_: False)
    assert SecondSlotDetector().run(_conn(), AS_OF) == []


def test_tied_counts_rank_by_player_id() -> None:
    """With equal counts the order must not depend on the engine's hash order."""
    for seed in range(8):
        lo, hi = sorted(random.Random(seed).sample(range(10, 900_000), 2))
        c = _conn(tied=True)
        for pid in (lo, hi):
            c.execute("INSERT INTO player_season_batting VALUES (?, ?, 2026)", [pid, f"P{pid}"])
        c.execute(
            "UPDATE player_game_logs SET player_id = CASE player_id WHEN 2 THEN ? ELSE ? END "
            "WHERE group_type = 'lineup' AND player_id IN (2, 3)",
            [hi, lo],
        )
        (cand,) = SecondSlotDetector().run(c, AS_OF)
        names = [row[0] for row in cand.facts_json["rows"][:2]]
        assert names == [f"P{lo}", f"P{hi}"]


def test_the_subtitle_does_not_claim_all_others_are_injured() -> None:
    (cand,) = SecondSlotDetector().run(_conn(), AS_OF)
    assert "including those on the injured list" in cand.facts_json["subtitle"]
