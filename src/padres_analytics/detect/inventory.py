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

import duckdb

from padres_analytics.detect import base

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


def load() -> None:
    """Import every detector module so it registers itself."""
    for module in DETECTOR_MODULES:
        importlib.import_module(f"padres_analytics.detect.{module}")


def standing() -> list[str]:
    """Names of the detectors a standing run executes, sorted."""
    load()
    return [name for name in base.all_detectors() if name not in OWN_STEP]


def run_standing(
    conn: duckdb.DuckDBPyConnection, as_of: date, names: list[str] | None = None
) -> list[Outcome]:
    """Run and emit each detector. One failure is recorded and the rest still run."""
    outcomes = []
    for name in names if names is not None else standing():
        try:
            found = base.get_detector(name).run(conn, as_of)
            new = base.emit(conn, found, detector=name)
        except Exception as exc:
            logger.warning("detector %s failed", name, exc_info=True)
            outcomes.append(Outcome(name, error=str(exc)))
        else:
            outcomes.append(Outcome(name, len(found), new))
    return outcomes
