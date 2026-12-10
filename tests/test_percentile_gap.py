"""Tests for the percentile-versus-outcome detector."""

from __future__ import annotations

from datetime import date

import duckdb
import pytest

from padres_analytics.detect import percentile_gap
from padres_analytics.detect.percentile_gap import PercentileOutcomeGapDetector

AS_OF = date(2026, 12, 10)


def _conn(*, padre_hr: int = 25, hard_hit: int = 98) -> duckdb.DuckDBPyConnection:
    c = duckdb.connect()
    c.execute(
        "CREATE TABLE player_season_batting (player_id INT, player_name VARCHAR, season INT, "
        "team_id INT, hr INT, pa INT)"
    )
    c.execute(
        "CREATE TABLE statcast_batter_percentile_ranks (player_id INT, year INT, "
        "hard_hit_percent DOUBLE)"
    )
    for i in range(60):  # a league whose hard-hit tracks its home runs
        c.execute("INSERT INTO player_season_batting VALUES (?,?,2026,200,?,600)", [i, f"P{i}", i])
        c.execute(
            "INSERT INTO statcast_batter_percentile_ranks VALUES (?,2026,?)", [i, i * 100 // 60]
        )
    c.execute(
        "INSERT INTO player_season_batting VALUES (1000,'Tatis Jr., Fernando',2026,135,?,700)",
        [padre_hr],
    )
    c.execute("INSERT INTO statcast_batter_percentile_ranks VALUES (1000,2026,?)", [hard_hit])
    c.execute(
        "INSERT INTO player_season_batting VALUES (1001,'Short, Sam',2026,135,3,100)"
    )  # < 300 PA
    c.execute("INSERT INTO statcast_batter_percentile_ranks VALUES (1001,2026,99)")
    return c


@pytest.fixture(autouse=True)
def _covered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(percentile_gap, "_supported", lambda *_: True)


def test_hard_contact_without_the_home_runs_is_emitted() -> None:
    (cand,) = PercentileOutcomeGapDetector().run(_conn(padre_hr=25), AS_OF)
    f = cand.facts_json["facts"]
    assert f["hard_hit_percentile"] == 98 and f["hr_rate_percentile"] < 68
    assert f["gap_points"] >= 30 and f["hr"] == 25 and f["pa"] == 700
    assert "Fernando Tatis Jr." in cand.facts_json["headline"]
    assert "98th percentile in hard-hit rate" in cand.facts_json["headline"]
    assert cand.claim_scope == "since_2015"
    assert cand.rarity_evidence is not None and cand.rarity_evidence.kind == "rank"


def test_agreement_is_silent_and_small_samples_are_excluded() -> None:
    assert PercentileOutcomeGapDetector().run(_conn(padre_hr=55, hard_hit=98), AS_OF) == []


def test_homers_beyond_the_contact_quality_reads_the_other_way() -> None:
    (cand,) = PercentileOutcomeGapDetector().run(_conn(padre_hr=59, hard_hit=20), AS_OF)
    assert "more home runs than his contact quality says" in cand.facts_json["headline"]


def test_blocked_by_coverage_returns_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(percentile_gap, "_supported", lambda *_: False)
    assert PercentileOutcomeGapDetector().run(_conn(), AS_OF) == []


def test_only_elite_contact_gets_the_harder_than_almost_everyone_line() -> None:
    (cand,) = PercentileOutcomeGapDetector().run(_conn(padre_hr=3, hard_hit=60), AS_OF)
    head = cand.facts_json["headline"]
    assert "harder than almost everyone" not in head and "ranks in the 60th percentile" in head


def test_a_traded_player_is_one_row_with_his_whole_season() -> None:
    c = _conn(padre_hr=55)  # Tatis agrees with his contact: silent
    for team, pa in ((200, 200), (135, 250)):  # two stints, neither alone reaches 300 PA
        c.execute(
            "INSERT INTO player_season_batting VALUES (1002,'Moved, Mo',2026,?,0,?)", [team, pa]
        )
    c.execute("INSERT INTO statcast_batter_percentile_ranks VALUES (1002,2026,98)")
    (cand,) = PercentileOutcomeGapDetector().run(c, AS_OF)
    f = cand.facts_json["facts"]
    assert f["player_id"] == 1002 and f["pa"] == 450 and f["hr"] == 0
    assert cand.facts_json["n"] == 62  # 60 league hitters + Tatis + Moved, each once


def test_a_player_with_no_padres_stint_is_not_a_padre() -> None:
    c = _conn(padre_hr=55)
    c.execute("INSERT INTO player_season_batting VALUES (1003,'Away, Al',2026,200,0,600)")
    c.execute("INSERT INTO statcast_batter_percentile_ranks VALUES (1003,2026,98)")
    assert PercentileOutcomeGapDetector().run(c, AS_OF) == []
