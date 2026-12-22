"""Tests for the self-grading predictions (receipts) layer."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any

import pytest

from padres_analytics import predict
from padres_analytics.detect.angles import Stat, StoryAngle
from padres_analytics.predict import scorecard

if TYPE_CHECKING:
    import duckdb

_AS_OF = date(2026, 6, 19)
_MATURED = date(2026, 8, 1)  # past the 30-day resolves_by


_now = _AS_OF


@pytest.fixture(autouse=True)
def _clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(predict, "_today", lambda: _now)


def log_predictions(
    conn: duckdb.DuckDBPyConnection, angles: list[StoryAngle], season: int, *, as_of: date
) -> int:
    """Log on the day itself."""
    global _now
    _now = as_of
    return predict.log_predictions(conn, angles, season, as_of=as_of)


def grade_predictions(conn: duckdb.DuckDBPyConnection, *, as_of: date) -> dict[str, Any]:
    """Grade on the day itself."""
    global _now
    _now = as_of
    return predict.grade_predictions(conn, as_of=as_of)


def _pitcher_angle(era: float, fip: float, pid: int = 10) -> StoryAngle:
    return StoryAngle(
        key="pitcher_luck",
        subject="Wandy Peralta",
        title="OUTRUNNING THE ARM",
        headline=f"Peralta's {era:.2f} ERA outruns a {fip:.2f} FIP.",
        thesis="t",
        direction="down",
        effect=abs(era - fip),
        reliability=0.4,
        interest=1.0,
        confidence="low",
        as_of=_AS_OF,
        subject_id=pid,
        stats=[
            Stat("pit_era", era, "count", "ERA", 100),
            Stat("pit_fip", fip, "count", "FIP", 100),
        ],
    )


def _non_gradable_angle() -> StoryAngle:
    return StoryAngle(
        key="change",
        subject="Gavin Sheets",
        title="HIT A WALL",
        headline="Sheets cooled 176 points.",
        thesis="t",
        direction="down",
        effect=176,
        reliability=0.96,
        interest=1.0,
        confidence="high",
        as_of=_AS_OF,
        subject_id=11,
        stats=[Stat("chg_delta", 176, "pts", "pts", 120)],
    )


def _season_pitching(conn: duckdb.DuckDBPyConnection, pid: int, era: str) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS player_season_pitching (player_id INTEGER, season INTEGER, "
        "era VARCHAR, team_id INTEGER DEFAULT 135, ingested_at TIMESTAMP DEFAULT '2026-08-01')"
    )
    conn.execute(
        "INSERT INTO player_season_pitching (player_id, season, era) VALUES (?, 2026, ?)",
        [pid, era],
    )


def test_log_only_falsifiable_angles_and_is_idempotent(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """Luck calls are logged with a baseline/target/direction; non-luck is skipped."""
    angles = [_pitcher_angle(1.96, 4.49), _non_gradable_angle()]
    assert log_predictions(padres_db, angles, 2026, as_of=_AS_OF) == 1  # only the luck call
    row = padres_db.execute(
        "SELECT detector, subject_id, metric, baseline, target, expected_dir, outcome "
        "FROM predictions"
    ).fetchone()
    assert row == ("pitcher_luck", 10, "ERA", 1.96, 4.49, "up", "open")
    # re-running the same board logs nothing new (one open call per subject)
    assert log_predictions(padres_db, angles, 2026, as_of=_AS_OF) == 0


def test_grade_scores_movement_toward_the_target(padres_db: duckdb.DuckDBPyConnection) -> None:
    """ERA rising toward FIP = correct; falling away = incorrect; flat = push."""
    log_predictions(padres_db, [_pitcher_angle(1.96, 4.49, pid=10)], 2026, as_of=_AS_OF)
    _season_pitching(padres_db, 10, "3.80")  # rose toward the 4.49 FIP
    tally = grade_predictions(padres_db, as_of=_MATURED)
    assert tally["correct"] == 1
    sc = scorecard(padres_db)
    assert sc["correct"] == 1 and sc["graded"] == 1 and sc["accuracy"] == 1.0


def test_grade_marks_a_miss_and_a_push(padres_db: duckdb.DuckDBPyConnection) -> None:
    """A metric that moved away is a miss; one that barely moved is a push."""
    log_predictions(padres_db, [_pitcher_angle(1.96, 4.49, pid=20)], 2026, as_of=_AS_OF)
    _season_pitching(padres_db, 20, "1.40")  # fell further from FIP — wrong
    assert grade_predictions(padres_db, as_of=_MATURED)["incorrect"] == 1

    log_predictions(padres_db, [_pitcher_angle(1.96, 4.49, pid=21)], 2026, as_of=_AS_OF)
    _season_pitching(padres_db, 21, "1.98")  # within epsilon — push
    assert grade_predictions(padres_db, as_of=_MATURED)["push"] == 1


def test_grade_leaves_immature_predictions_open(padres_db: duckdb.DuckDBPyConnection) -> None:
    """A prediction that hasn't come due is untouched by grading."""
    log_predictions(padres_db, [_pitcher_angle(1.96, 4.49, pid=30)], 2026, as_of=_AS_OF)
    _season_pitching(padres_db, 30, "4.00")
    tally = grade_predictions(padres_db, as_of=_AS_OF)  # same day — nothing due
    assert tally == {"correct": 0, "incorrect": 0, "push": 0, "ungradeable": 0}
    assert scorecard(padres_db)["open"] == 1


# ── stated probability and calibration ───────────────────────────────────────


def test_confidence_rises_with_the_gap_and_stays_inside_its_bounds() -> None:
    """A gap at the push threshold is a coin flip; a wide one saturates, never to 1.0."""
    from padres_analytics.predict import confidence_for

    assert confidence_for(1.96, 2.06, 0.10) == 0.50  # exactly one epsilon
    narrow = confidence_for(1.96, 2.40, 0.10)
    wide = confidence_for(1.96, 4.49, 0.10)
    assert 0.50 < narrow < wide <= 0.95


def test_a_wrong_direction_gap_is_still_scored_on_its_width() -> None:
    """Confidence is about how far the peripherals sit, not which way they point."""
    from padres_analytics.predict import confidence_for

    assert confidence_for(4.49, 1.96, 0.10) == confidence_for(1.96, 4.49, 0.10)


def test_degenerate_epsilon_falls_back_to_even_money() -> None:
    from padres_analytics.predict import confidence_for

    assert confidence_for(1.96, 4.49, 0.0) == 0.50


def test_logged_prediction_carries_its_probability(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """The whole point: a direction without a number is not a scoreable forecast."""
    log_predictions(padres_db, [_pitcher_angle(1.96, 4.49, pid=40)], 2026, as_of=_AS_OF)
    row = padres_db.execute("SELECT confidence FROM predictions").fetchone()
    assert row is not None and row[0] is not None
    assert 0.50 <= float(row[0]) <= 0.95


def test_scorecard_reports_brier_and_skill_over_naive(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """Accuracy alone cannot say whether the engine knows what it knows."""
    for pid, era in ((50, "3.80"), (51, "3.90"), (52, "1.40")):
        log_predictions(padres_db, [_pitcher_angle(1.96, 4.49, pid=pid)], 2026, as_of=_AS_OF)
        _season_pitching(padres_db, pid, era)
    grade_predictions(padres_db, as_of=_MATURED)

    sc = scorecard(padres_db)
    assert isinstance(sc["brier"], float)
    assert isinstance(sc["brier_naive"], float)
    assert isinstance(sc["skill"], float)
    assert sc["graded"] == 3


def test_calibration_table_buckets_by_stated_probability(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    log_predictions(padres_db, [_pitcher_angle(1.96, 4.49, pid=60)], 2026, as_of=_AS_OF)
    _season_pitching(padres_db, 60, "3.80")
    grade_predictions(padres_db, as_of=_MATURED)

    calibration = scorecard(padres_db)["calibration"]
    assert isinstance(calibration, list) and len(calibration) == 1
    assert calibration[0]["n"] == 1
    assert calibration[0]["actual"] == 1.0


def test_ungraded_scorecard_leaves_the_probabilistic_keys_empty(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """Nothing resolved yet means no Brier — not a Brier of zero."""
    log_predictions(padres_db, [_pitcher_angle(1.96, 4.49, pid=70)], 2026, as_of=_AS_OF)
    sc = scorecard(padres_db)
    assert sc["brier"] is None and sc["skill"] is None and sc["calibration"] == []


def test_predictions_logged_before_confidences_do_not_break_the_scorecard(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """Rows from the directional era have nothing to score and must not crash it."""
    log_predictions(padres_db, [_pitcher_angle(1.96, 4.49, pid=80)], 2026, as_of=_AS_OF)
    _season_pitching(padres_db, 80, "3.80")
    grade_predictions(padres_db, as_of=_MATURED)
    padres_db.execute("UPDATE predictions SET confidence = NULL")

    sc = scorecard(padres_db)
    assert sc["graded"] == 1
    assert sc["accuracy"] == 1.0
    assert sc["brier"] is None
