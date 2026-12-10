from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from padres_analytics.export import ExportError
from padres_analytics.export.seasons import export_seasons


def _row(
    conn: duckdb.DuckDBPyConnection, year: int, ba: float | None, est_ba: float = 0.25
) -> None:
    conn.execute(
        "INSERT INTO statcast_batting_expected (player_id, player_name, year, pa, ba, est_ba,"
        " woba, est_woba) VALUES (7, 'Bat, Al', ?, 500, ?, ?, 0.3, 0.31)",
        [year, ba, est_ba],
    )


def test_seasons_kept_as_stored_and_pre_statcast_dropped(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    padres_db.execute(
        "CREATE TABLE IF NOT EXISTS mlb_transactions (transaction_id INT, team_id INT,"
        " transaction_date DATE, type_code VARCHAR, type_desc VARCHAR, description VARCHAR,"
        " player_ids INT[], player_names VARCHAR[], ingested_at TIMESTAMP)"
    )
    padres_db.execute(
        "INSERT INTO mlb_transactions VALUES (1, 135, DATE '2026-12-01', 'TR', 'Trade',"
        " 'A traded Al Bat to B.', [7], ['Al Bat'], NULL)"
    )
    _row(padres_db, 2014, 0.3)
    _row(padres_db, 2025, 0.207)
    _row(padres_db, 2026, 0.22)
    rec = export_seasons(padres_db, 7, tmp_path)
    assert [s.year for s in rec.seasons] == [2025, 2026]
    assert rec.seasons[0].ba == 0.207 and rec.seasons[0].whiff_percentile is None
    assert rec.name == "Al Bat"
    assert rec.latest_move is not None and rec.latest_move.text.startswith("A traded")


def test_missing_figure_is_refused(padres_db: duckdb.DuckDBPyConnection, tmp_path: Path) -> None:
    _row(padres_db, 2025, None)
    with pytest.raises(ExportError):
        export_seasons(padres_db, 7, tmp_path)


_TX = (
    "CREATE TABLE IF NOT EXISTS mlb_transactions (transaction_id INT, team_id INT,"
    " transaction_date DATE, type_code VARCHAR, type_desc VARCHAR, description VARCHAR,"
    " player_ids INT[], player_names VARCHAR[], ingested_at TIMESTAMP)"
)


def test_expected_average_down_each_year_needs_three_straight_falling_seasons(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    padres_db.execute(_TX)
    for year, xba in [(2024, 0.267), (2025, 0.248), (2026, 0.237)]:
        _row(padres_db, year, 0.2, xba)
    rec = export_seasons(padres_db, 7, tmp_path)
    assert rec.est_ba_fell_last_three and rec.no_whiff_years == [2024, 2025, 2026]


def test_a_flat_year_or_a_gap_year_is_not_down_each_year(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    padres_db.execute(_TX)
    for year, xba in [(2024, 0.267), (2025, 0.267), (2026, 0.237)]:
        _row(padres_db, year, 0.2, xba)
    assert not export_seasons(padres_db, 7, tmp_path).est_ba_fell_last_three
