"""Self-grading predictions — the receipts layer.

Most analytics accounts post retrospective facts; none keep a public scorecard on
their own calls. This module turns the engine's *falsifiable* angles (the luck
detectors, which predict regression toward a baseline) into dated predictions and
grades them once they mature, so the account can show a batting average on itself.

A prediction is forward and gradeable only when the angle carries:

* a ``subject_id`` (so the metric can be re-measured for exactly that player), and
* a baseline (the current value) and a target (where the peripherals say it's
  heading) — the direction we are predicting the metric will move.

Grading re-measures the season metric at maturity and asks whether it moved toward
the target. This is directional on a cumulative season stat, so movement is diluted
(a 30-day window is a slice of the season) — surfaced honestly, never as precision
it doesn't have.

**Every prediction carries a stated probability.** A bare direction is not a
scoreable forecast: a call the engine half-believes and a call it is nearly sure
of both resolve to one hit or one miss, so a hit rate over them measures nothing
in particular and cannot improve. Storing the confidence is what turns the
scorecard from a batting average into a calibration curve — the difference
between "we go 6-for-10" and "when we say 70%, it happens 68% of the time."

The confidence map itself is an estimate, and deliberately a crude one. It is
not tuned, because the honest way to fix it is the calibration table in
:func:`scorecard`, not a better guess up front.
"""

from __future__ import annotations

import logging
import math
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING

import duckdb

from padres_analytics.config import PADRES_TEAM_ID
from padres_analytics.storage.coverage import expected_through

if TYPE_CHECKING:
    from padres_analytics.detect.angles import StoryAngle

logger = logging.getLogger(__name__)

DEFAULT_HORIZON_DAYS = 30
LATE_AFTER = timedelta(days=7)  # graded later than this, a call was scored on a longer window

# How fast confidence rises with the gap, measured in push-thresholds. A gap of
# exactly one epsilon is a coin flip on direction (it sits on the push band), and
# the curve saturates from there: 2x -> 0.61, 5x -> 0.80, 10x -> 0.91.
#
# This constant is NOT measured. It is a starting shape chosen so the numbers are
# legible, and it is wrong in some unknown direction — which is precisely what the
# calibration table exists to reveal. Adjust it from the reliability column of
# `pad predictions scorecard`, never from intuition.
_CONFIDENCE_SLOPE = 3.6

# Floor: a prediction we chose the direction of is never below even money.
# Ceiling: a 30-day read on a cumulative season stat does not support 99%, and
# `probabilistic-forecasting-granularity` is explicit that granularity has to be
# earned rather than asserted.
_CONFIDENCE_FLOOR = 0.50
_CONFIDENCE_CEILING = 0.95

# Stated-probability buckets for the calibration table.
_CALIBRATION_BUCKETS = ((0.5, 0.6), (0.6, 0.7), (0.7, 0.8), (0.8, 0.9), (0.9, 1.01))

# New structured columns layered onto the shipped (bare) predictions table.
_COLUMNS = (
    "detector VARCHAR",
    "subject_id INTEGER",
    "subject VARCHAR",
    "season INTEGER",
    "metric VARCHAR",
    "baseline DOUBLE",
    "target DOUBLE",
    "expected_dir VARCHAR",
    "confidence DOUBLE",
    "resolved_value DOUBLE",
    "resolved_at TIMESTAMP",
)


@dataclass(frozen=True)
class GradableSpec:
    """How to grade one forward claim: what anchors it, and how to re-measure.

    A prediction is only worth logging if the same number can be looked up again
    later without judgment. That means naming the table, column and keys up
    front — a claim whose resolution depends on interpretation is a take, not a
    prediction. The table must carry ``ingested_at``: a call is only graded on
    numbers fetched once it was due.
    """

    baseline_key: str  # angle.stats key holding the value at prediction time
    target_key: str  # angle.stats key holding where the peripherals point
    metric: str  # display label (ERA, wOBA)
    epsilon: float  # movement smaller than this counts as a push, not a hit/miss
    table: str
    column: str
    id_col: str
    season_col: str
    team_col: str | None = None  # set when a player can have a row per club


# Backwards-compatible alias for the previous private name.
_Grade = GradableSpec


# Only forward, falsifiable claims belong here: results regressing toward a
# peripheral baseline. Change and league-control describe what *happened*; the
# approach and power outliers are skill reads. Neither is a prediction.
#
# Registered rather than hardcoded so a new source of falsifiable claims — a
# study, a future detector — can add one without editing the grading logic. The
# grader itself stays closed.
_GRADABLE: dict[str, GradableSpec] = {
    "pitcher_luck": _Grade(
        baseline_key="pit_era",
        target_key="pit_fip",
        metric="ERA",
        epsilon=0.10,
        table="player_season_pitching",
        column="era",
        id_col="player_id",
        season_col="season",
        team_col="team_id",
    ),
    "player_luck": _Grade(
        baseline_key="p_woba",
        target_key="p_true",
        metric="wOBA",
        epsilon=0.005,
        table="statcast_batting_expected",
        column="woba",
        id_col="player_id",
        season_col="year",
    ),
}


def _today() -> date:
    """The real date (UTC). A caller's date is checked against it, never trusted."""
    return datetime.now(UTC).date()


def _ensure_columns(conn: duckdb.DuckDBPyConnection) -> None:
    """Create the predictions table (if absent) and add the structured columns."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS predictions (
            prediction_id VARCHAR PRIMARY KEY, draft_id VARCHAR, claim VARCHAR NOT NULL,
            posted_at TIMESTAMP, resolves_by DATE, outcome VARCHAR DEFAULT 'open'
        )
        """
    )
    for col in _COLUMNS:
        conn.execute(f"ALTER TABLE predictions ADD COLUMN IF NOT EXISTS {col}")


def gradable_spec(key: str) -> GradableSpec | None:
    """The grading spec for a claim key, or None when the claim isn't falsifiable."""
    return _GRADABLE.get(key)


def register_gradable(key: str, spec: GradableSpec) -> None:
    """Register a new falsifiable claim shape.

    Args:
        key: The claim key predictions will be logged under.
        spec: How to re-measure it at maturity.

    Raises:
        ValueError: If the key is already registered with a different spec —
            silently rebinding how a claim is graded would rewrite the meaning
            of predictions already logged against it.
    """
    existing = _GRADABLE.get(key)
    if existing is not None and existing != spec:
        raise ValueError(
            f"{key!r} is already registered with a different grading spec. "
            f"Re-binding it would change how already-logged predictions resolve."
        )
    _GRADABLE[key] = spec


def gradable_keys() -> tuple[str, ...]:
    """Every claim shape the engine can currently grade."""
    return tuple(sorted(_GRADABLE))


def confidence_for(baseline: float, target: float, epsilon: float) -> float:
    """Stated probability that the metric moves toward target, from the gap size.

    The only input the engine actually has at prediction time is how far the
    peripherals sit from the result, measured against the movement it treats as
    noise. A gap of one epsilon is indistinguishable from a push, so it earns
    even money; wider gaps saturate toward the ceiling.

    Args:
        baseline: The value now.
        target: Where the peripherals point.
        epsilon: Movement below which the call grades as a push.

    Returns:
        A probability in ``[0.50, 0.95]``.
    """
    if epsilon <= 0:
        return _CONFIDENCE_FLOOR
    ratio = abs(target - baseline) / epsilon
    if ratio <= 1.0:
        return _CONFIDENCE_FLOOR
    reach = 1.0 - math.exp(-(ratio - 1.0) / _CONFIDENCE_SLOPE)
    p = _CONFIDENCE_FLOOR + (_CONFIDENCE_CEILING - _CONFIDENCE_FLOOR) * reach
    return round(min(max(p, _CONFIDENCE_FLOOR), _CONFIDENCE_CEILING), 3)


def _stat_value(angle: StoryAngle, key: str) -> float | None:
    for st in angle.stats:
        if st.key == key:
            return float(st.value)
    return None


def _already_logged(
    conn: duckdb.DuckDBPyConnection,
    detector: str,
    subject_id: int,
    season: int,
    baseline: float,
    target: float,
) -> bool:
    """An open call on this subject, or this exact call already graded."""
    row = conn.execute(
        "SELECT 1 FROM predictions WHERE detector = ? AND subject_id = ? "
        "AND (outcome = 'open' OR (season = ? AND baseline = ? AND target = ?)) LIMIT 1",
        [detector, subject_id, season, baseline, target],
    ).fetchone()
    return row is not None


def log_predictions(
    conn: duckdb.DuckDBPyConnection,
    angles: list[StoryAngle],
    season: int,
    *,
    as_of: date | None = None,
    horizon_days: int = DEFAULT_HORIZON_DAYS,
    skipped: dict[str, int] | None = None,
) -> int:
    """Log the falsifiable angles as open predictions; return how many were written.

    Idempotent per subject: a detector with an already-open prediction for the same
    player is skipped, as is a graded call whose season, baseline and target are
    unchanged, so re-running on the same data doesn't double-log.

    A finished season logs nothing: its numbers cannot move, so a call on them
    could only grade as a push. Neither does a call dated any day but today, or one
    whose stat has already moved since its baseline was read: part of its outcome
    would be known when it was made.

    Args:
        conn: Write connection.
        angles: Candidate angles; only the registered falsifiable ones are considered.
        season: Season the calls are about.
        as_of: Prediction date; defaults to today.
        horizon_days: Days until a call comes due. Must be at least 1.
        skipped: When given, filled with ``reason -> count`` for every gradable
            angle that was not logged (``season_over``, ``not_today``,
            ``missing_subject``, ``missing_stat``, ``already_logged``,
            ``already_moved``).

    Raises:
        ValueError: If ``horizon_days`` leaves the call with no maturity window.
    """
    if horizon_days < 1:
        raise ValueError(f"horizon_days={horizon_days}: a prediction needs a maturity window")
    _ensure_columns(conn)
    today = as_of or date.today()
    resolves_by = today + timedelta(days=horizon_days)
    now = datetime.now()  # local wall-clock is fine for a posting timestamp
    gradable = [a for a in angles if gradable_spec(a.key) is not None]

    def skip(reason: str) -> None:
        if skipped is not None:
            skipped[reason] = skipped.get(reason, 0) + 1

    if gradable and expected_through(conn, season, today) < today:
        for _ in gradable:
            skip("season_over")
        return 0
    # A local date can trail UTC by one day.
    if not _today() - timedelta(days=1) <= today <= _today():
        for _ in gradable:
            skip("not_today")
        return 0
    logged = 0
    for angle in gradable:
        grade = gradable_spec(angle.key)
        if grade is None:
            continue
        if angle.subject_id is None:
            skip("missing_subject")
            continue
        baseline = _stat_value(angle, grade.baseline_key)
        target = _stat_value(angle, grade.target_key)
        if baseline is None or target is None:
            skip("missing_stat")
            continue
        if _already_logged(conn, angle.key, angle.subject_id, season, baseline, target):
            skip("already_logged")
            continue
        now_at = _remeasure(conn, grade, angle.subject_id, season)
        if now_at is not None and abs(now_at[0] - baseline) >= grade.epsilon:
            skip("already_moved")
            continue
        expected_dir = "down" if target < baseline else "up"
        conn.execute(
            """
            INSERT INTO predictions (
                prediction_id, claim, posted_at, resolves_by, outcome,
                detector, subject_id, subject, season, metric, baseline, target,
                expected_dir, confidence
            ) VALUES (?, ?, ?, ?, 'open', ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                uuid.uuid4().hex,
                angle.headline,
                now,
                resolves_by,
                angle.key,
                angle.subject_id,
                angle.subject,
                season,
                grade.metric,
                baseline,
                target,
                expected_dir,
                confidence_for(baseline, target, grade.epsilon),
            ],
        )
        logged += 1
    return logged


def _remeasure(
    conn: duckdb.DuckDBPyConnection, grade: GradableSpec, subject_id: int, season: int
) -> tuple[float, date | None] | None:
    """The metric now and the day it was fetched, or None when it is not on file."""
    team = f" AND {grade.team_col} = {PADRES_TEAM_ID}" if grade.team_col else ""
    try:
        row = conn.execute(
            f"SELECT {grade.column}, ingested_at FROM {grade.table} "
            f"WHERE {grade.id_col} = ? AND {grade.season_col} = ?{team} LIMIT 1",
            [subject_id, season],
        ).fetchone()
    except duckdb.CatalogException:  # the table has never been ingested
        return None
    if row is None or row[0] is None:
        return None
    try:
        return float(row[0]), row[1].date() if row[1] is not None else None
    except (TypeError, ValueError):
        return None


def _verdict(baseline: float, target: float, current: float, epsilon: float) -> str:
    """Correct if the metric moved toward target, incorrect if away, else push."""
    moved = current - baseline
    if abs(moved) < epsilon:
        return "push"
    toward_down = target < baseline and moved < 0
    toward_up = target > baseline and moved > 0
    return "correct" if (toward_down or toward_up) else "incorrect"


def _correct_grades(conn: duckdb.DuckDBPyConnection, today: date) -> tuple[int, int]:
    """Regrade calls whose source changed after they were graded; keep a record of the old grade.

    A season stat also moves because more games are played, so a change counts as a correction
    only once the season was over when the grade was given. Returns ``(corrected, not_checkable)``:
    the second is graded calls whose number has moved while the season went on.
    """
    corrected = unclear = 0
    for pid, detector, subject_id, season, baseline, target, old, outcome, at in conn.execute(
        """
        SELECT prediction_id, detector, subject_id, season, baseline, target, resolved_value,
               outcome, resolved_at::DATE
        FROM predictions
        WHERE outcome IN ('correct', 'incorrect', 'push') AND resolved_value IS NOT NULL
        ORDER BY prediction_id
        """
    ).fetchall():
        grade = _GRADABLE.get(detector)
        measured = _remeasure(conn, grade, int(subject_id), int(season)) if grade else None
        if grade is None or measured is None or measured[0] == old:
            continue
        if expected_through(conn, int(season), today) >= min(today, at):  # still being played
            unclear += 1
            continue
        new = _verdict(float(baseline), float(target), measured[0], grade.epsilon)
        # ponytail: `corrections` names its key for tweets; a forecast's ID goes in the same column.
        conn.execute(
            "INSERT INTO corrections VALUES (?, ?, ?, 'source corrected after grading', ?)",
            [
                uuid.uuid4().hex,
                pid,
                f"{grade.metric} was {old}, now {measured[0]}; grade was {outcome}, now {new}",
                datetime.now(),
            ],
        )
        conn.execute(
            "UPDATE predictions SET outcome = ?, resolved_value = ? WHERE prediction_id = ?",
            [new, measured[0], pid],
        )
        logger.warning("predictions: %s %s regraded %s to %s", detector, subject_id, outcome, new)
        corrected += 1
    return corrected, unclear


def grade_predictions(
    conn: duckdb.DuckDBPyConnection, *, as_of: date | None = None
) -> dict[str, int]:
    """Grade every open, matured prediction by re-measuring its metric.

    A call waits, still open, until its metric has been fetched on or after the day it
    came due: grading older numbers would score the call on data from before its window
    closed. All grades of a run are written together or not at all. Calls graded earlier are
    then checked against the source once more, see :func:`_correct_grades`.

    Returns a tally ``{"correct", "incorrect", "push", "ungradeable"}`` of what
    this pass resolved. ``ungradeable`` calls stay open: the metric is missing, or was
    last fetched too early.

    Raises:
        ValueError: If ``as_of`` is in the future, which would grade calls early.
    """
    _ensure_columns(conn)
    today = as_of or date.today()
    if today > _today():
        raise ValueError(f"cannot grade as of {today}: it is {_today()}")
    tally = {"correct": 0, "incorrect": 0, "push": 0, "ungradeable": 0}
    rows = conn.execute(
        """
        SELECT prediction_id, detector, subject_id, season, baseline, target, resolves_by
        FROM predictions WHERE outcome = 'open' AND resolves_by <= ?
        """,
        [today],
    ).fetchall()
    grades: list[tuple[str, str, float]] = []
    for pid, detector, subject_id, season, baseline, target, due in rows:
        grade = _GRADABLE.get(detector)
        if grade is None or subject_id is None:
            tally["ungradeable"] += 1
            continue
        measured = _remeasure(conn, grade, int(subject_id), int(season))
        if measured is None:
            tally["ungradeable"] += 1
            continue
        current, fetched = measured
        needed = expected_through(conn, int(season), due)
        if fetched is None or fetched < needed:
            logger.warning(
                "predictions: %s %s waits: due %s, %s last fetched %s",
                detector, subject_id, due, grade.table, fetched,
            )  # fmt: skip
            tally["ungradeable"] += 1
            continue
        outcome = _verdict(float(baseline), float(target), current, grade.epsilon)
        grades.append((pid, outcome, current))
        tally[outcome] += 1
    if grades:
        pids, outcomes, values = (list(column) for column in zip(*grades, strict=True))
        conn.execute(
            """
            UPDATE predictions SET outcome = g.outcome, resolved_value = g.value, resolved_at = g.at
            FROM (SELECT unnest(?::VARCHAR[]) AS pid, unnest(?::VARCHAR[]) AS outcome,
                         unnest(?::DOUBLE[]) AS value, ?::TIMESTAMP AS at) g
            WHERE prediction_id = g.pid AND predictions.outcome = 'open'
            """,
            [pids, outcomes, values, datetime.now()],
        )
    corrected, unclear = _correct_grades(conn, today)
    if corrected or unclear:
        logger.warning(
            "predictions: %d grade(s) corrected; %d graded number(s) moved while games go on, "
            "which could be new games or a correction", corrected, unclear,
        )  # fmt: skip
    return tally


def scorecard(conn: duckdb.DuckDBPyConnection) -> dict[str, object]:
    """The public record: hit rate, Brier score, skill over naive, and calibration.

    Accuracy alone cannot say whether the engine *knows what it knows*. A 70%
    hit rate is excellent if every call was stated at 70% and dismal if they were
    all stated at 95%. The Brier score prices that in, and the reliability table
    is where a systematically over- or under-confident map shows itself.

    Skill is reported against the naive forecast that always predicts the
    observed base rate — ``forecast-accuracy-evaluation``'s rule that an error
    number means nothing until it is benchmarked against not trying. A skill
    score at or below zero means the confidences carry no information and the
    account would do no worse quoting one number every time.

    Pushes are excluded from every probabilistic figure: they are unresolved
    outcomes, not half-credit.

    Returns:
        Counts (``overdue`` calls are open and past due, ``late`` ones were graded more than a
        week after that, ``corrected`` ones were regraded on a corrected source), ``accuracy``,
        ``brier``, ``brier_naive``, ``skill``, and a ``calibration`` list of per-bucket
        ``{stated, actual, n}`` rows. The probabilistic keys are None until something
        has actually been graded.
    """
    _ensure_columns(conn)
    counts = {
        outcome: n
        for outcome, n in conn.execute(
            "SELECT outcome, COUNT(*) FROM predictions GROUP BY outcome"
        ).fetchall()
    }
    overdue = conn.execute(
        "SELECT COUNT(*) FROM predictions WHERE outcome = 'open' AND resolves_by < ?", [_today()]
    ).fetchone()
    late = conn.execute(
        "SELECT COUNT(*) FROM predictions WHERE outcome <> 'open' "
        "AND resolved_at::DATE > resolves_by + ?::INT",
        [LATE_AFTER.days],
    ).fetchone()
    corrected = conn.execute(
        "SELECT COUNT(DISTINCT p.prediction_id) FROM predictions p "
        "JOIN corrections c ON c.original_tweet_id = p.prediction_id"
    ).fetchone()
    correct = int(counts.get("correct", 0))
    incorrect = int(counts.get("incorrect", 0))
    graded = correct + incorrect

    card: dict[str, object] = {
        "open": int(counts.get("open", 0)),
        "overdue": overdue[0] if overdue else 0,
        "late": late[0] if late else 0,
        "corrected": corrected[0] if corrected else 0,
        "correct": correct,
        "incorrect": incorrect,
        "push": int(counts.get("push", 0)),
        "graded": graded,
        "accuracy": round(correct / graded, 3) if graded else None,
        "brier": None,
        "brier_naive": None,
        "skill": None,
        "calibration": [],
    }
    if not graded:
        return card

    rows = conn.execute(
        "SELECT confidence, outcome FROM predictions WHERE outcome IN ('correct', 'incorrect')"
    ).fetchall()
    # Predictions logged before confidences were stored have nothing to score.
    scored = [(float(c), 1.0 if o == "correct" else 0.0) for c, o in rows if c is not None]
    if not scored:
        return card

    base_rate = sum(hit for _, hit in scored) / len(scored)
    card["brier"] = round(sum((p - hit) ** 2 for p, hit in scored) / len(scored), 4)
    naive = sum((base_rate - hit) ** 2 for _, hit in scored) / len(scored)
    card["brier_naive"] = round(naive, 4)
    # A perfectly uniform outcome makes the naive forecast unbeatable-by-definition
    # (Brier 0), and dividing by it would report infinite skill for a trivial run.
    if naive > 0:
        card["skill"] = round(1.0 - float(card["brier"]) / naive, 3)

    calibration: list[dict[str, object]] = []
    for lo, hi in _CALIBRATION_BUCKETS:
        bucket = [(p, hit) for p, hit in scored if lo <= p < hi]
        if not bucket:
            continue
        calibration.append(
            {
                "band": f"{lo:.0%}-{min(hi, 1.0):.0%}",
                "stated": round(sum(p for p, _ in bucket) / len(bucket), 3),
                "actual": round(sum(hit for _, hit in bucket) / len(bucket), 3),
                "n": len(bucket),
            }
        )
    card["calibration"] = calibration
    return card
