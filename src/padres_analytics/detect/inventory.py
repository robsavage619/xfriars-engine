"""The one list of detectors, and the one way a standing run executes them.

The CLI and the Studio each kept a module list, so the Studio ran 21 of the 36
detectors the CLI knew about. ``scan`` and ``hypothesis`` have their own steps
(a top-k cut and a proposal queue), so a standing run leaves them out however
they came to be registered.
"""

from __future__ import annotations

import importlib
import logging
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING

import duckdb

from padres_analytics.detect import base

if TYPE_CHECKING:
    from padres_analytics.detect.candidates import StatCandidate

logger = logging.getLogger(__name__)

DETECTOR_MODULES = (
    "batting_order",
    "crossjoin",
    "drought",
    "first_since",
    "gems",
    "ghosts",
    "historical",
    "leaderboards",
    "left_field",
    "milestones",
    "offseason",
    "percentile_gap",
    "pitching_change",
    "prospects",
    "rotation_starts",
    "standings",
    "statcast",
    "struggles",
    "trades",
    "weak_contact",
    "scanner",
    "hypothesis.detector",
)
OWN_STEP = frozenset({"scan", "hypothesis"})


@dataclass(frozen=True)
class Outcome:
    """What one detector did: claims found, rows written, or why it failed."""

    name: str
    found: int = 0
    new: int = 0
    error: str | None = None
    status: str = "ok"  # ok, zero, stale, unsupported, unmeasured or failed
    reason: str = ""

    @property
    def blind(self) -> bool:
        """It could not look, so its zero says nothing about baseball."""
        return self.status in ("stale", "unsupported", "unmeasured")


class _Warnings(logging.Handler):
    """Keeps the warnings a detector logged, so a swallowed error cannot pass for a zero."""

    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.said: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.said.append(record.getMessage())


def observe(
    name: str, conn: duckdb.DuckDBPyConnection, as_of: date
) -> tuple[list[StatCandidate], str, str]:
    """Run one detector: its claims, its status and why it found nothing."""
    warnings, log = _Warnings(), logging.getLogger("padres_analytics.detect")
    token = base.explanations.set([])
    log.addHandler(warnings)
    try:
        found = base.get_detector(name).run(conn, as_of)
        said = base.explanations.get() or []
    finally:
        log.removeHandler(warnings)
        base.explanations.reset(token)
    if found:
        return found, "ok", "; ".join(warnings.said)
    blind = [s for s in said if s[0] != "zero"]
    if blind:
        return found, blind[0][0], "; ".join(r for _, r in blind)
    if warnings.said:
        return found, "unmeasured", "; ".join(warnings.said)
    return found, "zero", "; ".join(r for _, r in said) or "looked, nothing cleared the bar"


def load() -> None:
    """Import every detector module so it registers itself."""
    for module in DETECTOR_MODULES:
        importlib.import_module(f"padres_analytics.detect.{module}")


def standing() -> list[str]:
    """Names of the detectors a standing run executes, sorted."""
    load()
    return [name for name in base.all_detectors() if name not in OWN_STEP]


def replay_note(conn: duckdb.DuckDBPyConnection, as_of: date) -> str:
    """Warn when a past date would be read off season totals fetched after it.

    Season tables hold one row per player and no date, so an August replay on December's
    database reports December's totals as August's.
    """
    from padres_analytics.storage.coverage import STALE_AFTER

    try:
        row = conn.execute(
            "SELECT max(ingested_at)::DATE FROM player_season_batting WHERE season = ?",
            [as_of.year],
        ).fetchone()
    except duckdb.Error:
        return ""
    if not row or row[0] is None or row[0] - STALE_AFTER <= as_of:
        return ""
    return f"retrospective: season totals were fetched {row[0]}, after {as_of}"


def run_standing(
    conn: duckdb.DuckDBPyConnection, as_of: date, names: list[str] | None = None
) -> list[Outcome]:
    """Run and emit each detector. One failure is recorded and the rest still run."""
    outcomes = []
    late = replay_note(conn, as_of)
    for name in names if names is not None else standing():
        try:
            found, status, reason = observe(name, conn, as_of)
            reason = "; ".join(r for r in (late, reason) if r)
            new = base.emit(
                conn, found, detector=name, outcome={"status": status, "reason": reason}
            )
        except Exception as exc:
            logger.warning("detector %s failed", name, exc_info=True)
            outcomes.append(Outcome(name, error=str(exc), status="failed", reason=str(exc)))
        else:
            outcomes.append(Outcome(name, len(found), new, None, status, reason))
    return outcomes
