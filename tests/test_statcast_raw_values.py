"""The real stat shown beside each percentile comes straight from SQL."""

from __future__ import annotations

import duckdb

from padres_analytics.detect.statcast import _raw_values
from padres_analytics.storage.schemas import initialize


def test_raw_values_format_sum_stints_and_skip_missing() -> None:
    conn = duckdb.connect()
    initialize(conn)
    conn.execute(  # created by the MLB ingest, not by initialize()
        "CREATE TABLE player_season_batting (player_id INTEGER, season INTEGER, "
        "team_id INTEGER, pa INTEGER, so INTEGER)"
    )
    conn.execute(
        "INSERT INTO statcast_batting_expected (player_id, player_name, year, est_woba, "
        "ingested_at) VALUES (1, 'A', 2026, 0.351, now())"
    )
    conn.execute(
        "INSERT INTO statcast_batter_exitvelo_barrels (player_id, player_name, year, "
        "avg_hit_speed, ingested_at) VALUES (1, 'A', 2026, 92.44, now())"
    )
    for team, pa, so in ((135, 300, 60), (109, 100, 40)):
        conn.execute(
            "INSERT INTO player_season_batting VALUES (1, 2026, ?, ?, ?)",
            [team, pa, so],
        )

    got = _raw_values(conn, 2026, [1])

    assert got["xwoba"][1] == ".351"
    assert got["exit_velocity"][1] == "92.4 mph"
    assert got["k_percent"][1] == "25.0% strikeouts"
    assert got["hard_hit_percent"] == {}  # never ingested: shown as nothing, not zero
