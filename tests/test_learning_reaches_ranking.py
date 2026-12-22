"""Frozen call, due date, grade, learning, next ranking: does being wrong change anything?"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING

from padres_analytics import predict
from padres_analytics.detect import angles
from padres_analytics.detect.angles import Stat, StoryAngle
from padres_analytics.learn.apply import latest_reliability
from padres_analytics.learn.priors import detector_reliability
from padres_analytics.learn.run import learn

if TYPE_CHECKING:
    import duckdb

_CALL = date(2026, 6, 1)
_DUE = _CALL + timedelta(days=30)
_ARMS = range(1, 9)


def _angle(key: str, pid: int, interest: float) -> StoryAngle:
    return StoryAngle(
        key=key, subject=f"Arm {pid}", title="T", headline=f"{key} {pid}", thesis="t",
        direction="down", effect=2.5, reliability=0.4, interest=interest, confidence="low",
        as_of=_CALL, subject_id=pid,
        stats=[Stat("pit_era", 2.0, "count", "ERA", 100), Stat("pit_fip", 4.5, "count", "FIP", 1)],
    )  # fmt: skip


def _fetch(conn: duckdb.DuckDBPyConnection, day: date, era: str) -> None:
    conn.execute(
        "CREATE OR REPLACE TABLE player_season_pitching "
        "(player_id INT, season INT, era VARCHAR, team_id INT, ingested_at TIMESTAMP)"
    )
    for pid in _ARMS:
        conn.execute(
            "INSERT INTO player_season_pitching VALUES (?, 2026, ?, 135, ?)",
            [pid, era, datetime.combine(day, datetime.min.time())],
        )


def _order(conn: duckdb.DuckDBPyConnection) -> list[str]:
    ctx = SimpleNamespace(season=2026, as_of=_DUE)
    pair = [_angle("pitcher_luck", 1, 0.52), _angle("change", 2, 0.50)]
    return [a.key for a in angles._rerank(conn, pair, ctx)]  # type: ignore[arg-type]


def _graded(conn: duckdb.DuckDBPyConnection, monkeypatch, era: str) -> dict[str, int]:
    """Eight calls that ERA will rise from 2.00, graded a month later at ``era``."""
    monkeypatch.setattr(predict, "_today", lambda: _CALL)
    _fetch(conn, _CALL, "2.00")
    calls = [_angle("pitcher_luck", pid, 1.0) for pid in _ARMS]
    assert predict.log_predictions(conn, calls, 2026, as_of=_CALL) == len(_ARMS)
    monkeypatch.setattr(predict, "_today", lambda: _DUE)
    _fetch(conn, _DUE, era)
    return predict.grade_predictions(conn, as_of=_DUE)


def test_wrong_calls_lower_the_next_story_of_that_kind(padres_db, monkeypatch) -> None:
    learn(padres_db)
    assert _order(padres_db) == ["pitcher_luck", "change"]
    assert _graded(padres_db, monkeypatch, "1.20")["incorrect"] == len(_ARMS)
    learn(padres_db)
    assert latest_reliability(padres_db)["pitcher_luck"] < 0.95
    assert _order(padres_db) == ["change", "pitcher_luck"]
    assert sum(predict.grade_predictions(padres_db, as_of=_DUE).values()) == 0
    learn(padres_db)
    assert _order(padres_db) == ["change", "pitcher_luck"]


def test_right_calls_keep_it_first(padres_db, monkeypatch) -> None:
    assert _graded(padres_db, monkeypatch, "3.80")["correct"] == len(_ARMS)
    learn(padres_db)
    assert _order(padres_db) == ["pitcher_luck", "change"]


def test_one_more_grade_never_reverses_a_five_percent_lead() -> None:
    """A minimum number of grades would: it switches on a whole short record at once."""
    for n in range(60):
        for right in range(n + 1):
            now = detector_reliability({"x": (right, n)})["x"]
            for after in (right, right + 1):
                then = detector_reliability({"x": (after, n + 1)})["x"]
                assert max(now / then, then / now) < 1.05


def test_the_record_reorders_and_neither_adds_nor_drops(padres_db, monkeypatch) -> None:
    ctx = SimpleNamespace(season=2026, as_of=_DUE)
    pair = [_angle("pitcher_luck", 1, 0.52), _angle("change", 2, 0.50)]
    before = angles._rerank(padres_db, pair, ctx)  # type: ignore[arg-type]
    _graded(padres_db, monkeypatch, "1.20")
    learn(padres_db)
    after = angles._rerank(padres_db, pair, ctx)  # type: ignore[arg-type]
    assert [a.key for a in after] == [a.key for a in reversed(before)]
    plain = {a.key: replace(a, interest=0.0, rank_note="") for a in before}
    assert {a.key: replace(a, interest=0.0, rank_note="") for a in after} == plain
