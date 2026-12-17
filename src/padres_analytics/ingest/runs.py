"""Ingest run recording — freshness guard per §2.5."""

from __future__ import annotations

import json
import logging
import re
import uuid
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import duckdb

logger = logging.getLogger(__name__)


@contextmanager
def record_run(
    conn: duckdb.DuckDBPyConnection,
    source: str,
    note: str | None = None,
) -> Generator[dict[str, object], None, None]:
    """Context manager that records an ingest_runs row.

    Yields a mutable dict so callers can set ``rows_written`` before exit, and optionally
    ``source_version``, ``coverage_start``, ``coverage_through`` (dates), ``counts`` (dict),
    ``checks`` (name to ``{"ok": bool, "detail": str}``) and ``content_sha256``. They are
    written only on a clean exit, so a failed run never looks recorded.
    On clean exit sets ``complete=True`` and ``finished_at``. On exception
    sets ``complete=False`` so detectors can refuse stale inputs.

    Args:
        conn: Write-mode padres.db connection.
        source: Logical source name (e.g. ``"mlb-stats-api/leaders"``).
        note: Optional free-text context.

    Yields:
        Mutable result dict with key ``rows_written`` (int, default 0).

    Example::

        with record_run(conn, "mlb-stats-api/leaders", note="homeRuns 2026") as run:
            rows = ingest_leaders(conn, ...)
            run["rows_written"] = rows
    """
    run_id = str(uuid.uuid4())
    started_at = datetime.now(UTC)
    result: dict[str, object] = {"rows_written": 0}

    conn.execute(
        """
        INSERT INTO ingest_runs (run_id, source, started_at, complete, note)
        VALUES (?, ?, ?, FALSE, ?)
        """,
        [run_id, source, started_at, note],
    )
    logger.debug("ingest_run %s started: source=%s", run_id, source)

    try:
        yield result
        finished_at = datetime.now(UTC)
        conn.execute(
            """
            UPDATE ingest_runs
            SET finished_at = ?, complete = TRUE, rows_written = ?, source_version = ?,
                coverage_start = ?, coverage_through = ?, counts_json = ?, checks_json = ?,
                content_sha256 = ?
            WHERE run_id = ?
            """,
            [
                finished_at,
                result["rows_written"],
                result.get("source_version"),
                result.get("coverage_start"),
                result.get("coverage_through"),
                json.dumps(result["counts"]) if "counts" in result else None,
                json.dumps(result["checks"]) if "checks" in result else None,
                result.get("content_sha256"),
                run_id,
            ],
        )
        logger.info(
            "ingest_run %s complete: source=%s rows=%s",
            run_id,
            source,
            result["rows_written"],
        )
    except Exception:
        finished_at = datetime.now(UTC)
        conn.execute(
            """
            UPDATE ingest_runs
            SET finished_at = ?, complete = FALSE
            WHERE run_id = ?
            """,
            [finished_at, run_id],
        )
        logger.error("ingest_run %s failed: source=%s", run_id, source)
        raise


def last_complete_run(
    conn: duckdb.DuckDBPyConnection,
    source: str,
) -> datetime | None:
    """Return the finished_at timestamp of the most recent complete run for source.

    Args:
        conn: Read-mode padres.db connection.
        source: Logical source name.

    Returns:
        datetime (UTC) or None if no complete run exists.
    """
    row = conn.execute(
        """
        SELECT MAX(finished_at)
        FROM ingest_runs
        WHERE source = ? AND complete = TRUE
        """,
        [source],
    ).fetchone()
    return row[0] if row and row[0] is not None else None


def known_run(
    conn: duckdb.DuckDBPyConnection, source: str, as_of: date
) -> dict[str, object] | None:
    """The newest complete run of a source finished by the end of ``as_of``, or None.

    Args:
        conn: Read-mode padres.db connection.
        source: Logical source name.
        as_of: Required date; there is no default.
    """
    cur = conn.execute(
        "SELECT * FROM ingest_runs WHERE source = ? AND complete = TRUE "
        "AND finished_at < CAST(? AS TIMESTAMP) + INTERVAL 1 DAY "
        "ORDER BY finished_at DESC LIMIT 1",
        [source, as_of],
    )
    row = cur.fetchone()
    if row is None:
        return None
    return dict(zip([d[0] for d in cur.description], row, strict=True))


DERIVED = "derived: season closed before the run"
_SEASON = re.compile(r"/((?:19|20)\d\d)(?=/|$)")


def backfill_coverage(conn: duckdb.DuckDBPyConnection, apply: bool = False) -> dict[str, object]:
    """Record coverage for old runs where it follows from the run itself.

    A run that names a season, wrote rows and started after that season's last scheduled game
    covered the whole season as published. It gets the schedule's first and last dates and a
    ``source_version`` saying the value was derived. Every other run stays unrecorded: a run
    made during a season cannot be dated from what was kept.

    Args:
        conn: Padres database connection; writable when ``apply`` is true.
        apply: Write the values. Otherwise only count.

    Returns:
        Runs derived and left unrecorded, by feed.
    """
    spans = {
        s: (first, last)
        for s, first, last in conn.execute(
            "SELECT season, min(game_date), max(game_date) FROM game_schedule GROUP BY season"
        ).fetchall()
    }
    rows = conn.execute(
        "SELECT run_id, source, CAST(started_at AS DATE), coalesce(rows_written, 0) "
        "FROM ingest_runs WHERE complete AND coverage_through IS NULL AND checks_json IS NULL"
    ).fetchall()
    derived: dict[str, int] = {}
    left: dict[str, int] = {}
    updates = []
    for run_id, source, started, written in rows:
        feed = re.sub(r"/\d+(?=/|$)", "/*", source)
        match = _SEASON.search(source)
        span = spans.get(int(match[1])) if match else None
        if span and written > 0 and started > span[1]:
            derived[feed] = derived.get(feed, 0) + 1
            updates.append([span[0], span[1], DERIVED, run_id])
        else:
            left[feed] = left.get(feed, 0) + 1
    if apply and updates:
        conn.executemany(
            "UPDATE ingest_runs SET coverage_start = ?, coverage_through = ?, "
            "source_version = coalesce(source_version, ?) WHERE run_id = ?",
            updates,
        )
    return {
        "applied": apply,
        "derived": sum(derived.values()),
        "unrecorded": sum(left.values()),
        "derived_by_feed": dict(sorted(derived.items())),
        "unrecorded_by_feed": dict(sorted(left.items())),
    }


def _by_feed(sources: list[dict[str, object]]) -> list[dict[str, object]]:
    """Collapse unrecorded per-player and per-season sources into one line per feed.

    Anything recorded or otherwise flagged stays on its own line.
    """
    out: list[dict[str, object]] = []
    feeds: dict[str, dict[str, object]] = {}
    for s in sources:
        name = str(s["source"])
        feed = re.sub(r"/\d+(?=/|$)", "/*", name)
        if s["flags"] != ["UNRECORDED"] or feed == name:
            out.append(s)
        elif feed not in feeds:
            feeds[feed] = {**s, "source": feed, "sources": 1, "counts": None}
            out.append(feeds[feed])
        else:
            line = feeds[feed]
            line["sources"] += 1  # type: ignore[operator]
            line["finished_at"] = max(str(line["finished_at"]), str(s["finished_at"]))
    return out


def report(
    conn: duckdb.DuckDBPyConnection, max_age_days: int | None = None, today: date | None = None
) -> dict[str, object]:
    """Latest run per source with flags. Writes nothing.

    Flags: UNRECORDED (latest complete run has no coverage), INCOMPLETE (latest run failed),
    CHECK_FAILED, NO_CHECKS, and STALE only when ``max_age_days`` is given.
    """
    today = today or datetime.now(UTC).date()
    cur = conn.execute(
        "SELECT * FROM ingest_runs QUALIFY row_number() OVER "
        "(PARTITION BY source ORDER BY started_at DESC) = 1 ORDER BY source"
    )
    cols = [d[0] for d in cur.description]
    sources, unrecorded = [], 0
    for row in cur.fetchall():
        r = dict(zip(cols, row, strict=True))
        checks = json.loads(r["checks_json"]) if r["checks_json"] else {}
        flags = []
        if not r["complete"]:
            flags.append("INCOMPLETE")
        else:
            if any(not c.get("ok") for c in checks.values()):
                flags.append("CHECK_FAILED")
            if r["coverage_through"] is None:
                if not checks:
                    flags.append("UNRECORDED")
                    unrecorded += 1
            else:
                if not checks:
                    flags.append("NO_CHECKS")
                age = (today - r["coverage_through"]).days
                if max_age_days is not None and age > max_age_days:
                    flags.append("STALE")
        sources.append(
            {
                "source": r["source"],
                "finished_at": str(r["finished_at"]),
                "complete": r["complete"],
                "coverage_through": str(r["coverage_through"]) if r["coverage_through"] else None,
                "counts": json.loads(r["counts_json"]) if r["counts_json"] else None,
                "failed_checks": [k for k, c in checks.items() if not c.get("ok")],
                "flags": flags,
            }
        )
    fail = any({"INCOMPLETE", "CHECK_FAILED"} & set(s["flags"]) for s in sources)  # type: ignore[arg-type]
    return {"sources": _by_feed(sources), "unrecorded": unrecorded, "fail": fail}
