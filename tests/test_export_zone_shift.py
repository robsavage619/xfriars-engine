"""A redrawn zone must not be told as hitters losing patience, or the reverse."""

from __future__ import annotations

import duckdb
import numpy as np
import pandas as pd
import pytest

from padres_analytics.export import ExportError
from padres_analytics.export.zone_shift import build_zone_shift


def _league(*, drop: float, looser: float, hitters: int = 40) -> duckdb.DuckDBPyConnection:
    """Hitters see fresh pitches each year; the top falls ``drop`` feet."""
    rng = np.random.default_rng(3)
    frames = []
    for batter in range(1, hitters + 11):
        for season in (2025, 2026) if batter <= hitters else (2026,):
            n = 2400
            x, z = rng.uniform(-1.6, 1.6, n), rng.uniform(0.9, 4.3, n)
            far = np.maximum(np.abs(x) - 0.83, np.maximum(z - 3.58, 1.48 - z))
            p = np.where(far > 0, np.clip(0.5 - 0.5 * far, 0, 1), 0.65)
            swung = rng.random(n) < p + looser * ((season == 2026) & (far > 0))
            frames.append(
                pd.DataFrame(
                    {
                        "batter_id": batter, "season": season, "game_date": f"{season}-05-01",
                        "game_type": "R", "description": np.where(swung, "foul", "ball"),
                        "plate_x": x, "plate_z": z, "sz_top": 3.46 - drop * (season == 2026),
                        "sz_bot": 1.6 + 0.01 * (season == 2026),
                    }
                )
            )  # fmt: skip
    pitches = pd.concat(frames)  # noqa: F841 - read by DuckDB
    conn = duckdb.connect()
    conn.execute("CREATE TABLE statcast_batter_pitches AS SELECT * FROM pitches")
    return conn


def test_a_moved_line_is_credited_to_the_zone_in_both_orders() -> None:
    d = build_zone_shift(_league(drop=0.25, looser=0.0), 2026)
    assert d.top_drop_inches == 3.0 and d.change.lo > 0
    for split in (d.redraw_prior, d.redraw_season):
        assert split.zone.lo > 0
        assert split.left_over.lo <= 0 <= split.left_over.hi
    assert d.top_strip.pitches <= d.all_to_balls.pitches
    assert d.hitters == 40 and d.peers.others_n == 10


def test_real_chasing_is_left_over_and_not_credited_to_the_zone() -> None:
    d = build_zone_shift(_league(drop=0.02, looser=0.05), 2026)
    for split in (d.redraw_prior, d.redraw_season):
        assert split.left_over.points > 4 and abs(split.zone.points) < 0.6


def test_too_few_hitters_is_refused() -> None:
    with pytest.raises(ExportError, match="hitters have both seasons"):
        build_zone_shift(_league(drop=0.25, looser=0.0, hitters=8), 2026)
