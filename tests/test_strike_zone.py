from __future__ import annotations

import duckdb
import numpy as np
import pandas as pd
import pytest

from padres_analytics.study.trees import _node_approach

SUBJECT = 40


@pytest.fixture
def two_zones() -> duckdb.DuckDBPyConnection:
    """Every hitter meets and swings at the same pitches in both years; only the zone moves."""
    rng = np.random.default_rng(1)
    frames = []
    for batter in range(1, SUBJECT + 1):
        x, z = rng.uniform(-1.4, 1.4, 900), rng.uniform(1.0, 4.2, 900)
        swing = np.abs(x) + np.abs(z - 2.6) < 1.5
        drop = 0.75 if batter == SUBJECT else 0.02 * (batter % 5)
        for season in (2025, 2026):
            top = 3.8 - drop * (season == 2026)
            outside = (np.abs(x) > 0.83) | (z > top + 0.121) | (z < 1.6 - 0.121)
            # A few extra swings, so hitters differ from year to year by chance.
            offers = swing | (rng.random(900) < 0.02)
            frames.append(
                pd.DataFrame(
                    {
                        "batter_id": batter, "batter_name": "P", "season": season,
                        "game_date": f"{season}-05-01", "pitch_type": "FF", "game_type": "R",
                        "zone": np.where(outside, 11, 5), "p_throws": "R",
                        "description": np.where(offers, "foul", "ball"),
                        "plate_x": x, "plate_z": z, "sz_top": top, "sz_bot": 1.6,
                    }
                )
            )  # fmt: skip
    pitches = pd.concat(frames)  # noqa: F841 - read by DuckDB
    conn = duckdb.connect()
    conn.execute("CREATE TABLE statcast_batter_pitches AS SELECT * FROM pitches")
    return conn


def test_a_moved_strike_zone_is_not_a_changed_approach(two_zones) -> None:
    node = _node_approach(two_zones, SUBJECT, 2026)
    assert node.verdict == "quiet", node.finding
    assert "2026 strike zone" in (node.claim_scope or "")


@pytest.mark.parametrize("lost", ["sz_top", "plate_z"])
def test_without_a_zone_or_height_the_seasons_are_not_compared(two_zones, lost) -> None:
    two_zones.execute(
        f"UPDATE statcast_batter_pitches SET {lost} = NULL WHERE batter_id = ? AND season = 2026",
        [SUBJECT],
    )
    node = _node_approach(two_zones, SUBJECT, 2026)
    assert node.verdict == "insufficient"
    assert "unavailable" in (node.reason or "")
