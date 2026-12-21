from __future__ import annotations

from datetime import date, timedelta
from itertools import pairwise
from pathlib import Path

import duckdb
import pytest

from padres_analytics.storage.schemas import initialize
from padres_analytics.study import forecast_rehearsal as fr

START = date(2016, 4, 1)
_AB = {"n": 0}


@pytest.fixture
def db(tmp_path: Path) -> duckdb.DuckDBPyConnection:
    conn = duckdb.connect(str(tmp_path / "p.db"))
    initialize(conn)
    return conn


def pas(db, batter, n, day, w=0.9, event="single", est: float | None = 0.9):
    rows = []
    for _ in range(n):
        _AB["n"] += 1
        rows.append(
            [_AB["n"] % 7 + 1000, _AB["n"], 1, batter, event, day.isoformat(), 2016, "R",
             "Top", w, 1, est]
        )  # fmt: skip
    db.executemany(
        "INSERT INTO statcast_all_pitches (game_pk, at_bat_number, pitch_number, batter, events, "
        "game_date, season, game_type, inning_topbot, woba_value, woba_denom, "
        "estimated_woba_using_speedangle) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        rows,
    )


def seed_season(db):
    pas(db, 1, 1, START)
    pas(db, 1, 1, date(2016, 9, 30))


def test_plan_spacing_refusal_and_hash(db):
    seed_season(db)
    cuts = fr.plan(db, 2016)
    assert len(cuts) == 5 and cuts[0] == START + timedelta(days=30)
    assert all((b - a).days == 30 for a, b in pairwise(cuts))
    assert cuts[-1] + timedelta(days=30) <= date(2016, 9, 30)
    assert fr.plan_hash({2016: cuts}) == fr.plan_hash({2016: fr.plan(db, 2016)})
    with pytest.raises(fr.RehearsalError):
        fr.plan(db, 2020)


def test_cohort_edge_regression_midpoint_and_zero_opportunity(db):
    cutoff = date(2016, 5, 1)
    pas(db, 10, 220, date(2016, 4, 10), w=0.9, est=0.9)
    pas(db, 20, 220, date(2016, 4, 10), w=0.3, est=0.3)
    pas(db, 30, 100, date(2016, 4, 10), w=0.6, est=0.6)
    pas(db, 40, 99, date(2016, 4, 10), w=0.6, est=0.6)
    pas(db, 10, 10, cutoff + timedelta(days=5), w=0.6)
    pas(db, 30, 10, cutoff + timedelta(days=6), w=0.6)
    fr._load(db, 2016)
    frame = fr._cutoff_frame(db, cutoff)
    assert set(frame["cohort"]) == {10, 20, 30}
    league = (220 * 0.9 + 220 * 0.3 + 100 * 0.6 + 99 * 0.6) / (220 + 220 + 100 + 99)
    assert frame["league_woba"] == pytest.approx(league)
    assert frame["cohort"][10]["actual"] == pytest.approx(0.5 * 0.9 + 0.5 * league)
    w = fr.window(db, cutoff)
    assert w["zero_opportunity"] == 1 and {r["batter"] for r in w["scored"]} == {10, 30}


def test_missing_estimates_block_a_hitter_for_every_forecast(db):
    cutoff = date(2016, 5, 1)
    pas(db, 1, 90, date(2016, 4, 10), w=0.5, est=0.5)
    pas(db, 1, 10, date(2016, 4, 11), w=0.9, est=None)
    pas(db, 2, 120, date(2016, 4, 10), w=0.5, est=0.5)
    fr._load(db, 2016)
    frame = fr._cutoff_frame(db, cutoff)
    assert frame["blocked"] == 1 and set(frame["cohort"]) == {2}


def test_window_bounds_and_later_rows_change_nothing(db):
    cutoff = date(2016, 5, 1)
    pas(db, 1, 120, date(2016, 4, 10), w=0.4, est=0.4)
    pas(db, 1, 1, cutoff, w=0.0)
    pas(db, 1, 1, cutoff + timedelta(days=1), w=0.9)
    pas(db, 1, 1, cutoff + timedelta(days=30), w=0.9)
    fr._load(db, 2016)
    before = fr.window(db, cutoff)
    assert before["scored"][0]["pa_out"] == 2
    pas(db, 1, 5, cutoff + timedelta(days=31), w=0.0)
    pas(db, 2, 300, cutoff + timedelta(days=40), w=0.9)
    fr._load(db, 2016)
    assert fr.window(db, cutoff) == before


def test_summarize_hand_case_and_seed_stability():
    rows = [
        {"batter": b, "pa_out": 20.0, "e_actual": 0.05, "e_expected": 0.03, "e_league": 0.04}
        for b in (1, 2, 3, 1)
    ]
    out = fr.summarize(rows)
    assert out["n"] == 4 and out["hitters"] == 3
    assert out["vs_actual"]["mean_diff_points"] == pytest.approx(20.0)
    assert out["vs_league"]["mean_diff_points"] == pytest.approx(10.0)
    assert out["vs_actual"]["ci95_points"] == [20.0, 20.0]
    assert fr.summarize(rows) == out
    assert fr.summarize([]) == {"n": 0}


def test_rehearse_refuses_a_season_whose_pa_check_fails(db):
    seed_season(db)
    out = fr.rehearse(db, (2016,))
    assert "2016" in out["seasons_refused"] and out["seasons_run"] == []
    assert out["status"].startswith("exploratory")


def _sums(db, batter):
    return db.execute(
        "SELECT round(sum(w), 6), round(sum(x), 6), sum(d) FROM _pa WHERE batter = ?", [batter]
    ).fetchone()


def _mixed(db, batter):
    day = date(2016, 4, 10)
    pas(db, batter, 1, day, w=0.9, event="single", est=0.9)
    pas(db, batter, 1, day, w=0.9, event="field_error", est=0.2)
    pas(db, batter, 1, day, w=0.2, event="sac_bunt", est=0.1)
    pas(db, batter, 1, day, w=0.4, event="intent_walk", est=None)
    db.execute("UPDATE statcast_all_pitches SET woba_denom = 0 "
               "WHERE batter = ? AND events IN ('sac_bunt', 'intent_walk')", [batter])  # fmt: skip


def test_raw_crediting_stays_the_default(db):
    _mixed(db, 5)
    fr._load(db, 2016)
    assert _sums(db, 5) == (2.4, 1.6, 2)


def test_six_event_crediting_counts_only_the_woba_events(db):
    _mixed(db, 5)
    fr._load(db, 2016, credit="six")
    assert _sums(db, 5) == (0.9, 1.1, 2)
    with pytest.raises(fr.RehearsalError):
        fr._load(db, 2016, credit="published")


def test_rehearse_reports_its_crediting_and_season_choice(db):
    seed_season(db)
    out = fr.rehearse(db, (2016,), credit="six")
    assert out["credit"] == "six" and out["seasons_requested"] == [2016]
    assert fr.rehearse(db, (2016,))["credit"] == "raw"


def test_weighted_interval_matches_the_weighted_point_and_leaves_the_rest_alone():
    rows = [
        {"batter": 1, "pa_out": 10.0, "e_actual": 0.05, "e_expected": 0.03, "e_league": 0.04},
        {"batter": 2, "pa_out": 30.0, "e_actual": 0.05, "e_expected": 0.04, "e_league": 0.04},
        {"batter": 3, "pa_out": 60.0, "e_actual": 0.05, "e_expected": 0.05, "e_league": 0.04},
    ]
    out = fr.summarize(rows)["vs_actual"]
    point = (10 * 20 + 30 * 10 + 0) / 100
    assert out["pa_weighted_diff_points"] == pytest.approx(point)
    lo, hi = out["pa_weighted_ci95_points"]
    assert 0 <= lo <= point <= hi <= 20
    assert out["pa_weighted_detectable_effect_points"] > 0
    same = [{**r, "pa_out": 25.0} for r in rows]
    eq = fr.summarize(same)["vs_actual"]
    assert eq["pa_weighted_ci95_points"] == eq["ci95_points"]
    assert fr.summarize(rows) == fr.summarize(rows)


def test_an_incomplete_rehearsal_is_not_recorded(db):
    report = {"summary": {"n": 0}, "seasons_refused": {"2016": "x"}, "credit": "raw",
              "seasons_requested": [2016], "plan_sha256": "abc"}  # fmt: skip
    with pytest.raises(fr.RehearsalError, match="incomplete"):
        fr.record(db, "q", report)
    assert db.execute("SELECT COUNT(*) FROM lab_power_rehearsals").fetchone()[0] == 0
