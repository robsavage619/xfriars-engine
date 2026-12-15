"""Rejections of a Lahman bbrefID or retroID claim that names someone else's register person."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb

from padres_analytics.storage.history import create_views

CLAIMS = ("bbref", "retro", "both")


class RejectError(ValueError):
    """The file or the effect of writing it was refused; nothing was written."""


def load(path: Path) -> list[dict[str, str]]:
    """Read a JSON list of ``{player_id, claim, evidence}`` objects."""
    rows = json.loads(path.read_text())
    if not isinstance(rows, list):
        raise RejectError("the file must hold a JSON list")
    return rows


def validate(conn: duckdb.DuckDBPyConnection, rows: list[dict[str, str]]) -> None:
    """Refuse an unknown player, a claim the player does not hold, or empty evidence."""
    problems: list[str] = []
    seen: set[str] = set()
    for n, r in enumerate(rows, 1):
        pid, claim = r.get("player_id", ""), r.get("claim", "")
        if pid in seen:
            problems.append(f"row {n}: {pid} appears twice")
        seen.add(pid)
        if claim not in CLAIMS:
            problems.append(f"row {n}: claim must be one of {', '.join(CLAIMS)}")
        if not str(r.get("evidence", "")).strip():
            problems.append(f"row {n}: {pid} has no evidence")
        held = conn.execute(
            "SELECT coalesce(trim(bbrefID), '') <> '', coalesce(trim(retroID), '') <> '' "
            "FROM lahman_people WHERE playerID = ?",
            [pid],
        ).fetchone()
        if held is None:
            problems.append(f"row {n}: {pid} is not in lahman_people")
        elif (claim == "bbref" and not held[0]) or (claim == "retro" and not held[1]):
            problems.append(f"row {n}: {pid} has no {claim} claim to reject")
        elif claim == "both" and not (held[0] or held[1]):
            problems.append(f"row {n}: {pid} has no claim to reject")
    if problems:
        raise RejectError("; ".join(problems))


def _n(conn: duckdb.DuckDBPyConnection, sql: str) -> int:
    row = conn.execute(sql).fetchone()
    return int(row[0]) if row else 0


def _counts(conn: duckdb.DuckDBPyConnection) -> dict[str, int]:
    create_views(conn, temporary=True)
    return {
        "c5_rows": _n(conn, "SELECT count(*) FROM xw_ambiguous"),
        "lahman_unmapped": _n(
            conn, "SELECT count(*) FROM xw_unmapped WHERE source = 'lahman_people'"
        ),
    }


def _keys(conn: duckdb.DuckDBPyConnection, ids: list[str]) -> dict[str, str | None]:
    return {
        pid: key
        for pid, key in conn.execute(
            "SELECT source_id, person_key FROM xw_person WHERE source = 'lahman_people' "
            f"AND source_id IN ({', '.join('?' for _ in ids)})",
            ids,
        ).fetchall()
    }


def apply(
    conn: duckdb.DuckDBPyConnection,
    rows: list[dict[str, str]],
    reviewer: str,
    *,
    write: bool,
    expect_c5: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Show the effect of the rejections and, with ``write``, store them.

    The rows go in inside a transaction, the views are rebuilt, and the counts are read. A dry
    run rolls back. A write commits only when ``expect_c5`` (if given) equals the C5 row count.

    Args:
        conn: A writable connection to the database holding the crosswalk.
        rows: Validated-or-not rejection rows; they are validated here.
        reviewer: Name stored on every row.
        write: Store the rows when the effect is as expected.
        expect_c5: Required C5 row count after the rows are in, or None to skip the test.
        now: Review time for tests.

    Returns:
        Counts before and after, each player's person key before and after, and how many
        rows were new.

    Raises:
        RejectError: bad rows, a different existing rejection, or an unexpected C5 count.
    """
    if not reviewer.strip():
        raise RejectError("a reviewer name is required")
    validate(conn, rows)
    ids = [r["player_id"] for r in rows]
    have = dict(
        conn.execute(
            "SELECT player_id, claim || '|' || evidence FROM xw_lahman_rejections"
        ).fetchall()
    )
    for r in rows:
        old = have.get(r["player_id"])
        if old is not None and old != f"{r['claim']}|{r['evidence']}":
            raise RejectError(f"{r['player_id']} already has a different rejection")
    new = [r for r in rows if r["player_id"] not in have]
    now = now or datetime.now(UTC).replace(tzinfo=None)
    before = _counts(conn)
    keys_before = _keys(conn, ids)
    conn.execute("BEGIN")
    try:
        if new:
            conn.executemany(
                "INSERT INTO xw_lahman_rejections "
                "(player_id, claim, evidence, reviewer, reviewed_at) VALUES (?, ?, ?, ?, ?)",
                [[r["player_id"], r["claim"], r["evidence"], reviewer.strip(), now] for r in new],
            )
        after = _counts(conn)
        keys_after = _keys(conn, ids)
        if write and expect_c5 is not None and after["c5_rows"] != expect_c5:
            raise RejectError(f"C5 would have {after['c5_rows']} rows, expected {expect_c5}")
    except (RejectError, duckdb.Error):
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT" if write else "ROLLBACK")
    return {
        "new": len(new),
        "before": before,
        "after": after,
        "keys": {p: [keys_before.get(p), keys_after.get(p)] for p in ids},
        "written": write,
    }
