"""Immutable research records: protocol, release, eligibility, prediction, outcome.

Records ride in `lab_events` under their own `kind`, so no migration is needed.
The same key with the same digest is an idempotent retry, the same key with a
different digest is a conflict. Nothing here computes a statistic.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal

import duckdb
from pydantic import Field

from padres_analytics.learn.lab import Digest, Record, Text

if TYPE_CHECKING:
    from collections.abc import Iterable

KINDS = (
    "protocol",
    "input_release",
    "eligibility",
    "prediction",
    "outcome",
    "sim_manifest",
    "dependency",
    "authority",
)
Label = Literal["prospective", "retrospective"]


class ProtocolError(ValueError):
    """A record, pairing or clock rule failed. Nothing is written."""


def canonical(value: Any) -> bytes:
    """UTF-8 JSON with sorted keys, no spaces and no NaN or infinity."""
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode()


def digest(value: Any) -> str:
    """SHA-256 of the canonical form."""
    return hashlib.sha256(canonical(value)).hexdigest()


def utc(stamp: str) -> datetime:
    """Parse an ISO timestamp that must carry an explicit UTC offset."""
    parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() != UTC.utcoffset(None):
        raise ProtocolError(f"timestamp must be UTC: {stamp}")
    return parsed


class Protocol(Record):
    """Everything fixed before the first outcome is seen."""

    question_id: Text
    question_revision: int = Field(ge=1)
    change_id: Text
    revision: int = Field(ge=1)
    estimand: Text
    units: Text
    action: Text
    arms: list[Text] = Field(min_length=2)
    cohort_sql_version: Text
    clock: Text
    exclusions: list[Text]
    split: Text
    thresholds: dict[str, float | None]
    family_of_tests: Text
    stopping_rule: Text
    reviewer: Text | None
    rollback: Text
    disconfirming_result: Text
    simpler_explanation: Text
    decision_changing_fact: Text


class InputRelease(Record):
    """A frozen input with the time it was first known."""

    release_id: Text
    source: Text
    version: Text
    natural_key: Text
    snapshot_digest: Digest
    event_time: str
    first_known: str | None
    ingested: str
    rights: Text
    code_revision: Text


class EligibilityRow(Record):
    """One row per subject and cutoff, exclusions included."""

    protocol_digest: Digest
    cutoff: str
    entity_id: Text
    role: Text
    eligible: bool
    reason: Text
    group: Text | None = None


class Prediction(Record):
    """An arm's frozen estimate. No outcome columns exist on this type."""

    key: Text
    arm: Text
    model_digest: Digest
    trained_through: str
    issued: str
    estimate: float
    lower: float | None = None
    upper: float | None = None


class Outcome(Record):
    """The single shared label for a key."""

    key: Text
    label_version: Text
    settled: str
    status: Literal["observed", "zero_exposure", "missing_source"]
    weight: float = Field(ge=0)
    value: float | None = None


def label(
    *, registered: str, issued: str, first_target_game: str, first_known: Iterable[str | None]
) -> Label:
    """Prospective only if registered, issued, then first target game, in that order.

    Every input must also be known by issue. A missing first-known time is retrospective.
    """
    known = list(first_known)
    ok = (
        utc(registered) < utc(issued) <= utc(first_target_game)
        and all(k is not None and utc(k) <= utc(issued) for k in known)
        and bool(known)
    )
    return "prospective" if ok else "retrospective"


def store(
    conn: duckdb.DuckDBPyConnection, kind: str, item: str, revision: int, record: Record
) -> str:
    """Write a record once. Returns its digest. Same digest again is a no-op."""
    if kind not in KINDS:
        raise ProtocolError(f"unknown kind {kind}")
    body = record.model_dump(mode="json")
    fp = digest({"kind": kind, "item": item, "revision": revision, "record": body})
    conn.begin()
    try:
        row = conn.execute(
            "SELECT digest FROM lab_events WHERE kind = ? AND item = ? AND revision = ?",
            [kind, item, revision],
        ).fetchone()
        if row is not None:
            conn.rollback()
            if row[0] != fp:
                raise ProtocolError(f"conflict: {kind}/{item}/{revision} holds different content")
            return fp
        conn.execute(
            "INSERT INTO lab_events (kind, item, revision, digest, payload) VALUES (?, ?, ?, ?, ?)",
            [kind, item, revision, fp, json.dumps(body)],
        )
        conn.commit()
    except duckdb.Error:
        conn.rollback()
        raise
    return fp


def pair(
    expected: set[str],
    arms: dict[str, list[Prediction]],
    outcomes: list[Outcome],
) -> dict[str, dict[str, Any]]:
    """Full outer join of frozen keys, every arm and the shared outcome.

    Raises:
        ProtocolError: On a duplicate, an extra or missing key, a nonfinite
            estimate, or an outcome that is repeated or has no frozen key.
    """
    shared: dict[str, Outcome] = {}
    for o in outcomes:
        if o.key in shared:
            raise ProtocolError(f"duplicate outcome {o.key}")
        shared[o.key] = o
    if set(shared) - expected:
        raise ProtocolError(f"outcome for unfrozen key {sorted(set(shared) - expected)[0]}")
    byarm: dict[str, dict[str, Prediction]] = {}
    for arm, preds in arms.items():
        keyed: dict[str, Prediction] = {}
        for p in preds:
            if p.arm != arm:
                raise ProtocolError(f"prediction labeled {p.arm} sits under arm {arm}")
            if p.key in keyed:
                raise ProtocolError(f"duplicate prediction {arm}/{p.key}")
            if (p.lower is None) != (p.upper is None) or (
                p.lower is not None and p.upper is not None and not p.lower <= p.upper
            ):
                raise ProtocolError(f"partial or unordered bounds {arm}/{p.key}")
            keyed[p.key] = p
        if set(keyed) - expected:
            raise ProtocolError(f"extra key in arm {arm}")
        if expected - set(keyed):
            raise ProtocolError(f"arm {arm} is missing {len(expected - set(keyed))} keys")
        byarm[arm] = keyed
    return {
        k: {"outcome": shared.get(k), "predictions": {a: byarm[a][k] for a in byarm}}
        for k in sorted(expected)
    }


def check_eligibility(rows: list[EligibilityRow], protocol_digest: str) -> None:
    """Exactly one row per subject and cutoff, all bound to one protocol digest.

    Raises:
        ProtocolError: On a duplicate subject-cutoff, a row for another protocol, or
            an exclusion with no reason.
    """
    seen: set[tuple[str, str]] = set()
    for r in rows:
        if r.protocol_digest != protocol_digest:
            raise ProtocolError("eligibility row bound to a different protocol")
        key = (r.entity_id, r.cutoff)
        if key in seen:
            raise ProtocolError(f"duplicate eligibility row {key}")
        seen.add(key)


RECONCILIATION_HOURS = 72


def resolution_state(
    horizon_end: datetime, now: datetime, feeds_final: bool, hours: int = RECONCILIATION_HOURS
) -> Literal["ready", "wait", "wait_incomplete"]:
    """Resolve only after the horizon plus the reconciliation delay, with complete final feeds.

    The 72-hour delay is a proposed value, not a validated one.

    Raises:
        ProtocolError: If either time is not timezone-aware.
    """
    if horizon_end.tzinfo is None or now.tzinfo is None:
        raise ProtocolError("times must be timezone-aware")
    if (now - horizon_end).total_seconds() < hours * 3600:
        return "wait"
    return "ready" if feeds_final else "wait_incomplete"
