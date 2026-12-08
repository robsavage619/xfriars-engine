"""Season numbers must not include spring training or playoff games."""

from __future__ import annotations

from types import SimpleNamespace

import duckdb

from padres_analytics.detect.aggregates import fetch_agg_rows


def test_event_rates_count_regular_season_only() -> None:
    conn = duckdb.connect()
    conn.execute(
        "CREATE TABLE statcast_batter_pitches "
        "(batter_id INT, batter_name VARCHAR, season INT, game_type VARCHAR, hit INT)"
    )
    for game_type, hit in (("R", 0), ("S", 1), ("W", 1)):
        conn.executemany(
            "INSERT INTO statcast_batter_pitches VALUES (1, 'A', 2026, ?, ?)",
            [[game_type, hit]] * 20,
        )
    metric = SimpleNamespace(
        id="m",
        table="statcast_batter_pitches",
        subject="batter",
        numerator="hit = 1",
        denominator="TRUE",
        scale=1.0,
        direction="higher",
        stabilization_n=50,
    )

    rows, sizes, _ = fetch_agg_rows(conn, metric, 2026)  # type: ignore[arg-type]

    assert rows == [(1, "A", 0.0)]
    assert sizes == {1: 20}
