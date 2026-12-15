"""Decision records: one immutable ID, four sections, append-only revisions."""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import date, datetime
from typing import TYPE_CHECKING, Any

from padres_analytics.learn.lab import Record, Text
from padres_analytics.study import dependency_graph, protocol

if TYPE_CHECKING:
    import duckdb

logger = logging.getLogger(__name__)

SECTIONS = {
    "cutoff": (
        "owner", "question_id", "cutoff_at", "action_deadline", "resource_constraints",
        "feasible_alternatives", "status_quo", "excluded_candidates", "evidence_ids",
    ),
    "verdict": (
        "independent_assessment", "material_disagreement", "disconfirming_observation",
        "recommendation", "max_price", "expires_at", "reconsider_trigger",
        "frozen_scoring_rule", "due_date",
    ),
    "resolution": (
        "scoring_rule", "outcome_coverage", "observed_results", "baseline_comparison",
        "error_diagnosis", "next_test",
    ),
}  # fmt: skip
FORECAST_KEYS = (
    "source_snapshot_ids", "code_version", "model_version", "seed", "assumptions",
    "projected_roles", "outcome_distribution", "binding_constraints", "sensitivity",
)  # fmt: skip
REASONS = {"transaction", "correction", "role_change", "expired_source"}
LINK_KINDS = {"roster_board", "dossier", "scorecard", "article"}
NEEDS = {"forecast": "cutoff", "verdict": "forecast", "resolution": "verdict"}
STATUS = {"cutoff": "open", "forecast": "forecast", "verdict": "verdict", "resolution": "resolved"}


class DecisionError(ValueError):
    """A write broke a decision-record rule; nothing was written."""


def _sha(value: Any) -> str:
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode()).hexdigest()


def _dt(text: str) -> datetime:
    return datetime.fromisoformat(str(text).replace("Z", "+00:00")).replace(tzinfo=None)


def _blank(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {}


def _need(payload: dict[str, Any], keys: tuple[str, ...], label: str) -> None:
    missing = [k for k in keys if _blank(payload.get(k))]
    if missing:
        raise DecisionError(f"{label} is missing {missing}")


def decision_id(question_id: str, action_deadline: str) -> str:
    """Stable ID from the question and the action deadline."""
    return _sha([question_id, str(action_deadline)])[:16]


def latest(conn: duckdb.DuckDBPyConnection, did: str) -> dict[str, Any] | None:
    """Newest revision of a decision as a dict, or None."""
    cur = conn.execute(
        "SELECT * FROM lab_decisions WHERE decision_id = ? ORDER BY revision DESC LIMIT 1", [did]
    )
    row = cur.fetchone()
    if row is None:
        return None
    return dict(zip([d[0] for d in cur.description], row, strict=True))


def _evidence_shas(conn: duckdb.DuckDBPyConnection) -> dict[str, str]:
    rows = conn.execute(
        "SELECT evidence_id, arg_max(sha256, first_registered) FROM evidence_manifest "
        "GROUP BY evidence_id"
    ).fetchall()
    return dict(rows)


def _append(
    conn: duckdb.DuckDBPyConnection,
    did: str,
    cur: dict[str, Any] | None,
    qid: str,
    changes: dict[str, Any],
    status: str,
    reason: str | None,
    detail: str | None,
    input_sha: str | None,
    now: datetime,
) -> int:
    row = {k: (cur or {}).get(k) for k in ("cutoff", "forecast", "verdict", "resolution")}
    row["evidence_shas"] = (cur or {}).get("evidence_shas")
    row.update(changes)
    revision = (cur["revision"] if cur else 0) + 1
    prev = cur["digest"] if cur else None
    digest = _sha([did, revision, prev, row, status, reason, detail])
    conn.execute(
        "INSERT INTO lab_decisions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [did, revision, prev, digest, status, reason, detail, qid, row["cutoff"],
         row["forecast"], row["verdict"], row["resolution"], row["evidence_shas"],
         input_sha, now],
    )  # fmt: skip
    return revision


def open_decision(
    conn: duckdb.DuckDBPyConnection, cutoff: dict[str, Any], now: datetime | None = None
) -> dict[str, Any]:
    """Write revision 1 from a cutoff section; return ``{decision_id, revision, duplicate}``.

    Raises:
        DecisionError: A required key is missing, the question is unknown, the status quo
            is not an alternative, or evidence is unregistered or known after the cutoff.
    """
    now = now or datetime.now()
    _need(cutoff, SECTIONS["cutoff"], "cutoff")
    qid = cutoff["question_id"]
    if conn.execute("SELECT 1 FROM lab_questions WHERE question_id = ?", [qid]).fetchone() is None:
        raise DecisionError(f"unknown question {qid}")
    alts = cutoff["feasible_alternatives"]
    if len(alts) < 2 or len(set(alts)) != len(alts) or cutoff["status_quo"] not in alts:
        raise DecisionError("need at least two distinct alternatives including the status quo")
    if any(_blank(e.get("reason")) or _blank(e.get("id")) for e in cutoff["excluded_candidates"]):
        raise DecisionError("every excluded candidate needs an id and a reason")
    shas = _evidence_shas(conn)
    known = {
        r[0]: r[1]
        for r in conn.execute("SELECT evidence_id, known_at FROM evidence_manifest").fetchall()
    }
    for eid in cutoff["evidence_ids"]:
        if eid not in shas:
            raise DecisionError(f"evidence {eid} is not in the manifest")
        if _dt(known[eid]) > _dt(cutoff["cutoff_at"]):
            raise DecisionError(f"evidence {eid} was known after the cutoff")
    did = decision_id(qid, cutoff["action_deadline"])
    used = {e: shas[e] for e in cutoff["evidence_ids"]}
    input_sha = _sha([cutoff, used])
    cur = latest(conn, did)
    if cur is not None:
        return {"decision_id": did, "revision": cur["revision"], "duplicate": True}
    _append(conn, did, None, qid, {"cutoff": json.dumps(cutoff, sort_keys=True),
            "evidence_shas": json.dumps(used, sort_keys=True)}, "open", None, None,
            input_sha, now)  # fmt: skip
    logger.info("decision %s opened", did)
    return {"decision_id": did, "revision": 1, "duplicate": False}


def add_section(
    conn: duckdb.DuckDBPyConnection,
    did: str,
    section: str,
    payload: dict[str, Any],
    now: datetime | None = None,
) -> dict[str, Any]:
    """Append a forecast, verdict or resolution; return ``{revision, duplicate}``.

    Raises:
        DecisionError: Unknown decision or section, a missing prerequisite or key, a
            forecast that skips an alternative, or a resolution that breaks the frozen rule.
    """
    now = now or datetime.now()
    cur = latest(conn, did)
    if cur is None:
        raise DecisionError(f"no decision {did}")
    if section not in NEEDS:
        raise DecisionError(f"section must be one of {sorted(NEEDS)}")
    if cur[NEEDS[section]] is None:
        raise DecisionError(f"{section} needs a {NEEDS[section]} first")
    cutoff = json.loads(cur["cutoff"])
    if section == "forecast":
        missing = [a for a in cutoff["feasible_alternatives"] if a not in payload]
        if missing:
            raise DecisionError(f"forecast skips alternatives {missing}")
        for alt in cutoff["feasible_alternatives"]:
            _need(payload[alt], FORECAST_KEYS, f"forecast for {alt}")
    else:
        _need(payload, SECTIONS[section], section)
    if section == "verdict" and payload["recommendation"] not in (
        *cutoff["feasible_alternatives"],
        "abstain",
    ):
        raise DecisionError("recommendation must be an alternative or abstain")
    if section == "resolution":
        verdict = json.loads(cur["verdict"])
        if payload["scoring_rule"] != verdict["frozen_scoring_rule"]:
            raise DecisionError("scoring_rule differs from the rule frozen in the verdict")
        if now.date() < date.fromisoformat(str(verdict["due_date"])[:10]):
            raise DecisionError("resolution is before the verdict's due date")
    stored = json.loads(cur["evidence_shas"] or "{}")
    now_shas = _evidence_shas(conn)
    fresh = {e: now_shas.get(e, "") for e in stored}
    text = json.dumps(payload, sort_keys=True)
    if cur[section] == text and fresh == stored:
        return {"revision": cur["revision"], "duplicate": True}
    if section == "resolution" and cur["status"] == "resolved":
        raise DecisionError("already resolved")
    changes: dict[str, Any] = {section: text, "evidence_shas": json.dumps(fresh, sort_keys=True)}
    if section == "forecast":
        changes["verdict"] = None
    input_sha = _sha([section, payload, fresh])
    rev = _append(
        conn, did, cur, cur["question_id"], changes, STATUS[section], None, None, input_sha, now
    )
    return {"revision": rev, "duplicate": False}


def invalidate(
    conn: duckdb.DuckDBPyConnection,
    did: str,
    reason: str,
    detail: str,
    now: datetime | None = None,
) -> int:
    """Append an invalidated row; earlier rows, including the original verdict, stay."""
    cur = latest(conn, did)
    if cur is None:
        raise DecisionError(f"no decision {did}")
    if reason not in REASONS:
        raise DecisionError(f"reason must be one of {sorted(REASONS)}")
    if not detail.strip():
        raise DecisionError("invalidation needs a detail")
    if cur["status"] == "resolved":
        raise DecisionError("a resolved decision is not invalidated")
    return _append(conn, did, cur, cur["question_id"], {}, "invalidated", reason, detail,
                   cur["input_sha256"], now or datetime.now())  # fmt: skip


def link(
    conn: duckdb.DuckDBPyConnection,
    did: str,
    kind: str,
    ref: str,
    now: datetime | None = None,
) -> None:
    """Record where a decision ID appears."""
    if latest(conn, did) is None:
        raise DecisionError(f"no decision {did}")
    if kind not in LINK_KINDS:
        raise DecisionError(f"kind must be one of {sorted(LINK_KINDS)}")
    if not ref.strip():
        raise DecisionError("empty ref")
    if (
        kind == "dossier"
        and conn.execute("SELECT 1 FROM study_dossiers WHERE study_id = ?", [ref]).fetchone()
        is None
    ):
        raise DecisionError(f"unknown study {ref}")
    conn.execute(
        "INSERT OR IGNORE INTO lab_decision_links VALUES (?, ?, ?, ?)",
        [did, kind, ref, now or datetime.now()],
    )


class Edge(Record):
    """One decision needing another."""

    node: Text
    needs: Text


def depend(conn: duckdb.DuckDBPyConnection, did: str, needs: str) -> None:
    """Record that `did` rests on decision `needs`. Unknown IDs and cycles are refused."""
    if latest(conn, did) is None or latest(conn, needs) is None:
        raise DecisionError("both decisions must exist")
    g = dependency_graph.load(conn)
    g.needs.setdefault(did, set())
    g.needs.setdefault(needs, set())
    try:
        g.link(did, needs)
    except dependency_graph.GraphError as exc:
        raise DecisionError(str(exc)) from exc
    protocol.store(conn, "dependency", f"{did}->{needs}", 1, Edge(node=did, needs=needs))


def show(conn: duckdb.DuckDBPyConnection, did: str) -> list[dict[str, Any]]:
    """Every revision of a decision, oldest first, without the section payloads."""
    cur = conn.execute(
        "SELECT revision, status, reason, detail, previous_digest, digest, recorded_at "
        "FROM lab_decisions WHERE decision_id = ? ORDER BY revision",
        [did],
    )
    names = [d[0] for d in cur.description]
    return [dict(zip(names, r, strict=True)) for r in cur.fetchall()]


def check(conn: duckdb.DuckDBPyConnection, now: datetime | None = None) -> list[dict[str, Any]]:
    """List unresolved decisions whose verdict expired or whose evidence was corrected."""
    now = now or datetime.now()
    shas = _evidence_shas(conn)
    out = []
    ids = [r[0] for r in conn.execute("SELECT DISTINCT decision_id FROM lab_decisions").fetchall()]
    bad: set[str] = set()
    for did in sorted(ids):
        cur = latest(conn, did)
        if cur is None or cur["status"] == "resolved":
            continue
        reasons = []
        if cur["verdict"] and now >= _dt(json.loads(cur["verdict"])["expires_at"]):
            reasons.append("EXPIRED")
        for eid, sha in json.loads(cur["evidence_shas"] or "{}").items():
            if shas.get(eid) != sha:
                reasons.append(f"EVIDENCE_CORRECTED/{eid}")
        if reasons or cur["status"] == "invalidated":
            bad.add(did)
        if reasons:
            out.append({"decision_id": did, "status": cur["status"], "reasons": sorted(reasons)})
    g = dependency_graph.load(conn)
    for did in sorted(ids):
        cur = latest(conn, did)
        if cur is None or cur["status"] == "resolved":
            continue
        gone = {n for n in g.needs.get(did, set()) if n in bad or _down(g, n, bad)}
        if gone:
            extra = [f"DEPENDENCY_STALE/{n}" for n in sorted(gone)]
            row = next((o for o in out if o["decision_id"] == did), None)
            if row:
                row["reasons"] = sorted({*row["reasons"], *extra})
            else:
                out.append({"decision_id": did, "status": cur["status"], "reasons": extra})
    return out


def _down(g: dependency_graph.Graph, node: str, bad: set[str]) -> bool:
    return any(g._reaches(node, b) for b in bad)
