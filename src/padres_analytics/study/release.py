"""Per-study release check and the person-level identity lookup."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    import duckdb

logger = logging.getLogger(__name__)

PERSON_CHECKS = ("C1", "C2", "C3", "C4", "C5")
CROSS_SOURCE = "cross-source-person"
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)?$")


class ReleaseError(ValueError):
    """A request broke a release rule; nothing was written."""


def trade_lab_version(path: Path) -> str:
    """Name, size and modification time of the attached Trade Lab database."""
    st = path.stat()
    stamp = datetime.fromtimestamp(st.st_mtime, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return f"{path.name} {st.st_size} bytes modified {stamp}"


_PAIR = re.compile(r"-> (\S+), retro -> (\S+)")


def _ambiguous_people(conn: duckdb.DuckDBPyConnection) -> set[str]:
    """Every person any ambiguity row touches, whatever source the row is filed under.

    A conflict is filed under one source (nearly all under Lahman), but the person it
    corrupts is joined to from every source, so a cohort from Statcast or Retrosheet must
    see it too.
    """
    people: set[str] = set()
    for (pk,) in conn.execute(
        "SELECT CAST(source_id AS VARCHAR) FROM xw_ambiguous "
        "WHERE kind = 'person_has_many_ids_in_source'"
    ).fetchall():
        people.add(pk)
    for (pk,) in conn.execute(
        "SELECT DISTINCT CAST(s.person_key AS VARCHAR) FROM xw_ambiguous a "
        "JOIN xw_ids_seen s ON s.source = a.source "
        "AND CAST(s.source_id AS VARCHAR) = CAST(a.source_id AS VARCHAR) "
        "WHERE a.kind <> 'person_has_many_ids_in_source' "
        "AND a.kind <> 'register_id_shared' AND s.person_key IS NOT NULL"
    ).fetchall():
        people.add(pk)
    for (pk,) in conn.execute(
        "SELECT DISTINCT CAST(r.person_key AS VARCHAR) FROM xw_ambiguous a "
        "JOIN xw_register_ids r ON r.key_kind = a.source "
        "AND r.key_value = CAST(a.source_id AS VARCHAR) WHERE a.kind = 'register_id_shared'"
    ).fetchall():
        people.add(pk)
    for (detail,) in conn.execute(
        "SELECT detail FROM xw_ambiguous WHERE kind LIKE '%bbref_retro_disagree'"
    ).fetchall():
        m = _PAIR.search(str(detail))
        if m:
            people.update(m.groups())
    return people


def lookup(
    conn: duckdb.DuckDBPyConnection, source: str, ids: Sequence[str | int]
) -> dict[str, Any]:
    """Classify every cohort ID as mapped, unmapped, ambiguous or unseen; drop none.

    Returns:
        ``{"mapped": [...], "excluded": [{source_id, reason, detail}], "counts": {...}}``.
    """
    wanted = [str(i) for i in ids]
    seen = {
        str(sid): (pk, rows, first, last)
        for sid, pk, rows, first, last in conn.execute(
            "SELECT CAST(source_id AS VARCHAR), person_key, rows, first_season, last_season "
            "FROM xw_ids_seen WHERE source = ?",
            [source],
        ).fetchall()
    }
    amb_ids, amb_people = set(), set()
    for kind, sid in conn.execute(
        "SELECT kind, CAST(source_id AS VARCHAR) FROM xw_ambiguous WHERE source = ?", [source]
    ).fetchall():
        (amb_people if kind == "person_has_many_ids_in_source" else amb_ids).add(sid)
    amb_people |= _ambiguous_people(conn)
    mapped: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    for sid in dict.fromkeys(wanted):
        hit = seen.get(sid)
        if hit is None:
            excluded.append({"source_id": sid, "reason": "unseen", "detail": "not in the data"})
        elif hit[0] is None:
            excluded.append({"source_id": sid, "reason": "unmapped",
                             "detail": f"{hit[1]} rows, seasons {hit[2]}-{hit[3]}"})  # fmt: skip
        elif sid in amb_ids or str(hit[0]) in amb_people:
            excluded.append({"source_id": sid, "reason": "ambiguous",
                             "detail": f"person {hit[0]}"})  # fmt: skip
        else:
            mapped.append({"source_id": sid, "person_key": hit[0]})
    return {
        "mapped": mapped,
        "excluded": excluded,
        "counts": {"cohort": len(wanted), "distinct": len(set(wanted)),
                   "mapped": len(mapped), "excluded": len(excluded)},
    }  # fmt: skip


def accept_exception(
    conn: duckdb.DuckDBPyConnection,
    study_id: str,
    source: str,
    source_id: str,
    reason: str,
    accepted_by: str,
    now: datetime | None = None,
) -> None:
    """Record an accepted exclusion, only for an ID the lookup shows as excluded now."""
    if not reason.strip() or not accepted_by.strip():
        raise ReleaseError("an exception needs a reason and a name")
    found = lookup(conn, source, [source_id])["excluded"]
    if not found:
        raise ReleaseError(f"{source_id} maps cleanly in {source}; there is nothing to except")
    conn.execute(
        "INSERT INTO lab_release_exceptions VALUES (?, ?, ?, ?, ?, ?)",
        [study_id, source, str(source_id), reason.strip(), accepted_by.strip(),
         now or datetime.now()],
    )  # fmt: skip


def _column_problems(
    conn: duckdb.DuckDBPyConnection, fields: Sequence[str], dates: dict[str, tuple[date, date]]
) -> list[str]:
    problems = []
    for spec in [*fields, *dates]:
        if not _IDENT.match(spec.rsplit(".", 1)[0]) or "." not in spec:
            raise ReleaseError(f"{spec!r} must be table.column with plain identifiers")
    for spec in fields:
        table, col = spec.rsplit(".", 1)
        have = conn.execute(
            "SELECT 1 FROM information_schema.columns WHERE table_name = ? AND column_name = ?",
            [table.rsplit(".", 1)[-1], col],
        ).fetchone()
        if have is None:
            problems.append(f"field_missing {spec}")
    for spec, (start, end) in dates.items():
        table, col = spec.rsplit(".", 1)
        if not _IDENT.match(col):
            raise ReleaseError(f"{spec!r} must be table.column with plain identifiers")
        row = conn.execute(f"SELECT MIN({col})::DATE, MAX({col})::DATE FROM {table}").fetchone()
        lo, hi = row if row else (None, None)
        if lo is None or hi is None or lo > start or hi < end:
            problems.append(f"dates_short {spec} holds {lo} to {hi}, study needs {start} to {end}")
    return problems


def release(
    conn: duckdb.DuckDBPyConnection,
    study_id: str,
    requires: Sequence[str],
    statuses: dict[str, str],
    capabilities: dict[str, bool] | None = None,
    require_capabilities: Sequence[str] = (),
    cohort: dict[str, Any] | None = None,
    fields: Sequence[str] = (),
    dates: dict[str, tuple[date, date]] | None = None,
    cross_source: bool = False,
    trade_lab: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Check a study's pinned inputs, store the result and return it, pass or fail."""
    now = now or datetime.now()
    capabilities = capabilities or {}
    need = list(dict.fromkeys([*requires, *(PERSON_CHECKS if cross_source else ())]))
    caps = list(dict.fromkeys([*require_capabilities, *((CROSS_SOURCE,) if cross_source else ())]))
    if not study_id.strip():
        raise ReleaseError("a release needs a study id")
    problems = [f"check_{n} {statuses.get(n, 'absent')}" for n in need if statuses.get(n) != "pass"]
    problems += [f"capability_{c} unsupported" for c in caps if capabilities.get(c) is not True]
    counts: dict[str, Any] = {}
    excluded: list[dict[str, Any]] = []
    if cohort is not None:
        res = lookup(conn, cohort["source"], cohort["ids"])
        accepted = {
            r[0]
            for r in conn.execute(
                "SELECT source_id FROM lab_release_exceptions WHERE study_id = ? AND source = ?",
                [study_id, cohort["source"]],
            ).fetchall()
        }
        excluded = [{**e, "accepted": e["source_id"] in accepted} for e in res["excluded"]]
        loose = [e for e in excluded if not e["accepted"]]
        counts = {**res["counts"], "excluded_accepted": len(excluded) - len(loose),
                  "excluded_unaccepted": len(loose)}  # fmt: skip
        if loose:
            problems.append(f"unaccepted_exclusions {len(loose)} of {res['counts']['cohort']}")
    problems += _column_problems(conn, fields, dates or {})
    if cross_source and cohort is None:
        problems.append("cross_source_needs_cohort: no cohort was looked up")
    if not (need or caps or fields or cohort is not None):
        problems.append("no_requirements: nothing was checked")
    verdict = "fail" if problems else "pass"
    prior = conn.execute(
        "SELECT COUNT(*) FROM lab_releases WHERE study_id = ?", [study_id]
    ).fetchone()
    stamp = f"{study_id}|{now.isoformat()}|{prior[0] if prior else 0}"
    rid = hashlib.sha256(stamp.encode()).hexdigest()[:16]
    conn.execute(
        "INSERT INTO lab_releases VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [rid, study_id, now, verdict, json.dumps(need), json.dumps(statuses, sort_keys=True),
         json.dumps(capabilities, sort_keys=True), json.dumps(counts),
         json.dumps(excluded), json.dumps(problems), trade_lab],
    )  # fmt: skip
    return {"release_id": rid, "verdict": verdict, "problems": problems, "counts": counts,
            "excluded": excluded, "trade_lab_version": trade_lab}  # fmt: skip


def latest(conn: duckdb.DuckDBPyConnection, study_id: str) -> dict[str, Any] | None:
    """The newest stored release for a study, or None."""
    cur = conn.execute(
        "SELECT * FROM lab_releases WHERE study_id = ? ORDER BY recorded_at DESC LIMIT 1",
        [study_id],
    )
    row = cur.fetchone()
    return dict(zip([d[0] for d in cur.description], row, strict=True)) if row else None
