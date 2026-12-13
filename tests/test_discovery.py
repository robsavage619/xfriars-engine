"""Tests for schema-driven metric discovery."""

from __future__ import annotations

import duckdb

from padres_analytics.detect.discovery import discover_metrics


def _conn() -> duckdb.DuckDBPyConnection:
    conn = duckdb.connect()
    conn.execute("""
        CREATE TABLE statcast_batter_percentile_ranks (
            player_id INTEGER, year INTEGER,
            xwoba DOUBLE, hard_hit_percent DOUBLE, chase_percent DOUBLE, bat_speed DOUBLE,
            swing_length DOUBLE, brl_percent DOUBLE
        )
    """)
    conn.execute(
        "INSERT INTO statcast_batter_percentile_ranks VALUES (1, 2026, 91, 88, 30, 95, 60, 70)"
    )
    conn.execute("""
        CREATE TABLE statcast_batting_expected (
            player_id INTEGER, year INTEGER, pa INTEGER,
            woba DOUBLE, est_woba DOUBLE, ba DOUBLE, est_ba DOUBLE
        )
    """)
    conn.execute(
        "INSERT INTO statcast_batting_expected VALUES (1, 2026, 200, 0.300, 0.360, 0.250, 0.280)"
    )
    return conn


def test_discovers_one_metric_per_percentile_column() -> None:
    specs = discover_metrics(_conn())
    ids = {s.id for s in specs}
    # Every numeric percentile column became a metric (year/player_id excluded)
    assert "pctl_B_xwoba" in ids
    assert "pctl_B_hard_hit_percent" in ids
    assert "pctl_B_chase_percent" in ids
    assert "pctl_B_bat_speed" in ids


def test_percentile_metrics_are_pre_oriented_and_use_percentile_lens() -> None:
    specs = {s.id: s for s in discover_metrics(_conn())}
    m = specs["pctl_B_hard_hit_percent"]
    assert m.direction == "higher"  # pre-oriented, no guessing
    assert "percentile_elite" in m.lenses
    assert m.label == "Hard-Hit %"


def test_expected_gap_metric_auto_paired() -> None:
    specs = {s.id: s for s in discover_metrics(_conn())}
    assert "gap_woba" in specs
    gap = specs["gap_woba"]
    assert gap.derived_expr == "est_woba - woba"
    assert gap.metric_type == "differential"


def test_id_and_meta_columns_never_become_metrics() -> None:
    ids = {s.id for s in discover_metrics(_conn())}
    assert "pctl_B_player_id" not in ids
    assert "pctl_B_year" not in ids


def test_unknown_column_gets_titlecased_label() -> None:
    conn = duckdb.connect()
    conn.execute(
        "CREATE TABLE statcast_batter_percentile_ranks "
        "(player_id INTEGER, year INTEGER, some_new_metric DOUBLE)"
    )
    conn.execute("INSERT INTO statcast_batter_percentile_ranks VALUES (1, 2026, 80)")
    specs = {s.id: s for s in discover_metrics(conn)}
    assert specs["pctl_B_some_new_metric"].label == "Some New Metric"


def test_no_tables_returns_empty() -> None:
    assert discover_metrics(duckdb.connect()) == []


def test_sourced_columns_get_their_own_stabilization_point() -> None:
    """chase_percent used to fall through to the 200 class default like every

    other auto-discovered metric — silently uniform across the whole live scan
    engine, not just one detector. It shares angles.py's _APPROACH_PA_PRIOR
    rather than a separately-guessed number.
    """
    from padres_analytics.detect.angles import _APPROACH_PA_PRIOR

    specs = {s.id: s for s in discover_metrics(_conn())}
    assert specs["pctl_B_chase_percent"].stabilization_n == _APPROACH_PA_PRIOR
    assert specs["pctl_B_chase_percent"].stabilization_n != 200


def test_bat_tracking_and_barrel_columns_get_their_sourced_points() -> None:
    """Rosenblum's RotoGraphs regression-amount study, not the class default.

    bat_speed/swing_length are in swings and brl_percent is in batted-ball
    events — neither is PA, unlike chase/whiff/K%/BB% above. The dict must not
    silently coerce every column onto one unit.
    """
    specs = {s.id: s for s in discover_metrics(_conn())}
    assert specs["pctl_B_bat_speed"].stabilization_n == 3
    assert specs["pctl_B_swing_length"].stabilization_n == 3
    assert specs["pctl_B_brl_percent"].stabilization_n == 60


def test_unsourced_columns_stay_on_the_honest_default() -> None:
    """hard_hit_percent and xwoba have no sourced stabilization point yet —

    200 stays the explicit "unknown" default rather than a guessed number.
    """
    specs = {s.id: s for s in discover_metrics(_conn())}
    assert specs["pctl_B_hard_hit_percent"].stabilization_n == 200
    assert specs["pctl_B_xwoba"].stabilization_n == 200


def test_discovery_only_reads_the_two_fixed_table_groups() -> None:
    """Widening discovery to the whole schema would put history tables in scan range."""
    from padres_analytics.detect.discovery import _EXPECTED_GAPS, _PERCENTILE_TABLES

    allowed = set(_PERCENTILE_TABLES) | {t for t, *_ in _EXPECTED_GAPS}
    assert {m.table for m in discover_metrics(_conn())} <= allowed
    assert not any(t.startswith(("lahman_", "negro_league_", "retrosheet_")) for t in allowed)
