"""Tests for the left-field platoon detector."""

from __future__ import annotations

import json
import random
from datetime import date

import duckdb
import pytest

from padres_analytics.detect import left_field
from padres_analytics.detect.left_field import LeftFieldPlatoonDetector

AS_OF = date(2026, 12, 10)
TAYLOR, HARRIS, SHEETS = 1, 2, 3


def _conn(*, short_game: bool = False) -> duckdb.DuckDBPyConnection:
    c = duckdb.connect()
    c.execute(
        "CREATE TABLE game_box (game_pk INT, game_date DATE, home_team_id INT, away_team_id INT)"
    )
    c.execute(
        "CREATE TABLE player_game_logs (game_pk INT, player_id INT, team_id INT, game_date DATE, "
        "group_type VARCHAR, stats_json VARCHAR)"
    )
    c.execute(
        "CREATE TABLE statcast_batter_pitches (game_pk INT, batter_id INT, at_bat_number INT, "
        "pitch_number INT, p_throws VARCHAR)"
    )
    c.execute(
        "CREATE TABLE player_game_batting (game_pk INT, player_id INT, ab INT, hits INT, "
        "bb INT, hbp INT)"
    )
    c.execute("CREATE TABLE player_season_batting (player_id INT, player_name VARCHAR, season INT)")
    for pid, name in (
        (TAYLOR, "Samad Taylor"),
        (HARRIS, "Dustin Harris"),
        (SHEETS, "Gavin Sheets"),
    ):
        c.execute("INSERT INTO player_season_batting VALUES (?,?,2026)", [pid, name])
    for g in range(1, 31):
        c.execute("INSERT INTO game_box VALUES (?, '2026-06-01', 135, 119)", [g])
        lf = TAYLOR if g <= 12 else HARRIS if g <= 24 else SHEETS
        hand = "L" if g <= 12 else "R"  # Taylor plays lefties
        n = 9 - (1 if short_game and g == 30 else 0)
        for slot in range(n):
            pid = lf if slot == 0 else 100 + slot
            pos = "LF" if slot == 0 else "SS"
            c.execute(
                "INSERT INTO player_game_logs VALUES (?,?,135,'2026-06-01','lineup',?)",
                [g, pid, json.dumps({"slot": slot + 1, "position": pos})],
            )
        c.execute("INSERT INTO statcast_batter_pitches VALUES (?,?,2,1,?)", [g, lf, hand])
        c.execute("INSERT INTO player_game_batting VALUES (?,?,4,2,1,0)", [g, lf])
    return c


@pytest.fixture(autouse=True)
def _covered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(left_field, "_supported", lambda *_: True)
    monkeypatch.setattr(left_field, "available_subset", lambda _c, ids, _s: set(ids))


def test_starts_split_by_the_opposing_starters_hand() -> None:
    (cand,) = LeftFieldPlatoonDetector().run(_conn(), AS_OF)
    f = cand.facts_json["facts"]
    assert (f["taylor_lf_starts"], f["taylor_lf_starts_vs_lhp"]) == (12, 12)
    assert (f["harris_lf_starts_vs_rhp"], f["harris_lf_starts_hand_unknown"]) == (12, 0)
    assert f["taylor_lf_on_base_rate"] == 0.6  # (2 hits + 1 walk) over 5 times up, per game
    assert (
        "Samad Taylor started 0 of his 12 there against right-handed"
        in (cand.facts_json["headline"])
    )


def test_an_incomplete_lineup_table_makes_no_claim() -> None:
    assert LeftFieldPlatoonDetector().run(_conn(short_game=True), AS_OF) == []


def test_a_single_qualifying_player_makes_no_claim(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(left_field, "available_subset", lambda _c, ids, _s: {TAYLOR})
    assert LeftFieldPlatoonDetector().run(_conn(), AS_OF) == []


def test_blocked_by_coverage_returns_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(left_field, "_supported", lambda *_: False)
    assert LeftFieldPlatoonDetector().run(_conn(), AS_OF) == []


def test_duplicate_season_rows_do_not_inflate_starts() -> None:
    c = _conn()
    c.execute(
        "INSERT INTO player_season_batting VALUES (2, 'Dustin Harris', 2026)"
    )  # a second stint
    c.execute("INSERT INTO player_season_batting VALUES (2, 'Dustin Harris', 2026)")
    (cand,) = LeftFieldPlatoonDetector().run(c, AS_OF)
    assert cand.facts_json["facts"]["harris_lf_starts"] == 12


def test_tied_start_counts_rank_by_player_id() -> None:
    """Taylor and Harris tie at 12 starts; the order must not follow the engine's hash."""
    for seed in range(8):
        lo, hi = sorted(random.Random(seed).sample(range(10, 900_000), 2))
        c = _conn()
        for pid in (lo, hi):
            c.execute("INSERT INTO player_season_batting VALUES (?, ?, 2026)", [pid, f"P{pid}"])
        c.execute(
            "UPDATE player_game_logs SET player_id = CASE player_id WHEN ? THEN ? ELSE ? END "
            "WHERE group_type = 'lineup' AND player_id IN (?, ?)",
            [TAYLOR, hi, lo, TAYLOR, HARRIS],
        )
        c.execute(
            "UPDATE statcast_batter_pitches SET batter_id = CASE batter_id WHEN ? THEN ? "
            "WHEN ? THEN ? ELSE batter_id END",
            [TAYLOR, hi, HARRIS, lo],
        )
        c.execute(
            "UPDATE player_game_batting SET player_id = CASE player_id WHEN ? THEN ? "
            "WHEN ? THEN ? ELSE player_id END",
            [TAYLOR, hi, HARRIS, lo],
        )
        (cand,) = LeftFieldPlatoonDetector().run(c, AS_OF)
        names = [row[0] for row in cand.facts_json["rows"][:2]]
        assert names == [f"P{lo}", f"P{hi}"]
