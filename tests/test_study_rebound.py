"""The rebound node compares hitters who started at the same wOBA (A5-03)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from padres_analytics.study.dossier import StudyNode
from padres_analytics.study.trees import _node_comps

YEAR = 2025


def _seasons(seed: int, worth: float = 0.0, lose_jobs: bool = False) -> pd.DataFrame:
    """Eleven seasons of 330 hitters; a gap is worth ``worth`` per point the next year."""
    rng = np.random.default_rng([5, 3, seed])
    n = 330
    talent = rng.normal(0.320, 0.028, n)
    gap, playing, out = np.zeros(n), np.ones(n, bool), []
    for year in range(YEAR - 10, YEAR + 1):
        woba = talent + worth * gap + rng.normal(0, 0.027, n)
        est = woba + rng.normal(0, 0.022, n)
        gap = est - woba
        out.append(
            pd.DataFrame(
                {"player_id": np.arange(n) + 1, "player_name": "Hitter, T", "year": year,
                 "pa": 450, "bip": 300, "ba": 0.25, "est_ba": 0.25, "slg": 0.4, "est_slg": 0.4,
                 "woba": woba, "est_woba": est}
            )[playing]
        )  # fmt: skip
        if lose_jobs:
            playing = est + rng.normal(0, 0.02, n) > 0.300
    return pd.concat(out)


def _numbers(node: StudyNode) -> dict[str, float]:
    return {k: float(v) for k, v in node.facts.items()}


def _ask(conn, seasons: pd.DataFrame, woba: float, gap: float = 0.030) -> StudyNode:
    conn.execute("DELETE FROM statcast_batting_expected")
    conn.register("_s", seasons[seasons["player_id"] != 1])
    conn.execute("INSERT INTO statcast_batting_expected BY NAME SELECT * FROM _s")
    conn.unregister("_s")
    return _node_comps(conn, 1, YEAR, gap, woba)[0]


@pytest.mark.parametrize("woba", [0.290, 0.350])
def test_no_gap_effect_is_not_called_one_at_either_end(padres_db, woba) -> None:
    """The old answer followed the hitter's own wOBA: worse than .320 hurt, better helped."""
    said = [_ask(padres_db, _seasons(s), woba).verdict for s in range(20)]
    assert said.count("fired") <= 2


@pytest.mark.parametrize(("woba", "gap"), [(0.290, 0.030), (0.350, 0.030), (0.350, -0.030)])
def test_a_real_gap_effect_is_found_with_its_size(padres_db, woba, gap) -> None:
    nodes = [_ask(padres_db, _seasons(s, worth=0.6), woba, gap) for s in range(10)]
    hits = [n for n in nodes if n.verdict == "fired"]
    assert len(hits) >= 9
    assert np.mean([_numbers(n)["net_effect"] for n in hits]) == pytest.approx(0.6 * gap, abs=0.004)


def test_both_groups_start_level_and_the_node_shows_it(padres_db) -> None:
    facts = _numbers(_ask(padres_db, _seasons(1), 0.350))
    assert abs(facts["treated_start_woba"] - facts["control_start_woba"]) <= 0.005
    assert facts["start_woba_before_matching"] < 0.330


def test_hitters_who_never_came_back_are_counted(padres_db) -> None:
    facts = _numbers(_ask(padres_db, _seasons(1, lose_jobs=True), 0.290))
    for group in ("treated", "control"):
        assert facts[f"{group}_never_returned"] > 0
        assert facts[f"{group}_n"] + facts[f"{group}_never_returned"] == facts[f"{group}_seasons"]


def test_a_range_that_holds_nothing_and_something_is_not_called(padres_db) -> None:
    """A few noisy seasons cannot say 'worth nothing' any more than 'worth something'."""
    node = _ask(padres_db, _seasons(3).query("year >= 2024"), 0.320)
    assert node.verdict == "insufficient"
    assert "can't be called" in node.reason
