from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import duckdb
import pytest

from padres_analytics.export import ExportError
from padres_analytics.export.ledger import export_ledger, peer_weak_hits


def _ball(
    conn: duckdb.DuckDBPyConnection, n: int, d: str, ev: str, xw: float | None, gt: str
) -> None:
    conn.execute(
        "INSERT INTO statcast_batted_balls (player_id, player_name, season, game_type, game_date,"
        " game_pk, at_bat_number, pitch_number, events, estimated_woba)"
        " VALUES (7, 'Bat, Al', 2026, ?, ?, ?, 1, 1, ?, ?)",
        [gt, date.fromisoformat(d), n, ev, xw],
    )


def test_regular_season_only_sorted_months_and_unrated_counted(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    _ball(padres_db, 1, "2026-03-28", "single", 0.9, "R")
    _ball(padres_db, 2, "2026-04-02", "field_out", 0.2, "R")
    _ball(padres_db, 3, "2026-04-03", "double", 0.1, "R")
    _ball(padres_db, 4, "2026-04-04", "field_out", None, "R")
    _ball(padres_db, 5, "2026-05-01", "home_run", 1.5, "R")
    _ball(padres_db, 6, "2026-03-01", "single", 0.5, "S")
    rec = export_ledger(padres_db, 7, 2026, tmp_path)
    assert rec.name == "Al Bat" and rec.unrated == 1
    assert [m.label for m in rec.months] == ["March and April", "May"]
    assert [b.xwoba for b in rec.months[0].balls] == [0.1, 0.2, 0.9]
    assert rec.months[0].hits == 2
    assert json.loads((tmp_path / "ledger-7.json").read_text())["kind"] == "ball_ledger"


def test_no_regular_season_balls_is_refused(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    _ball(padres_db, 1, "2026-03-01", "single", 0.5, "S")
    with pytest.raises(ExportError):
        export_ledger(padres_db, 7, 2026, tmp_path)


def test_peer_weak_hits_counts_peers_in_the_workload_band(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """Peers are within 15 percent of his balls in play; pairs sort by hits, high to low."""
    n = 0
    for pid, balls, weak in [(7, 10, 0), (8, 10, 3), (9, 11, 1), (10, 30, 5)]:
        for i in range(balls):
            n += 1
            padres_db.execute(
                "INSERT INTO statcast_batted_balls (player_id, player_name, season, game_type,"
                " game_date, game_pk, at_bat_number, pitch_number, events, estimated_woba)"
                " VALUES (?, 'X, Y', 2026, 'R', DATE '2026-05-01', ?, 1, 1, ?, ?)",
                [pid, n, "single" if i < weak else "field_out", 0.1 if i < weak else 0.4],
            )
    assert peer_weak_hits(padres_db, 7, 2026) == [(3, 3, "Y X"), (1, 1, "Y X")]


def _peer_field(conn: duckdb.DuckDBPyConnection) -> None:
    """Player 7 and 21 peers with 200 rated balls each; peer k has k weak hits."""
    n = 0
    for pid in range(7, 29):
        k = 0 if pid == 7 else pid - 7
        weak_balls = 40 + (pid % 5)
        for i in range(200):
            n += 1
            weak = i < weak_balls
            hit = weak and i < (3 if pid == 7 else k)
            conn.execute(
                "INSERT INTO statcast_batted_balls (player_id, player_name, season, game_type,"
                " game_date, game_pk, at_bat_number, pitch_number, events, estimated_woba)"
                " VALUES (?, 'Bat, Al', 2026, 'R', DATE '2026-05-01', ?, 1, 1, ?, ?)",
                [pid, n, "single" if hit else "field_out", 0.1 if weak else 0.4],
            )


def test_counts_the_page_would_otherwise_derive_are_exported(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    _peer_field(padres_db)
    rec = export_ledger(padres_db, 7, 2026, tmp_path)
    assert (rec.rated_balls, rec.rated_hits, rec.weak_xwoba) == (200, 3, 0.25)
    assert rec.weak_balls == 42 and rec.peers is not None
    assert rec.peers.peers_with_more_hits == 18
    assert rec.peers.peers_with_more_weak_balls == sum(c > 42 for c in rec.peers.peer_weak_balls)
    assert rec.peers.peer_band_percent == 15


def test_peer_guard_refuses_a_distribution_that_disagrees_with_the_detector(
    padres_db: duckdb.DuckDBPyConnection,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _peer_field(padres_db)
    monkeypatch.setattr(
        "padres_analytics.export.ledger.peer_weak_hits", lambda *a: [(99, 99, "X Y")] * 20
    )
    with pytest.raises(ExportError, match="disagrees"):
        export_ledger(padres_db, 7, 2026, tmp_path)
