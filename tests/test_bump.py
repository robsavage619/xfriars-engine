"""The NL West history detector ranks every game date and refuses to disagree with the standings."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

from padres_analytics.detect.candidates import ChartDataset
from padres_analytics.detect.standings import NlWestHistoryDetector
from padres_analytics.render.cards import _render_dataset

if TYPE_CHECKING:
    from pathlib import Path

    import duckdb

_IDS = {119: "LAD", 135: "SD", 109: "AZ", 137: "SF", 115: "COL"}
_PK = iter(range(1, 10_000))


def _game(
    conn: duckdb.DuckDBPyConnection, day: str, home: int, away: int, hs: int, as_: int
) -> None:
    conn.execute(
        "INSERT INTO game_schedule (game_pk, season, game_date, game_type, status, home_team_id, "
        "away_team_id, home_team_abbr, away_team_abbr, home_score, away_score) "
        "VALUES (?, 2026, ?, 'R', 'F', ?, ?, ?, ?, ?, ?)",
        [next(_PK), day, home, away, _IDS[home], _IDS[away], hs, as_],
    )


def _standings(conn: duckdb.DuckDBPyConnection, rec: dict[int, tuple[int, int]]) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS standings (team_id INTEGER, team_abbr VARCHAR, "
        "team_name VARCHAR, "
        "division_id INTEGER, season INTEGER, wins INTEGER, losses INTEGER, win_pct DOUBLE, "
        "games_back VARCHAR, source VARCHAR, ingested_at TIMESTAMP)"
    )
    for tid, (w, lo) in rec.items():
        conn.execute(
            "INSERT INTO standings VALUES (?, ?, ?, 203, 2026, ?, ?, ?, '-', 't', now())",
            [tid, _IDS[tid], _IDS[tid], w, lo, w / (w + lo)],
        )


def _season(conn: duckdb.DuckDBPyConnection) -> None:
    # Day 1: SD and LAD both win, so they tie for first. Day 2: LAD wins again, SD loses.
    _game(conn, "2026-04-01", 135, 109, 3, 1)  # SD 1-0, AZ 0-1
    _game(conn, "2026-04-01", 119, 137, 5, 2)  # LAD 1-0, SF 0-1
    _game(conn, "2026-04-02", 119, 135, 4, 0)  # LAD 2-0, SD 1-1
    _game(conn, "2026-04-02", 109, 115, 6, 2)  # AZ 1-1, COL 0-1 (before: 0-0 -> 0-1)


def test_a_tie_shares_a_rank_and_days_are_counted(padres_db: duckdb.DuckDBPyConnection) -> None:
    _season(padres_db)
    _standings(padres_db, {119: (2, 0), 135: (1, 1), 109: (1, 1), 137: (0, 1), 115: (0, 1)})

    (c,) = NlWestHistoryDetector().run(padres_db, date(2026, 12, 9))

    f = c.facts_json["facts"]
    assert (f["days_rank_1"], f["days_rank_2"], f["game_days"]) == (1, 1, 2)
    assert f["padres_final_rank"] == 2 and f["games_back"] == 1.0
    day1 = [r for r in c.facts_json["rows"] if r[0] == "2026-04-01"]
    assert {r[1]: r[2] for r in day1} == {"SD": 1, "LAD": 1, "AZ": 3, "SF": 3}
    assert c.facts_json["as_of"] == "2026-04-02"


def test_records_that_disagree_with_the_standings_emit_nothing(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    _season(padres_db)
    _standings(padres_db, {119: (2, 0), 135: (2, 0), 109: (1, 1), 137: (0, 1), 115: (0, 1)})

    assert NlWestHistoryDetector().run(padres_db, date(2026, 12, 9)) == []


def test_standings_board_renders_from_the_detector_output(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    """Needs Chromium: the layout gate runs in the page and raises on overlapping text."""
    _season(padres_db)
    _standings(padres_db, {119: (2, 0), 135: (1, 1), 109: (1, 1), 137: (0, 1), 115: (0, 1)})
    (c,) = NlWestHistoryDetector().run(padres_db, date(2026, 12, 9))

    out = tmp_path / "board.png"

    assert _render_dataset(ChartDataset.model_validate(c.facts_json), out) == "bump"
    assert out.stat().st_size > 10_000
