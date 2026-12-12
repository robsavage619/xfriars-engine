"""History-layer views and the join-proof checks (docs/DATA_MODEL.md).

Views are created in dependency order. One whose base tables are missing is
skipped and named, never half-built. Readers on a read-only connection create
them as TEMP views; a writer creates them persistently. Each check is a query
that returns failing rows, so an empty result passes; a check whose inputs are
missing is ``not_run``, which never counts as a pass.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Literal

import duckdb

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class View:
    """A named view and the tables or views it reads."""

    name: str
    needs: tuple[str, ...]
    sql: str


@dataclass(frozen=True)
class Check:
    """A join proof: ``sql`` returns failing rows; empty means pass."""

    name: str
    needs: tuple[str, ...]
    passes: str
    sql: str


@dataclass
class CheckResult:
    """Outcome of one check, with up to ``SAMPLE`` failing rows."""

    name: str
    status: Literal["pass", "fail", "not_run"]
    failing: int = 0
    sample: list[tuple[object, ...]] = field(default_factory=list)
    detail: str = ""


SAMPLE = 20

VIEWS: tuple[View, ...] = (
    View(
        "xw_team_season",
        ("lahman_teams", "team_franchise_seed"),
        """
        SELECT t.yearID AS season, t.franchID AS franch_id, t.teamID AS lahman_team_id,
               t.teamIDretro AS retro_code, t.teamIDBR AS bref_code, t.lgID AS lg_id,
               s.mlb_team_id, s.statcast_abbr
        FROM lahman_teams t
        LEFT JOIN team_franchise_seed s ON s.franch_id = t.franchID
        """,
    ),
)

CHECKS: tuple[Check, ...] = (
    Check(
        "C6",
        ("standings", "lahman_teams", "xw_team_season"),
        "MLB standings 2010-2025 match Lahman team by team: 480 rows, 0 differences",
        """
        WITH m AS (
            SELECT season, team_id, wins, losses FROM main.standings
            WHERE season BETWEEN 2010 AND 2025
        ), l AS (
            SELECT x.season, x.mlb_team_id AS team_id, t.W, t.L, x.lahman_team_id
            FROM xw_team_season x
            JOIN lahman_teams t ON t.yearID = x.season AND t.teamID = x.lahman_team_id
            WHERE x.season BETWEEN 2010 AND 2025
        ), seasons AS (SELECT range AS season FROM range(2010, 2026))
        SELECT coalesce(m.season, l.season) AS season,
               coalesce(m.team_id, l.team_id) AS team_id,
               CASE WHEN m.team_id IS NULL THEN 'Lahman ' || l.lahman_team_id
                        || ' has no standings row (unseeded franchise?)'
                    WHEN l.season IS NULL THEN 'standings team has no Lahman row'
                    ELSE format('W-L {}-{} vs Lahman {}-{}', m.wins, m.losses, l.W, l.L)
               END AS problem
        FROM m FULL JOIN l ON m.season = l.season AND m.team_id = l.team_id
        WHERE m.wins IS DISTINCT FROM l.W OR m.losses IS DISTINCT FROM l.L
        UNION ALL
        SELECT season, team_id, 'maps to ' || count(*) || ' Lahman teams'
        FROM l WHERE team_id IS NOT NULL GROUP BY ALL HAVING count(*) > 1
        UNION ALL
        SELECT s.season, NULL, format('{} standings rows, {} Lahman rows (want 30 each)',
               (SELECT count(*) FROM m WHERE m.season = s.season),
               (SELECT count(*) FROM l WHERE l.season = s.season))
        FROM seasons s
        WHERE (SELECT count(*) FROM m WHERE m.season = s.season) <> 30
           OR (SELECT count(*) FROM l WHERE l.season = s.season) <> 30
        ORDER BY 1, 2
        """,
    ),
)


def _present(conn: duckdb.DuckDBPyConnection) -> set[str]:
    rows = conn.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = 'main' AND table_catalog IN (current_database(), 'temp')"
    ).fetchall()
    return {r[0] for r in rows}


def create_views(conn: duckdb.DuckDBPyConnection, *, temporary: bool) -> list[str]:
    """Create every history view whose inputs exist.

    Args:
        conn: A DuckDB connection; read-only connections need ``temporary=True``.
        temporary: Create TEMP views (read-only readers) instead of persistent ones.

    Returns:
        Names of the views skipped because an input is missing.
    """
    present = _present(conn)
    kind = "TEMP VIEW" if temporary else "VIEW"
    skipped: list[str] = []
    for view in VIEWS:
        missing = [n for n in view.needs if n not in present]
        if missing:
            logger.warning("view %s skipped: missing %s", view.name, missing)
            skipped.append(view.name)
            continue
        conn.execute(f"CREATE OR REPLACE {kind} {view.name} AS {view.sql}")
        present.add(view.name)
    return skipped


def run_checks(
    conn: duckdb.DuckDBPyConnection, names: tuple[str, ...] | None = None
) -> list[CheckResult]:
    """Run the named checks (all by default) against views already created.

    Args:
        conn: A connection on which ``create_views`` has run.
        names: Check names such as ``("C6",)``; ``None`` runs every check.

    Returns:
        One result per check, in ``CHECKS`` order.
    """
    present = _present(conn)
    results: list[CheckResult] = []
    for check in CHECKS:
        if names is not None and check.name not in names:
            continue
        missing = [n for n in check.needs if n not in present]
        if missing:
            results.append(CheckResult(check.name, "not_run", detail=f"missing {missing}"))
            continue
        rows = conn.execute(check.sql).fetchall()
        status: Literal["pass", "fail"] = "fail" if rows else "pass"
        results.append(CheckResult(check.name, status, len(rows), rows[:SAMPLE], check.passes))
    return results
