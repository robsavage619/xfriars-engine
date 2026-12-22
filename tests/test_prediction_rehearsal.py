"""The whole forecast loop on made-up dates: call, wait, refresh, grade, and every shortcut."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

from padres_analytics import predict
from padres_analytics.detect.angles import Stat, StoryAngle

if TYPE_CHECKING:
    from collections.abc import Callable

    import duckdb

_CALL = date(2027, 6, 1)
_DUE = _CALL + timedelta(days=30)


@pytest.fixture
def on(monkeypatch: pytest.MonkeyPatch) -> Callable[[date], None]:
    return lambda day: monkeypatch.setattr(predict, "_today", lambda: day, raising=False)


def _angle(pid: int = 1, era: float = 2.00) -> StoryAngle:
    return StoryAngle(
        key="pitcher_luck", subject=f"Arm {pid}", title="T", headline=f"Arm {pid}", thesis="t",
        direction="down", effect=2.5, reliability=0.4, interest=1.0, confidence="low",
        as_of=_CALL, subject_id=pid,
        stats=[Stat("pit_era", era, "count", "ERA", 100), Stat("pit_fip", 4.5, "count", "FIP", 1)],
    )  # fmt: skip


def _fetch(conn: duckdb.DuckDBPyConnection, day: date, **eras: str) -> None:
    """Refresh the pitching table: ``p1="3.80"`` is pitcher 1's ERA."""
    conn.execute(
        "CREATE OR REPLACE TABLE player_season_pitching "
        "(player_id INT, season INT, era VARCHAR, team_id INT, ingested_at TIMESTAMP)"
    )
    for pid, era in eras.items():
        conn.execute(
            "INSERT INTO player_season_pitching VALUES (?, 2027, ?, 135, ?)",
            [int(pid[1:]), era, datetime.combine(day, datetime.min.time())],
        )


def _log(conn: duckdb.DuckDBPyConnection, day: date, *angles: StoryAngle) -> tuple[int, dict]:
    skipped: dict[str, int] = {}
    return predict.log_predictions(conn, list(angles), 2027, as_of=day, skipped=skipped), skipped


def _rows(conn: duckdb.DuckDBPyConnection) -> list[tuple]:
    return conn.execute(
        "SELECT subject_id, baseline, target, confidence, resolves_by, outcome, resolved_value "
        "FROM predictions ORDER BY 1"
    ).fetchall()


def test_an_honest_call_is_graded_once_on_numbers_fetched_after_it_came_due(padres_db, on) -> None:
    on(_CALL)
    _fetch(padres_db, _CALL, p1="2.00")
    assert _log(padres_db, _CALL, _angle()) == (1, {})
    assert _log(padres_db, _CALL, _angle()) == (0, {"already_logged": 1})

    on(_DUE - timedelta(days=1))
    _fetch(padres_db, _DUE - timedelta(days=1), p1="3.80")
    assert sum(predict.grade_predictions(padres_db, as_of=_DUE - timedelta(days=1)).values()) == 0
    with pytest.raises(ValueError, match="cannot grade"):
        predict.grade_predictions(padres_db, as_of=_DUE)

    on(_DUE + timedelta(days=1))  # due, but the last fetch was before the window closed
    assert predict.grade_predictions(padres_db, as_of=_DUE)["ungradeable"] == 1
    assert predict.scorecard(padres_db)["overdue"] == 1

    _fetch(padres_db, _DUE, p1="3.80")
    assert predict.grade_predictions(padres_db, as_of=_DUE)["correct"] == 1
    graded = _rows(padres_db)
    assert graded[0][-2:] == ("correct", 3.80)

    _fetch(padres_db, _DUE + timedelta(days=1), p1="1.50")  # a late correction
    assert sum(predict.grade_predictions(padres_db, as_of=_DUE).values()) == 0
    assert _rows(padres_db) == graded


@pytest.mark.parametrize("day", [_CALL - timedelta(days=60), _CALL + timedelta(days=1)])
def test_a_call_cannot_be_dated_to_another_day(padres_db, on, day) -> None:
    on(_CALL)
    assert _log(padres_db, day, _angle()) == (0, {"not_today": 1})
    assert _rows(padres_db) == []


def test_a_call_whose_stat_has_already_moved_is_refused(padres_db, on) -> None:
    on(_CALL)
    _fetch(padres_db, _CALL, p1="3.80", p2="2.00")  # both cards were drawn at 2.00
    assert _log(padres_db, _CALL, _angle(1), _angle(2)) == (1, {"already_moved": 1})
    assert [r[0] for r in _rows(padres_db)] == [2]


def test_a_grading_run_that_fails_writes_nothing_and_can_be_retried(
    padres_db, on, monkeypatch
) -> None:
    on(_CALL)
    _fetch(padres_db, _CALL, p1="2.00", p2="2.00")
    _log(padres_db, _CALL, _angle(1), _angle(2))
    on(_DUE)
    _fetch(padres_db, _DUE, p1="3.80", p2="1.00")
    real, seen = predict._verdict, []

    def fails_second(*args: float) -> str:
        seen.append(args)
        if len(seen) == 2:
            raise RuntimeError("power cut")
        return real(*args)

    monkeypatch.setattr(predict, "_verdict", fails_second)
    with pytest.raises(RuntimeError):
        predict.grade_predictions(padres_db, as_of=_DUE)
    assert [r[-2] for r in _rows(padres_db)] == ["open", "open"]

    monkeypatch.setattr(predict, "_verdict", real)
    tally = predict.grade_predictions(padres_db, as_of=_DUE)
    assert (tally["correct"], tally["incorrect"]) == (1, 1)
