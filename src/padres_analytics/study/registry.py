"""Immutable private decision revisions with dated evidence dependencies."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

import duckdb

from padres_analytics.learn.lab import _unique
from padres_analytics.study.replay import Packet, _timestamp, decide

if TYPE_CHECKING:
    from collections.abc import Sequence

KIND = "decision"


def _sha(value: Any) -> str:
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(text.encode()).hexdigest()


def _load(conn: duckdb.DuckDBPyConnection, case_id: str) -> list[tuple[int, str, dict[str, Any]]]:
    rows = conn.execute(
        "SELECT revision, digest, payload FROM lab_events WHERE kind = ? AND item = ? "
        "ORDER BY revision",
        [KIND, case_id],
    ).fetchall()
    return [(r, d, json.loads(p)) for r, d, p in rows]


def register(
    conn: duckdb.DuckDBPyConnection,
    raw: str,
    studies: Sequence[str] = (),
    now: datetime | None = None,
) -> tuple[str, str]:
    """Record one replay packet and its verdict as an immutable revision.

    Args:
        conn: Write-mode connection.
        raw: Replay input JSON (see lab-decision-replay).
        studies: Existing study IDs to link.
        now: UTC clock override for tests.

    Returns:
        The stored event digest and the disposition.

    Raises:
        ValueError: On any rejected registration. Nothing is written.
        duckdb.Error: When the database is locked or the write fails.
    """
    now = now or datetime.now(UTC)
    packet = Packet.model_validate(json.loads(raw, object_pairs_hook=_unique, parse_float=Decimal))
    result = decide(raw)
    if now >= _timestamp(packet.expires):
        raise ValueError("Expired at registration")
    unknown = [
        s
        for s in studies
        if conn.execute("SELECT 1 FROM study_dossiers WHERE study_id = ?", [s]).fetchone() is None
    ]
    if unknown:
        raise ValueError(f"Unknown study: {', '.join(sorted(unknown))}")
    payload = {
        "packet": json.loads(raw),
        "input_sha256": result["input_sha256"],
        "result": result,
        "result_sha256": _sha(result),
        "studies": sorted(set(studies)),
    }
    fingerprint = _sha(payload)
    for attempt in (0, 1):
        conn.begin()
        try:
            prior = _load(conn, packet.case_id)
            same = [d for r, d, _ in prior if r == packet.revision]
            if same and same[0] == fingerprint:
                conn.rollback()
                return fingerprint, result["disposition"]
            if same:
                raise ValueError("Divergent retry for this case and revision")
            parent = prior[-1] if prior else None
            if packet.revision != len(prior) + 1:
                raise ValueError("Revision gap or reorder")
            if parent is not None and packet.previous != parent[2]["input_sha256"]:
                raise ValueError("Previous does not match the parent revision")
            conn.execute(
                "INSERT INTO lab_events (kind, item, revision, digest, payload) "
                "VALUES (?, ?, ?, ?, ?)",
                [KIND, packet.case_id, packet.revision, fingerprint, json.dumps(payload)],
            )
            for e in packet.evidence:
                conn.execute(
                    "INSERT INTO evidence_manifest "
                    "(evidence_id, sha256, known_at, through, valid_until, status) "
                    "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                    [e.id, e.sha256, e.known_at, e.through, e.valid_until, e.status],
                )
                conn.execute(
                    "INSERT INTO decision_dependencies VALUES (?, ?, ?, ?)",
                    [packet.case_id, packet.revision, e.id, e.sha256],
                )
            conn.commit()
            return fingerprint, result["disposition"]
        except duckdb.TransactionException:
            conn.rollback()
            if attempt:
                raise
        except BaseException:
            conn.rollback()
            raise
    raise AssertionError("unreachable")


def decisions(
    conn: duckdb.DuckDBPyConnection, case_id: str | None = None, now: datetime | None = None
) -> list[dict[str, Any]]:
    """List stored revisions with derived currency. Stored verdicts never change."""
    now = now or datetime.now(UTC)
    cases = (
        [case_id]
        if case_id
        else [
            r[0]
            for r in conn.execute(
                "SELECT DISTINCT item FROM lab_events WHERE kind = ?", [KIND]
            ).fetchall()
        ]
    )
    latest = dict(
        conn.execute(
            "SELECT evidence_id, arg_max(sha256, first_registered) FROM evidence_manifest "
            "GROUP BY evidence_id"
        ).fetchall()
    )
    out = []
    for case in sorted(cases):
        rows = _load(conn, case)
        for revision, digest, payload in rows:
            reasons = []
            if revision != rows[-1][0]:
                reasons.append("SUPERSEDED_REVISION")
            if now >= _timestamp(payload["packet"]["expires"]):
                reasons.append("EXPIRED")
            reasons += sorted(
                f"EVIDENCE_CORRECTED/{e['id']}"
                for e in payload["packet"]["evidence"]
                if latest.get(e["id"]) != e["sha256"]
            )
            res = payload["result"]
            seen = conn.execute(
                "SELECT payload FROM lab_events WHERE kind = 'assessment' AND item = ? "
                "ORDER BY revision DESC LIMIT 1",
                [f"decision:{case}:{revision}"],
            ).fetchone()
            assessed = json.loads(seen[0]) if seen else None
            out.append(
                {
                    "case_id": case,
                    "revision": revision,
                    "digest": digest,
                    "disposition": res["disposition"],
                    "selected": res["selected"],
                    "verdict_reasons": res["reasons"],
                    "studies": payload["studies"],
                    "assessment": assessed["verdict"] if assessed else "unassessed",
                    "assessed_packet": assessed["packet_sha256"] if assessed else None,
                    "current": not reasons,
                    "reasons": reasons,
                }
            )
    return out
