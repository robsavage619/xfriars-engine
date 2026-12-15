from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pytest

from padres_analytics.study.schedule_audit import audit

DB = Path("/Users/robsavage/Projects/padres-analytics/data/duckdb/padres.db")
CHECK = Path(
    "/Users/robsavage/.codex/visualizations/2026/12/13/01a26e55-28d1-7861-b675-3b96ecf6e9e6/"
    "simulation/check.json"
)


def test_a_tiny_league_has_hand_computable_numbers():
    rows = [
        ("2026-06-01", 1, 2, 3, 1, "F"),
        ("2026-06-02", 2, 1, 0, 2, "F"),
        ("2026-07-01", 1, 2, None, None, "S"),
        ("2026-07-02", 2, 1, None, None, "S"),
    ]
    out = audit(rows, 1, "2026-06-30", 3)
    assert out.home_rate == pytest.approx(0.5) and out.wins == 2 and out.games == 2
    assert len(out.probs) == 2 and out.probs[0] == pytest.approx(out.probs[1])  # home share .5
    assert out.expected_wins == pytest.approx(2 + sum(out.probs))
    assert 0 < out.p_at_least < 1


def test_unusable_games_before_the_cutoff_are_refused():
    with pytest.raises(ValueError):
        audit([("2026-06-01", 1, 2, None, None, "S")], 1, "2026-06-30", 1)
    with pytest.raises(ValueError):
        audit([("2026-06-01", 1, 2, 2, 2, "F")], 1, "2026-06-30", 1)
    with pytest.raises(ValueError):
        audit([("2026-07-01", 1, 2, None, None, "S")], 1, "2026-06-30", 1)


@pytest.mark.skipif(not (DB.exists() and CHECK.exists()), reason="laptop database or check.json")
def test_section_13_1_reproduces_on_the_laptop_database():
    con = duckdb.connect(str(DB), read_only=True)
    rows = con.execute(
        "SELECT game_date::varchar, home_team_id, away_team_id, home_score, away_score, status "
        "FROM game_schedule WHERE season = 2026 AND game_type = 'R' ORDER BY game_date, game_pk"
    ).fetchall()
    ref = json.loads(CHECK.read_text())
    out = audit(rows, 135, ref["cutoff"], 90)
    assert (out.wins, out.games, out.games_seen) == (
        ref["padres_wins"],
        ref["padres_games"],
        ref["games_seen"],
    )
    assert len(out.probs) == ref["games_left"]
    assert out.home_rate == pytest.approx(ref["home_rate"], abs=1e-12)
    base = ref["cases"][0]
    assert out.expected_wins == pytest.approx(base["exact_wins"], abs=1e-9)
    assert out.p_at_least == pytest.approx(base["exact_p90"], abs=1e-9)
