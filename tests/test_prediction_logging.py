"""Why the predictions table stayed empty, and the record that now says so.

The luck calls were only ever logged by ``pad daily``, and once the 2026 season
ended the daily gate refused them without leaving any trace in the run record.
``pad predictions log`` had no such gate at all, so it could log calls on a
finished season that no later data could move. Both rules now live in
``log_predictions`` and report what they skipped.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from padres_analytics import daily, predict
from padres_analytics.detect.angles import Stat, StoryAngle
from padres_analytics.predict import log_predictions

if TYPE_CHECKING:
    import duckdb

_IN_SEASON = date(2026, 6, 19)
_OFFSEASON = date(2026, 12, 20)


@pytest.fixture(autouse=True)
def _clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real date is the day these calls are made."""
    monkeypatch.setattr(predict, "_today", lambda: _IN_SEASON)


def _angle(pid: int, *, with_target: bool = True) -> StoryAngle:
    stats = [Stat("pit_era", 1.96, "count", "ERA", 100)]
    if with_target:
        stats.append(Stat("pit_fip", 4.49, "count", "FIP", 100))
    return StoryAngle(
        key="pitcher_luck",
        subject=f"Arm {pid}",
        title="T",
        headline=f"Arm {pid} outruns his FIP.",
        thesis="t",
        direction="down",
        effect=2.5,
        reliability=0.4,
        interest=1.0,
        confidence="low",
        as_of=_IN_SEASON,
        subject_id=pid,
        stats=stats,
    )


def _finish_the_season(conn: duckdb.DuckDBPyConnection) -> None:
    """91-71, every game stored, last one on September 27."""
    last = date(2026, 9, 27)
    conn.execute("CREATE TABLE standings (season INT, team_id INT, wins INT, losses INT)")
    conn.execute("INSERT INTO standings VALUES (2026, 135, 91, 71)")
    for n in range(162):
        conn.execute(
            "INSERT INTO game_box (game_pk, game_date) VALUES (?, ?)",
            [n, last - timedelta(days=n % 160)],
        )


def _open(conn: duckdb.DuckDBPyConnection) -> int:
    row = conn.execute("SELECT COUNT(*) FROM predictions").fetchone()
    return int(row[0]) if row else 0


def test_a_finished_season_logs_nothing_and_says_why(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    _finish_the_season(padres_db)
    skipped: dict[str, int] = {}

    logged = log_predictions(
        padres_db, [_angle(1), _angle(2)], 2026, as_of=_OFFSEASON, skipped=skipped
    )

    assert logged == 0 and _open(padres_db) == 0
    assert skipped == {"season_over": 2}


def test_the_same_call_in_season_is_logged_with_a_window(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    skipped: dict[str, int] = {}

    logged = log_predictions(padres_db, [_angle(1)], 2026, as_of=_IN_SEASON, skipped=skipped)

    assert logged == 1 and skipped == {}
    row = padres_db.execute("SELECT resolves_by, outcome, confidence FROM predictions").fetchone()
    assert row is not None
    assert row[0] == _IN_SEASON + timedelta(days=30)
    assert row[1] == "open" and row[2] is not None


def test_every_skip_is_counted_by_reason(padres_db: duckdb.DuckDBPyConnection) -> None:
    log_predictions(padres_db, [_angle(1)], 2026, as_of=_IN_SEASON)
    skipped: dict[str, int] = {}

    logged = log_predictions(
        padres_db,
        [_angle(1), _angle(3, with_target=False), _angle(4)],
        2026,
        as_of=_IN_SEASON,
        skipped=skipped,
    )

    assert logged == 1
    assert skipped == {"already_logged": 1, "missing_stat": 1}


@pytest.mark.parametrize("horizon", [0, -5])
def test_a_call_without_a_future_window_is_refused(
    padres_db: duckdb.DuckDBPyConnection, horizon: int
) -> None:
    with pytest.raises(ValueError, match="window"):
        log_predictions(padres_db, [_angle(1)], 2026, as_of=_IN_SEASON, horizon_days=horizon)

    assert _open(padres_db) == 0


def test_the_daily_record_carries_the_skip_and_its_reason(
    padres_db: duckdb.DuckDBPyConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    _finish_the_season(padres_db)
    monkeypatch.setattr(predict, "_today", lambda: _OFFSEASON)
    monkeypatch.setattr(daily, "discover", lambda *a, **k: [_angle(1)])
    monkeypatch.setattr(daily, "gate_lenses", lambda c, a, s, t: (a, []))
    monkeypatch.setattr(daily, "verify_angle", lambda *a: None)
    monkeypatch.setattr(daily, "check_coherence", lambda *a: [])
    monkeypatch.setattr(daily, "_run_hypothesis_cycle", lambda *a: [])

    briefing = daily.run_briefing(
        padres_db,
        2026,
        as_of=_OFFSEASON,
        out_dir=Path("x"),
        render_fn=lambda a, d, s: d / s,
    )

    assert briefing.logged == 0
    assert any("season is over" in n for n in briefing.notes)
    row = padres_db.execute(
        "SELECT counts_json FROM ingest_runs WHERE source = 'daily/briefing'"
    ).fetchone()
    assert row is not None
    counts = json.loads(row[0])
    assert counts["predictions_logged"] == 0
    assert counts["predictions_skipped"] == {"season_over": 1}


def test_a_day_with_no_luck_angle_is_recorded_as_such(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    logged, notes, skipped = daily._log_calls(padres_db, [], 2026, _IN_SEASON)

    assert logged == 0 and skipped == {"no_luck_angle": 1}
    assert notes == ["Logged 0 new prediction(s)."]
