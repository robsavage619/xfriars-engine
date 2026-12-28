"""Pitch percentiles, league-sample ingest, and the pitching-change detectors (offline)."""

from __future__ import annotations

import subprocess
import sys
from datetime import date, timedelta
from random import Random

import duckdb
import pandas as pd
import pytest

from padres_analytics.detect import pitching_change as pc
from padres_analytics.detect.conjunction import metric_family
from padres_analytics.detect.pitch_percentiles import compute_pitch_percentiles
from padres_analytics.detect.pitching_change import (
    FastballVeloChangeDetector,
    NewPitchDetector,
    PitchMixChangeDetector,
    strongest_split,
)
from padres_analytics.ingest.pitch_staff import ingest_league_sample, staff_pitcher_ids
from padres_analytics.storage.schemas import initialize

AS_OF = date(2026, 8, 1)


@pytest.fixture()
def conn() -> duckdb.DuckDBPyConnection:
    c = duckdb.connect()
    initialize(c)
    c.execute(
        "CREATE TABLE team_rosters (team_id INT, season INT, roster_type VARCHAR, "
        "player_id INT, player_name VARCHAR, position_code VARCHAR, status VARCHAR)"
    )
    c.execute(
        "CREATE TABLE player_season_pitching (player_id INT, player_name VARCHAR, "
        "season INT, team_id INT, games INT, gs INT, ip VARCHAR)"
    )
    return c


def _add_game(
    c: duckdb.DuckDBPyConnection,
    pid: int,
    gi: int,
    mix: dict[str, int],
    velo: float,
    game_type: str = "R",
) -> None:
    d = date(2026, 4, 1) + timedelta(days=5 * gi)
    n = 0
    for ptype, count in mix.items():
        for _ in range(count):
            n += 1
            c.execute(
                "INSERT INTO statcast_pitches (pitcher_id, pitcher_name, season, game_type, "
                "game_date, game_pk, at_bat_number, pitch_number, pitch_type, release_speed, "
                "description) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                [
                    pid,
                    f"P{pid}, Test",
                    2026,
                    game_type,
                    d,
                    pid * 1000 + gi,
                    1,
                    n,
                    ptype,
                    velo + (n % 3) * 0.1,
                    "ball",
                ],
            )


def _roster(c: duckdb.DuckDBPyConnection, pids: list[int]) -> None:
    c.execute("DELETE FROM team_rosters")
    for pid in pids:
        c.execute(
            "INSERT INTO team_rosters (player_id, player_name, season, team_id, roster_type, "
            "status, position_code) VALUES (?,?,2026,135,'40Man','Active','P')",
            [pid, f"P{pid}, Test"],
        )


def _season(c, pid: int, velos: list[float], mixes: list[dict[str, int]]) -> None:
    for i, (v, m) in enumerate(zip(velos, mixes, strict=True)):
        _add_game(c, pid, i, m, v)


BASE_MIX = {"FF": 30, "SL": 20, "CH": 10}
NEW_MIX = [BASE_MIX] * 12 + [{"FF": 12, "SL": 20, "CH": 28}] * 12


def test_a_split_is_found_where_it_happened() -> None:
    split = strongest_split([1.0, 2, 1, 2, 1, 2, 9, 9, 9, 9, 9], [1.0] * 11, 0.25, 1.0)
    assert split is not None and split[0] == 6 and split[1] > 0
    assert strongest_split([1.0] * 9, [1.0] * 9, 0.25, 1.0) is None  # five outings a side


def _looks(seed: int, jump: float, alike: float = 0.0) -> bool:
    """A 15-man staff looked at after every outing: does anyone's velocity ever stand out?

    ``alike`` is the correlation between one outing and the next.
    """
    rng = Random(seed)
    for pid in range(15):
        level, velos = rng.gauss(0, 1), []
        for i in range(30):
            velos.append(94 + 0.56 * level + jump * (i >= 15 and pid == 0))
            level = alike * level + (1 - alike**2) ** 0.5 * rng.gauss(0, 1)
        games = [
            pc._Game(i, date(2026, 4, 1) + timedelta(days=5 * i), {"FF": 40}, {"FF": v})
            for i, v in enumerate(velos)
        ]
        if any(FastballVeloChangeDetector._test(pid, "P", games[:m], AS_OF) for m in range(8, 31)):
            return True
    return False


def test_a_season_of_daily_looks_rarely_finds_velocity_that_did_not_move() -> None:
    """Each look used to be tested as if it were the only one of the year (A3-08)."""
    assert sum(_looks(seed, 0.0) for seed in range(30)) <= 3
    assert sum(_looks(seed, 1.8) for seed in range(30)) >= 20


def test_outings_that_resemble_their_neighbors_are_not_a_velocity_change() -> None:
    """Arm strength comes and goes for weeks at a time, which is not a lasting change (A3-08)."""
    assert sum(_looks(seed, 0.0, alike=0.3) for seed in range(100)) <= 5


def test_velo_change_fires_with_evidence_and_family(conn) -> None:
    _roster(conn, [1])
    velos = [95.0, 95.2, 94.8, 95.1, 95.0, 94.9, 95.2, 93.0, 92.8, 93.1, 92.9, 93.0]
    _season(conn, 1, velos, [BASE_MIX] * 12)
    out = FastballVeloChangeDetector().run(conn, AS_OF)
    assert len(out) == 1
    c = out[0]
    f = c.facts_json["facts"]
    assert f["direction"] == "down" and f["delta_mph"] == 2.0 and f["recent_games"] == 5
    assert 0 < f["delta_margin"] < f["delta_mph"] and c.facts_json["supports"] == ["change"]
    assert c.rarity_evidence is not None and c.rarity_evidence.tail() is not None
    assert c.claim_scope == "since_2015"
    assert f["fdr_family"] == metric_family("fastball_velo_change") == "velocity"


def test_velo_steady_pitcher_is_silent(conn) -> None:
    _roster(conn, [1])
    _season(conn, 1, [95.0, 95.1, 94.9, 95.0, 95.2, 95.0, 94.9, 95.1], [BASE_MIX] * 8)
    assert FastballVeloChangeDetector().run(conn, AS_OF) == []


def test_pre_statcast_and_postseason_rows_excluded(conn) -> None:
    _roster(conn, [1])
    for i, v in enumerate([95.0] * 7 + [90.0] * 6):
        _add_game(conn, 1, i, BASE_MIX, v, game_type="P")
    assert FastballVeloChangeDetector().run(conn, AS_OF) == []


def test_unavailable_pitcher_not_featured(conn) -> None:
    _roster(conn, [1])
    conn.execute("UPDATE team_rosters SET status = 'Injured 60-Day'")
    _season(conn, 1, [95.0] * 7 + [92.0] * 6, [BASE_MIX] * 13)
    assert FastballVeloChangeDetector().run(conn, AS_OF) == []


def test_mix_change_fires(conn) -> None:
    _roster(conn, [2])
    _season(conn, 2, [95.0] * 24, NEW_MIX)
    out = PitchMixChangeDetector().run(conn, AS_OF)
    assert len(out) == 1
    f = out[0].facts_json["facts"]
    assert f["delta_points"] >= 10 and f["pitch_type"] in ("FF", "CH")
    assert out[0].rarity_evidence is not None
    assert f["fdr_family"] == "pitch_mix"


def _shape(c, pid: int, first_game: int, called: str, speed: float, side: float) -> None:
    c.execute(
        "UPDATE statcast_pitches SET release_speed = ?, pfx_x = ?, pfx_z = 0.2 "
        "WHERE pitcher_id = ? AND game_pk >= ? AND pitch_type = ?",
        [speed, side, pid, pid * 1000 + first_game, called],
    )


@pytest.mark.parametrize("speed", [86.0, 78.0])
def test_a_renamed_pitch_is_not_a_change_but_a_new_shape_is(conn, speed) -> None:
    _roster(conn, [9])
    old, new = {"FF": 40, "SL": 25}, {"FF": 40, "ST": 25}
    _season(conn, 9, [95.0] * 24, [old] * 12 + [new] * 12)
    _shape(conn, 9, 0, "FF", 95.0, -0.5)
    _shape(conn, 9, 0, "SL", 86.0, 0.4)
    _shape(conn, 9, 0, "ST", speed, 0.4 if speed == 86.0 else 1.4)
    day = date(2026, 4, 1) + timedelta(days=5 * 23)
    found = [d.run(conn, day) for d in (PitchMixChangeDetector(), NewPitchDetector())]
    assert [bool(f) for f in found] == ([False, False] if speed == 86.0 else [True, True])


def test_a_new_pitch_near_an_old_one_he_still_throws_is_kept(conn) -> None:
    _roster(conn, [9])
    old, new = {"FF": 40, "SL": 25}, {"FF": 20, "SL": 25, "ST": 20}
    _season(conn, 9, [95.0] * 24, [old] * 12 + [new] * 12)
    _shape(conn, 9, 0, "FF", 95.0, -0.5)
    _shape(conn, 9, 0, "SL", 86.0, 0.4)
    _shape(conn, 9, 0, "ST", 84.0, 0.8)
    assert NewPitchDetector().run(conn, date(2026, 4, 1) + timedelta(days=5 * 23))


def test_a_renamed_pitch_he_also_throws_more_is_not_called_new(conn) -> None:
    _roster(conn, [9])
    _season(conn, 9, [95.0] * 24, [{"FF": 55, "SL": 10}] * 12 + [{"FF": 25, "ST": 40}] * 12)
    _shape(conn, 9, 0, "FF", 95.0, -0.5)
    _shape(conn, 9, 0, "SL", 86.0, 0.4)
    _shape(conn, 9, 0, "ST", 86.0, 0.4)
    assert not NewPitchDetector().run(conn, date(2026, 4, 1) + timedelta(days=5 * 23))


def test_swapping_a_pitch_for_a_nearby_one_is_a_change(conn) -> None:
    _roster(conn, [9])
    _season(conn, 9, [95.0] * 24, [{"FF": 40, "SL": 25}] * 12 + [{"FF": 40, "KC": 25}] * 12)
    _shape(conn, 9, 0, "FF", 95.0, -0.5)
    _shape(conn, 9, 0, "SL", 86.0, 0.4)
    _shape(conn, 9, 0, "KC", 82.0, 0.7)  # 1.8 lookalike units away
    day = date(2026, 4, 1) + timedelta(days=5 * 23)
    assert PitchMixChangeDetector().run(conn, day) and NewPitchDetector().run(conn, day)


def test_no_shape_on_file_in_his_first_outings_does_not_stop_the_staff(conn) -> None:
    _roster(conn, [9])
    old, new = {"FF": 40, "SL": 25}, {"FF": 20, "SL": 25, "ST": 20}
    _season(conn, 9, [95.0] * 24, [old] * 12 + [new] * 12)
    for name in ("FF", "SL", "ST"):
        _shape(conn, 9, 0, name, 90.0, 0.0)
    conn.execute("UPDATE statcast_pitches SET pfx_x = NULL WHERE game_pk < 9005")
    assert NewPitchDetector().run(conn, date(2026, 4, 1) + timedelta(days=5 * 23))


def test_new_pitch_fires_and_known_pitch_does_not(conn) -> None:
    _roster(conn, [3, 4])
    _season(conn, 3, [95.0] * 22, [BASE_MIX] * 11 + [{"FF": 30, "SL": 20, "CH": 10, "KC": 8}] * 11)
    _season(conn, 4, [95.0] * 22, [BASE_MIX] * 22)
    out = NewPitchDetector().run(conn, AS_OF)
    assert [c.facts_json["facts"]["padre_player_id"] for c in out] == [3]
    assert out[0].facts_json["facts"]["pitch_type"] == "KC"
    assert out[0].rarity_evidence is not None
    assert metric_family("new_pitch") == metric_family("pitch_mix_change")


def test_a_pitch_added_long_before_the_season_ended_is_dated_not_called_late(conn) -> None:
    _roster(conn, [3])
    _season(conn, 3, [95.0] * 22, [BASE_MIX] * 9 + [{"FF": 30, "SL": 20, "CH": 10, "KC": 8}] * 13)
    (found,) = NewPitchDetector().run(conn, date(2026, 12, 28))
    headline = found.facts_json["headline"]
    assert "late in the season" not in headline
    assert "on May 16:" in headline and "in his first" in headline


def test_staff_includes_non_active_and_season_line(conn) -> None:
    _roster(conn, [1])
    conn.execute("UPDATE team_rosters SET status = 'Injured 15-Day'")
    conn.execute(
        "INSERT INTO player_season_pitching (player_id, player_name, season, team_id) "
        "VALUES (7, 'Arrival, New', 2026, 135)"
    )
    assert {p for p, _ in staff_pitcher_ids(conn, 2026)} == {1, 7}


def _frame(velo: float, whiffs: int, fb: int = 200) -> pd.DataFrame:
    rows = [
        {"pitch_type": "FF", "release_speed": velo, "description": "ball", "game_type": "R"}
    ] * fb
    rows += [
        {
            "pitch_type": "SL",
            "release_speed": 85.0,
            "description": "swinging_strike",
            "game_type": "R",
        }
    ] * whiffs
    rows += [
        {"pitch_type": "SL", "release_speed": 85.0, "description": "foul", "game_type": "R"}
    ] * 100
    return pd.DataFrame(rows)


def test_league_sample_and_percentiles(conn) -> None:
    pitchers: list[tuple[int, str | None]] = [(100 + i, f"L{i}") for i in range(40)]
    frames = {pid: _frame(90.0 + i * 0.2, 20 + i) for i, (pid, _) in enumerate(pitchers)}
    res = ingest_league_sample(
        conn, 2026, pitchers, fetch=lambda s, e, pid: frames[pid], delay_seconds=0
    )
    assert all(n > 0 for n in res.values())
    _season(conn, 1, [99.0] * 8, [BASE_MIX] * 8)
    conn.execute("UPDATE statcast_pitches SET description='foul'")
    assert compute_pitch_percentiles(conn, 2026) > 0
    row = conn.execute(
        "SELECT percentile, population, is_padre FROM pitch_league_percentiles "
        "WHERE pitcher_id = 1 AND metric = 'fb_velo'"
    ).fetchone()
    assert row == (100.0, 41, True)
    assert conn.execute(
        "SELECT COUNT(*) FROM statcast_pitches WHERE pitcher_id >= 100"
    ).fetchone() == (0,)


def test_thin_population_stores_nothing(conn) -> None:
    ingest_league_sample(
        conn, 2026, [(100, "L")], fetch=lambda s, e, p: _frame(93.0, 30), delay_seconds=0
    )
    assert compute_pitch_percentiles(conn, 2026) == 0


def test_cli_loads_the_pitching_change_detectors() -> None:
    code = (
        "from padres_analytics.cli import _load_detectors\n"
        "from padres_analytics.detect.base import all_detectors\n"
        "_load_detectors()\n"
        "print(sorted(all_detectors()))"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    ).stdout

    for name in ("fastball_velo_change", "pitch_mix_change", "new_pitch"):
        assert name in out


def _mix_candidate(conn, as_of: date):
    _roster(conn, [2])
    _season(conn, 2, [95.0] * 24, NEW_MIX)
    (cand,) = PitchMixChangeDetector().run(conn, as_of)
    return cand.facts_json


def test_headline_is_past_tense_once_the_season_is_over(conn) -> None:
    headline = _mix_candidate(conn, date(2026, 9, 1))["headline"]

    assert " threw his " in headline and "of the season" in headline
    assert "is throwing" not in headline


def test_headline_is_present_while_games_are_recent(conn) -> None:
    headline = _mix_candidate(conn, date(2026, 7, 28))["headline"]

    assert " is throwing his " in headline and "of the season" not in headline


def test_mix_gap_is_the_difference_of_the_shares_shown(conn) -> None:
    facts_json = _mix_candidate(conn, AS_OF)
    f = facts_json["facts"]

    assert abs(round(f["recent_share_pct"] - f["baseline_share_pct"], 1)) == f["delta_points"]
    assert f"{f['recent_share_pct']:.1f}%" in facts_json["headline"]
    assert f"{f['baseline_share_pct']:.1f}%" in facts_json["headline"]


def test_mix_shares_are_pooled_not_averaged_per_outing(conn) -> None:
    _roster(conn, [2])
    recent = [{"FF": 6, "SL": 40, "CH": 40}, {"FF": 3, "SL": 10, "CH": 10}] * 6
    _season(conn, 2, [95.0] * 24, [BASE_MIX] * 12 + recent)
    (cand,) = PitchMixChangeDetector().run(conn, AS_OF)
    f = cand.facts_json["facts"]
    kind, last = str(f["pitch_type"]), recent[-f["recent_games"] :]
    pooled = 100 * sum(g[kind] for g in last) / sum(sum(g.values()) for g in last)
    outing_mean = sum(100 * g[kind] / sum(g.values()) for g in last) / len(last)
    assert round(pooled, 1) != round(outing_mean, 1)
    assert f["recent_share_pct"] == round(pooled, 1)
