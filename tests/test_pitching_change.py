"""Pitch percentiles, league-sample ingest, and the pitching-change detectors (offline)."""

from __future__ import annotations

import subprocess
import sys
from datetime import date, timedelta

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
    permutation_p,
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


def test_permutation_p_resolution() -> None:
    assert permutation_p([1, 2, 3, 4, 5], [9, 9, 9]) == pytest.approx(1 / 56)


def test_velo_change_fires_with_evidence_and_family(conn) -> None:
    _roster(conn, [1])
    velos = [95.0, 95.2, 94.8, 95.1, 95.0, 94.9, 95.2, 93.0, 92.8, 93.1]
    _season(conn, 1, velos, [BASE_MIX] * 10)
    out = FastballVeloChangeDetector().run(conn, AS_OF)
    assert len(out) == 1
    c = out[0]
    f = c.facts_json["facts"]
    assert f["direction"] == "down" and f["delta_mph"] >= 1.0
    assert c.rarity_evidence is not None and c.rarity_evidence.tail() is not None
    assert c.claim_scope == "since_2015"
    assert f["fdr_family"] == metric_family("fastball_velo_change") == "velocity"


def test_velo_steady_pitcher_is_silent(conn) -> None:
    _roster(conn, [1])
    _season(conn, 1, [95.0, 95.1, 94.9, 95.0, 95.2, 95.0, 94.9, 95.1], [BASE_MIX] * 8)
    assert FastballVeloChangeDetector().run(conn, AS_OF) == []


def test_pre_statcast_and_postseason_rows_excluded(conn) -> None:
    _roster(conn, [1])
    for i, v in enumerate([95.0] * 5 + [90.0] * 3):
        _add_game(conn, 1, i, BASE_MIX, v, game_type="P")
    assert FastballVeloChangeDetector().run(conn, AS_OF) == []


def test_unavailable_pitcher_not_featured(conn) -> None:
    _roster(conn, [1])
    conn.execute("UPDATE team_rosters SET status = 'Injured 60-Day'")
    _season(conn, 1, [95.0] * 7 + [92.0] * 3, [BASE_MIX] * 10)
    assert FastballVeloChangeDetector().run(conn, AS_OF) == []


def test_mix_change_fires(conn) -> None:
    _roster(conn, [2])
    mixes = [{"FF": 30, "SL": 20, "CH": 10}] * 7 + [{"FF": 20, "SL": 20, "CH": 20}] * 3
    _season(conn, 2, [95.0] * 10, mixes)
    out = PitchMixChangeDetector().run(conn, AS_OF)
    assert len(out) == 1
    f = out[0].facts_json["facts"]
    assert f["delta_points"] >= 10 and f["pitch_type"] in ("FF", "CH")
    assert out[0].rarity_evidence is not None
    assert f["fdr_family"] == "pitch_mix"


def test_new_pitch_fires_and_known_pitch_does_not(conn) -> None:
    _roster(conn, [3, 4])
    _season(conn, 3, [95.0] * 10, [BASE_MIX] * 7 + [{"FF": 30, "SL": 20, "CH": 10, "KC": 8}] * 3)
    _season(conn, 4, [95.0] * 10, [BASE_MIX] * 10)
    out = NewPitchDetector().run(conn, AS_OF)
    assert [c.facts_json["facts"]["padre_player_id"] for c in out] == [3]
    assert out[0].facts_json["facts"]["pitch_type"] == "KC"
    assert out[0].rarity_evidence is not None
    assert metric_family("new_pitch") == metric_family("pitch_mix_change")


def test_strict_bh_drops_marginal_tests(conn, monkeypatch) -> None:
    """Red-green: advisory keeps a marginal move, strict BH over a big family drops it."""
    marginal = [95.0, 96.0, 94.0, 95.5, 94.5, 95.2, 94.8, 93.9, 94.1, 94.0]
    for pid in range(10, 40):
        _season(
            conn, pid, [95.0, 95.4, 94.6, 95.2, 94.8, 95.1, 94.9, 95.0, 95.3, 94.8], [BASE_MIX] * 10
        )
    _season(conn, 9, marginal, [BASE_MIX] * 10)
    _roster(conn, [9, *range(10, 40)])
    monkeypatch.setattr(pc, "_fdr_config", lambda: (0.05, "advisory"))
    adv = FastballVeloChangeDetector().run(conn, AS_OF)
    monkeypatch.setattr(pc, "_fdr_config", lambda: (0.05, "strict"))
    strict = FastballVeloChangeDetector().run(conn, AS_OF)
    assert len(adv) >= 1 and len(strict) < len(adv)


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
    mixes = [{"FF": 30, "SL": 20, "CH": 10}] * 7 + [{"FF": 20, "SL": 21, "CH": 19}] * 3
    _season(conn, 2, [95.0] * 10, mixes)
    (cand,) = PitchMixChangeDetector().run(conn, as_of)
    return cand.facts_json


def test_headline_is_past_tense_once_the_season_is_over(conn) -> None:
    headline = _mix_candidate(conn, AS_OF)["headline"]

    assert " threw his " in headline and "of the season" in headline
    assert "is throwing" not in headline


def test_headline_is_present_while_games_are_recent(conn) -> None:
    headline = _mix_candidate(conn, date(2026, 5, 20))["headline"]

    assert " is throwing his " in headline and "of the season" not in headline


def test_mix_gap_is_the_difference_of_the_shares_shown(conn) -> None:
    facts_json = _mix_candidate(conn, AS_OF)
    f = facts_json["facts"]

    assert abs(round(f["recent_share_pct"] - f["baseline_share_pct"], 1)) == f["delta_points"]
    assert f"{f['recent_share_pct']:.1f}%" in facts_json["headline"]
    assert f"{f['baseline_share_pct']:.1f}%" in facts_json["headline"]


def test_mix_shares_are_pooled_not_averaged_per_outing(conn) -> None:
    _roster(conn, [2])
    base = [{"FF": 30, "SL": 20, "CH": 10}] * 7
    recent = [
        {"FF": 10, "SL": 40, "CH": 10},
        {"FF": 50, "SL": 10, "CH": 10},
        {"FF": 50, "SL": 10, "CH": 10},
    ]
    _season(conn, 2, [95.0] * 10, base + recent)
    games_by, names = pc._subjects(conn, 2026, AS_OF)

    result = PitchMixChangeDetector._test(2, names[2], games_by[2], AS_OF)

    assert result is not None
    f = result[0].facts
    ptype = str(f["pitch_type"])
    last = games_by[2][-3:]
    pooled = 100 * sum(g.counts.get(ptype, 0) for g in last) / sum(g.total for g in last)
    outing_mean = sum(100 * g.counts.get(ptype, 0) / g.total for g in last) / 3
    assert round(pooled, 1) != round(outing_mean, 1)
    assert f["recent_share_pct"] == round(pooled, 1)
