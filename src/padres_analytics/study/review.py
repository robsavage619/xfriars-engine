"""Independent review: blinded assessments, read-once scoring, config comparison, retrieval."""

from __future__ import annotations

import hashlib
import json
import random
from collections.abc import Mapping
from datetime import UTC
from itertools import pairwise
from statistics import fmean
from typing import Any, Literal

import duckdb
from pydantic import Field

from padres_analytics.learn import lab
from padres_analytics.learn.lab import Digest, Record, Text, _unique
from padres_analytics.study.registry import _sha

CHECKS = ("leakage", "alternative_cohort", "placebo", "stronger_baseline")
CONFIGS = ("engine_only", "one_researcher", "full_team")


class Check(Record):
    """One named methodological check and whether it was run."""

    name: Literal["leakage", "alternative_cohort", "placebo", "stronger_baseline"]
    status: Literal["pass", "fail", "not_run"]
    note: Text


class Assessment(Record):
    """A methodologist's verdict on the blinded packet the engine rebuilt."""

    kind: Literal["assessment"]
    id: Text
    target_kind: Literal["decision", "exam"]
    revision: int = Field(gt=0)
    target_digest: Digest
    packet_sha256: Digest
    reviewer: Text
    verdict: Literal["approve", "revise", "reject"]
    checks: list[Check]
    reasons: list[Text]
    previous: Digest | None = None


class ConfigRun(Record):
    """One frozen packet run through one agent configuration."""

    kind: Literal["config_run"]
    id: Text
    packet_sha256: Digest
    config: Literal["engine_only", "one_researcher", "full_team"]
    reviewer: Text
    order_seed: Text
    novel_reproducible: int = Field(ge=0)
    errors_introduced: int = Field(ge=0)
    errors_caught: int = Field(ge=0)
    decisions_changed: int = Field(ge=0)
    minutes: float = Field(ge=0)
    usd: float = Field(ge=0)
    accepted: bool | None
    previous: Digest | None = None


class ReviewError(ValueError):
    """A refusal with a stable code in front."""


def _today() -> Any:
    return lab.datetime.now(UTC).date()


def _exam(conn: duckdb.DuckDBPyConnection, exam_id: str) -> lab.Exam:
    for event in lab.history(conn, _today()):
        if isinstance(event, lab.Exam) and event.id == exam_id:
            return event
    raise ReviewError(f"UNKNOWN_EXAM: {exam_id}")


def blinded_packet(
    conn: duckdb.DuckDBPyConnection, kind: str, target_id: str, revision: int = 1
) -> tuple[dict[str, Any], str, str | None]:
    """Rebuild what a reviewer may see: evidence and design, never the argument.

    Returns:
        The packet, the stored digest of the target, and the owner if one is recorded.
    """
    if kind == "decision":
        row = conn.execute(
            "SELECT digest, payload FROM lab_events WHERE kind = 'decision' AND item = ? "
            "AND revision = ?",
            [target_id, revision],
        ).fetchone()
        if row is None:
            raise ReviewError(f"UNKNOWN_DECISION: {target_id} r{revision}")
        src = json.loads(row[1])["packet"]
        packet = {
            "kind": "decision",
            "case_id": src["case_id"],
            "revision": src["revision"],
            "mode": src["mode"],
            "cutoff": src["cutoff"],
            "expires": src["expires"],
            "games": src["games"],
            "policy": src["policy"],
            "evidence": src["evidence"],
            "scenarios": src["scenarios"],
            "draws": len(src["draws"]),
            "model": src["model"],
            "options": sorted(
                (
                    {"id": o["id"], "eligibility": o["eligibility"], "outcomes": o["outcomes"]}
                    for o in src["options"]
                ),
                key=lambda o: o["id"],
            ),
        }
        return packet, row[0], None
    exam = _exam(conn, target_id)
    arms = sorted(
        (
            {
                "label": hashlib.sha256(a.version.encode()).hexdigest()[:12],
                "usd": a.usd,
                "predictions": a.predictions,
            }
            for a in exam.arms.values()
        ),
        key=lambda a: a["label"],
    )
    packet = {
        "kind": "exam",
        "protocol": exam.protocol,
        "metric": exam.metric,
        "minimum_gain": exam.minimum_gain,
        "blocks": exam.blocks,
        "cutoff": str(exam.cutoff),
        "starts": str(exam.starts),
        "ends": str(exam.ends),
        "arms": arms,
    }
    return packet, lab.digest(exam), exam.investigator


def packet_sha(packet: dict[str, Any]) -> str:
    """Hash of the blinded packet's canonical form."""
    return _sha(packet)


def _append(
    conn: duckdb.DuckDBPyConnection, kind: str, item: str, event: Record, previous: str | None
) -> str:
    fingerprint = _sha(event.model_dump(mode="json"))
    conn.begin()
    try:
        prior = conn.execute(
            "SELECT revision, digest FROM lab_events WHERE kind = ? AND item = ? ORDER BY revision",
            [kind, item],
        ).fetchall()
        if any(d == fingerprint for _, d in prior):
            conn.rollback()
            return fingerprint
        last = prior[-1][1] if prior else None
        if previous != last:
            raise ReviewError("STALE_REVISION: previous must name the latest digest")
        conn.execute(
            "INSERT INTO lab_events (kind, item, revision, digest, payload) VALUES (?, ?, ?, ?, ?)",
            [kind, item, len(prior) + 1, fingerprint, event.model_dump_json()],
        )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return fingerprint


def assess(conn: duckdb.DuckDBPyConnection, raw: str) -> tuple[str, str | None]:
    """Record one assessment after the engine rebuilds and compares the blinded packet.

    Returns:
        The stored digest and the owner, or None when the target records none.

    Raises:
        ReviewError: On any refusal. Nothing is written.
    """
    json.loads(raw, object_pairs_hook=_unique)
    event = Assessment.model_validate_json(raw)
    packet, target_digest, owner = blinded_packet(conn, event.target_kind, event.id, event.revision)
    if event.packet_sha256 != packet_sha(packet):
        raise ReviewError("PACKET_MISMATCH: the reviewer was shown a different packet")
    if event.target_digest != target_digest:
        raise ReviewError("TARGET_CHANGED: the target digest does not match the stored record")
    if owner and owner.casefold().strip() == event.reviewer.casefold().strip():
        raise ReviewError("SELF_REVIEW: the reviewer is the investigator")
    names = [c.name for c in event.checks]
    if len(set(names)) != len(names):
        raise ReviewError("DUPLICATE_CHECK")
    if event.verdict == "approve":
        status = {c.name: c.status for c in event.checks}
        if any(status.get(n) != "pass" for n in CHECKS):
            raise ReviewError("CHECKS_INCOMPLETE: approve needs every check present and passing")
    elif not event.reasons:
        raise ReviewError("REASON_REQUIRED")
    item = f"{event.target_kind}:{event.id}:{event.revision}"
    return _append(conn, "assessment", item, event, event.previous), owner


def latest_assessment(
    conn: duckdb.DuckDBPyConnection, kind: str, target_id: str, revision: int
) -> dict[str, Any] | None:
    """The newest assessment payload for a target, or None."""
    row = conn.execute(
        "SELECT payload FROM lab_events WHERE kind = 'assessment' AND item = ? "
        "ORDER BY revision DESC LIMIT 1",
        [f"{kind}:{target_id}:{revision}"],
    ).fetchone()
    return json.loads(row[0]) if row else None


def seal(
    conn: duckdb.DuckDBPyConnection, exam_id: str, outcomes: Mapping[str, float | None]
) -> str:
    """Store held-out outcomes behind the read-once scoring call."""
    exam = _exam(conn, exam_id)
    if exam.ends >= _today():
        raise ReviewError("WINDOW_OPEN: the outcome window has not ended")
    if outcomes.keys() != exam.blocks.keys():
        raise ReviewError("BLOCKS_MISMATCH: outcomes must cover exactly the registered blocks")
    digest = _sha(outcomes)
    try:
        conn.execute(
            "INSERT INTO sealed_outcomes (exam_id, sha256, payload) VALUES (?, ?, ?)",
            [exam_id, digest, json.dumps(outcomes)],
        )
    except duckdb.ConstraintException as exc:
        raise ReviewError("ALREADY_SEALED") from exc
    return digest


def score(
    conn: duckdb.DuckDBPyConnection, exam_id: str, reviewer: str, lesson: str
) -> dict[str, Any]:
    """Read sealed outcomes once, record the resolution and return the evaluation.

    Raises:
        ReviewError: ALREADY_SCORED on any later call (logged, no data), NOT_SEALED, or the
            lab's own refusal. A failure before the resolution is stored leaves no trace.
    """
    exam = _exam(conn, exam_id)
    report: dict[str, Any] | None = None
    conn.begin()
    try:
        done = conn.execute(
            "SELECT count(*) FROM scoring_attempts WHERE exam_id = ?", [exam_id]
        ).fetchone()
        n = done[0] if done else 0
        if n:
            conn.execute(
                "INSERT INTO scoring_attempts (exam_id, attempt_no, result)"
                " VALUES (?, ?, 'refused')",
                [exam_id, n + 1],
            )
        else:
            row = conn.execute(
                "SELECT sha256, payload FROM sealed_outcomes WHERE exam_id = ?", [exam_id]
            ).fetchone()
            if row is None:
                raise ReviewError("NOT_SEALED")
            conn.execute(
                "INSERT INTO scoring_attempts (exam_id, attempt_no, result)"
                " VALUES (?, 1, 'scored')",
                [exam_id],
            )
            resolution = lab.Resolution(
                kind="resolution",
                id=exam_id,
                exam_digest=lab.digest(exam),
                source=row[0],
                reviewer=reviewer,
                outcomes=json.loads(row[1]),
                lesson=lesson,
            )
            report = lab.evaluate(exam, resolution)
            lab.record(conn, resolution)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    if report is None:
        raise ReviewError("ALREADY_SCORED")
    return report


def record_run(conn: duckdb.DuckDBPyConnection, raw: str) -> str:
    """Record one config run, or a later revision of it (for example once resolved)."""
    json.loads(raw, object_pairs_hook=_unique)
    run = ConfigRun.model_validate_json(raw)
    return _append(conn, "config_run", f"{run.packet_sha256}:{run.config}", run, run.previous)


def _latest_runs(conn: duckdb.DuckDBPyConnection) -> dict[str, dict[str, ConfigRun]]:
    rows = conn.execute(
        "SELECT item, revision, payload FROM lab_events WHERE kind = 'config_run' "
        "ORDER BY item, revision"
    ).fetchall()
    latest: dict[str, ConfigRun] = {r[0]: ConfigRun.model_validate_json(r[2]) for r in rows}
    by_packet: dict[str, dict[str, ConfigRun]] = {}
    for run in latest.values():
        by_packet.setdefault(run.packet_sha256, {})[run.config] = run
    return by_packet


def _net(run: ConfigRun) -> int:
    return run.novel_reproducible + run.errors_caught - run.errors_introduced


def compare(
    conn: duckdb.DuckDBPyConnection, seed: str = "compare", resamples: int = 2000
) -> dict[str, Any]:
    """Compare configurations on packets that have all three, ignoring pending runs."""
    by_packet = _latest_runs(conn)
    paired = {p: r for p, r in by_packet.items() if set(r) == set(CONFIGS)}
    out: dict[str, Any] = {
        "packets": len(paired),
        "excluded_packets": len(by_packet) - len(paired),
        "configs": {},
        "differences": {},
    }
    for cfg in CONFIGS:
        runs = [r[cfg] for r in paired.values()]
        resolved = [x for x in runs if x.accepted is not None]
        accepted = [x for x in resolved if x.accepted]
        out["configs"][cfg] = {
            "runs": len(runs),
            "pending": len(runs) - len(resolved),
            "accepted": len(accepted),
            "mean_net": fmean(_net(x) for x in resolved) if resolved else None,
            "usd_per_accepted": sum(x.usd for x in runs) / len(accepted) if accepted else None,
            "minutes_per_accepted": sum(x.minutes for x in runs) / len(accepted)
            if accepted
            else None,
        }
    rng = random.Random(int(hashlib.sha256(seed.encode()).hexdigest(), 16))
    for simple, rich in pairwise(CONFIGS):
        diffs = [
            _net(r[rich]) - _net(r[simple])
            for r in paired.values()
            if r[rich].accepted is not None and r[simple].accepted is not None
        ]
        if len(diffs) < 2:
            out["differences"][f"{rich}-{simple}"] = {"pairs": len(diffs), "no_gain": None}
            continue
        means = sorted(fmean(rng.choices(diffs, k=len(diffs))) for _ in range(resamples))
        low, high = means[int(0.025 * (len(means) - 1))], means[int(0.975 * (len(means) - 1))]
        out["differences"][f"{rich}-{simple}"] = {
            "pairs": len(diffs),
            "mean": fmean(diffs),
            "interval": [low, high],
            "no_gain": low <= 0,
        }
    return out


def find(
    conn: duckdb.DuckDBPyConnection, query: str, kind: str | None = None
) -> list[dict[str, Any]]:
    """Rejected, revised, retired or unemitted work whose text contains the query."""
    q = query.casefold()
    hits: list[dict[str, Any]] = []
    if kind in (None, "hypothesis"):
        rows = conn.execute(
            "SELECT metric_id, rationale, as_of, outcome, reason FROM hypothesis_log "
            "WHERE outcome <> 'emitted' ORDER BY as_of DESC"
        ).fetchall()
        for metric, why, when, outcome, reason in rows:
            text = f"{metric} {why or ''} {reason or ''}"
            if q in text.casefold():
                hits.append(
                    {
                        "kind": "hypothesis",
                        "id": metric,
                        "date": str(when),
                        "state": outcome,
                        "reason": reason or "",
                    }
                )
    if kind in (None, "assessment"):
        rows = conn.execute(
            "SELECT item, payload FROM lab_events WHERE kind = 'assessment' ORDER BY item, revision"
        ).fetchall()
        newest = {item: json.loads(p) for item, p in rows}
        for item, a in newest.items():
            text = f"{a['id']} {' '.join(a['reasons'])}"
            if a["verdict"] in ("reject", "revise") and q in text.casefold():
                hits.append(
                    {
                        "kind": "assessment",
                        "id": item,
                        "date": None,
                        "state": a["verdict"],
                        "reason": "; ".join(a["reasons"]),
                    }
                )
    if kind in (None, "belief"):
        latest: dict[str, lab.Belief] = {}
        for e in lab.history(conn, _today()):
            if isinstance(e, lab.Belief):
                latest[e.id] = e
        for b in latest.values():
            text = f"{b.id} {b.claim} {b.lesson} {b.falsifier}"
            if b.state in ("retired", "disputed") and q in text.casefold():
                hits.append(
                    {
                        "kind": "belief",
                        "id": b.id,
                        "date": str(b.review_on),
                        "state": b.state,
                        "reason": b.lesson,
                    }
                )
    return hits
