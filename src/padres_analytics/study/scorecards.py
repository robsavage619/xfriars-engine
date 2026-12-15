"""The three scorecards and the frozen production-change protocol."""

from __future__ import annotations

import csv
import hashlib
import json
import logging
from datetime import date, datetime
from itertools import pairwise
from typing import TYPE_CHECKING, Any

import numpy as np

from padres_analytics.study.paired_score import effect_curve

if TYPE_CHECKING:
    from pathlib import Path

    import duckdb

logger = logging.getLogger(__name__)

SEED = 20261214
REPS = 2000
MIN_PROSPECTIVE = 30
ARMS = ("engine", "engine_researcher", "full_team")
KINDS = ("published_item", "assignable_question", "original_report", "correction",
         "understanding_check")  # fmt: skip
GATES = ("replication", "editor_review", "input_valid")
CHANGE_FIELDS = (
    "incumbent", "candidate", "input_snapshot", "horizon", "min_improvement",
    "max_subgroup_degradation", "calibration_limit", "nominal_coverage", "rollback_rule",
    "set_id",
)  # fmt: skip

_F = float
_B = lambda s: {"true": True, "false": False}[s.strip().lower()]  # noqa: E731
TABLES: dict[str, tuple[str, dict[str, Any], tuple[str, ...]]] = {
    "scored": (
        "lab_scored",
        {"set_id": str, "method": str, "subject": str, "as_of": date.fromisoformat,
         "grp": str, "predicted": _F, "lo": _F, "hi": _F, "observed": _F},
        ("set_id", "method", "subject", "as_of", "predicted", "observed"),
    ),
    "agent_runs": (
        "lab_agent_runs",
        {"run_id": str, "arm": str, "packet_id": str, "accepted": _B, "novel_findings": int,
         "errors_introduced": int, "errors_caught": int, "decisions_changed": int,
         "elapsed_s": _F, "cost_usd": _F, "blind": _B},
        ("run_id", "arm", "packet_id", "accepted", "novel_findings", "errors_introduced",
         "errors_caught", "decisions_changed", "elapsed_s", "cost_usd", "blind"),
    ),
    "journalism": (
        "lab_journalism",
        {"item_id": str, "kind": str, "ref": str, "passed": _B},
        ("item_id", "kind"),
    ),
}  # fmt: skip


class ScorecardError(ValueError):
    """An import or freeze broke a rule; nothing was written."""


def load_csv(
    conn: duckdb.DuckDBPyConnection, table: str, path: Path, now: datetime | None = None
) -> int:
    """Insert every row of a CSV or none, naming bad line numbers; return the row count."""
    if table not in TABLES:
        raise ScorecardError(f"table must be one of {sorted(TABLES)}")
    name, convert, required = TABLES[table]
    now = now or datetime.now()
    with path.open(newline="") as f:
        reader = csv.DictReader(f)
        extra = set(reader.fieldnames or []) - set(convert)
        if extra or not set(required) <= set(reader.fieldnames or []):
            raise ScorecardError(f"columns must include {list(required)} and only {list(convert)}")
        rows, bad = [], []
        for n, rec in enumerate(reader, 2):
            try:
                row = {k: (convert[k](v) if v.strip() else None) for k, v in rec.items()}
                if any(row.get(k) is None for k in required):
                    raise ValueError("missing required value")
                if table == "agent_runs" and row["arm"] not in ARMS:
                    raise ValueError(f"arm must be one of {ARMS}")
                if table == "journalism" and row["kind"] not in KINDS:
                    raise ValueError(f"kind must be one of {KINDS}")
                if table == "scored" and (row.get("lo") is None) != (row.get("hi") is None):
                    raise ValueError("lo and hi go together")
                rows.append(row)
            except (ValueError, KeyError) as exc:
                bad.append(f"line {n}: {exc}")
    if bad:
        raise ScorecardError("; ".join(bad))
    for r in rows:
        cols = [*r, "recorded_at"]
        conn.execute(
            f"INSERT INTO {name} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
            [*r.values(), now],
        )
    return len(rows)


def _rows(
    conn: duckdb.DuckDBPyConnection, set_id: str, method: str
) -> dict[tuple[str, date], dict[str, Any]]:
    cur = conn.execute(
        "SELECT subject, as_of, grp, predicted, lo, hi, observed FROM lab_scored "
        "WHERE set_id = ? AND method = ?",
        [set_id, method],
    )
    return {
        (s, a): {"grp": g, "err": abs(p - o), "signed": p - o, "lo": lo, "hi": hi, "obs": o}
        for s, a, g, p, lo, hi, o in cur.fetchall()
    }


def _boot(subjects: list[str], diffs: list[float]) -> dict[str, Any]:
    arr = np.array(diffs, dtype=float)
    uniq, inv = np.unique(np.array(subjects), return_inverse=True)
    sums = np.bincount(inv, weights=arr, minlength=len(uniq))
    cnts = np.bincount(inv, minlength=len(uniq)).astype(float)
    idx = np.random.default_rng(SEED).integers(0, len(uniq), size=(REPS, len(uniq)))
    boots = sums[idx].sum(axis=1) / cnts[idx].sum(axis=1)
    lo, hi = np.quantile(boots, [0.025, 0.975])
    return {"n": len(arr), "subjects": len(uniq), "mean": float(arr.mean()),
            "ci95": [float(lo), float(hi)]}  # fmt: skip


def _pair(base: dict, meth: dict, keys: list | None = None) -> dict[str, Any]:
    keys = sorted(set(base) & set(meth)) if keys is None else keys
    out = _boot([k[0] for k in keys], [base[k]["err"] - meth[k]["err"] for k in keys]) if keys \
        else {"n": 0}  # fmt: skip
    out["dropped_base"] = len(base) - len(keys)
    out["dropped_method"] = len(meth) - len(keys)
    return out


def _coverage(rows: dict) -> float | None:
    have = [r for r in rows.values() if r["lo"] is not None]
    if not have:
        return None
    return sum(r["lo"] <= r["obs"] <= r["hi"] for r in have) / len(have)


def baseball(conn: duckdb.DuckDBPyConnection, set_id: str, baseline: str) -> dict[str, Any]:
    """Per-method error, bias, coverage and a paired comparison with the baseline.

    A positive paired mean means the method's absolute error is smaller than the baseline's.
    """
    methods = [
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT method FROM lab_scored WHERE set_id = ? ORDER BY method", [set_id]
        ).fetchall()
    ]
    if baseline not in methods:
        raise ScorecardError(f"baseline {baseline} has no rows in {set_id}")
    base = _rows(conn, set_id, baseline)
    out: dict[str, Any] = {"set_id": set_id, "baseline": baseline, "methods": {}}
    for m in methods:
        rows = _rows(conn, set_id, m)
        card: dict[str, Any] = {
            "n": len(rows),
            "mae": float(np.mean([r["err"] for r in rows.values()])),
            "bias": float(np.mean([r["signed"] for r in rows.values()])),
            "coverage": _coverage(rows),
        }
        if m != baseline:
            card["vs_baseline"] = _pair(base, rows)
        out["methods"][m] = card
    return out


def agents(conn: duckdb.DuckDBPyConnection, min_runs: int = 10) -> dict[str, Any]:
    """Per-arm totals, cost per accepted investigation, and the retire flag."""
    out: dict[str, Any] = {"arms": {}}
    prev: float | None = None
    ref_packets: set[str] | None = None
    for arm in ARMS:
        r = conn.execute(
            "SELECT COUNT(*), SUM(accepted::INT), SUM(cost_usd), SUM(elapsed_s), "
            "SUM((NOT blind)::INT), "
            "SUM(CASE WHEN blind THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN blind THEN novel_findings + errors_caught - errors_introduced "
            "ELSE 0 END), SUM(decisions_changed) FROM lab_agent_runs WHERE arm = ?",
            [arm],
        ).fetchone()
        runs, acc, cost, secs, unblind, blind_n, net, changed = (v or 0 for v in (r or ()))
        per_run = net / blind_n if blind_n else None
        card: dict[str, Any] = {
            "runs": runs, "accepted": acc, "cost_usd": cost, "elapsed_s": secs,
            "unblind_excluded": unblind, "decisions_changed": changed,
            "cost_per_accepted": cost / acc if acc else None, "net_value_per_run": per_run,
        }  # fmt: skip
        packets = {
            r[0] for r in conn.execute(
                "SELECT DISTINCT packet_id FROM lab_agent_runs WHERE arm = ? AND blind", [arm]
            ).fetchall()
        }  # fmt: skip
        if blind_n < min_runs:
            card["flag"] = "insufficient"
        elif ref_packets is not None and packets != ref_packets:
            card["flag"] = "packets_differ"
        elif prev is not None and per_run is not None and per_run <= prev:
            card["flag"] = "no_gain"
        else:
            card["flag"] = "ok"
        if per_run is not None and blind_n >= min_runs:
            prev = per_run
            if ref_packets is None:
                ref_packets = packets
        out["arms"][arm] = card
    return out


def journalism(conn: duckdb.DuckDBPyConnection) -> dict[str, Any]:
    """Counts per kind, corrections per published item, and the understanding pass rate."""
    counts = dict.fromkeys(KINDS, 0)
    counts.update(
        conn.execute("SELECT kind, COUNT(*) FROM lab_journalism GROUP BY kind").fetchall()
    )
    checks = conn.execute(
        "SELECT COUNT(*), SUM(passed::INT) FROM lab_journalism "
        "WHERE kind = 'understanding_check' AND passed IS NOT NULL"
    ).fetchone()
    n, ok = (checks or (0, 0))[0], (checks or (0, 0))[1] or 0
    pub = counts["published_item"]
    return {
        "counts": counts,
        "corrections_per_published": counts["correction"] / pub if pub else None,
        "understanding_pass_rate": ok / n if n else None,
    }


def _sha(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _change(conn: duckdb.DuckDBPyConnection, cid: str, revision: int | None = None) -> dict | None:
    sql = "SELECT * FROM lab_changes WHERE change_id = ?"
    args: list[Any] = [cid]
    if revision is not None:
        sql, args = sql + " AND revision = ?", [cid, revision]
    cur = conn.execute(sql + " ORDER BY revision DESC LIMIT 1", args)
    row = cur.fetchone()
    return dict(zip([d[0] for d in cur.description], row, strict=True)) if row else None


MATERIAL = (
    "min_improvement", "max_subgroup_degradation", "calibration_limit", "nominal_coverage",
    "set_id",
)  # fmt: skip


def _prospective_since(conn: duckdb.DuckDBPyConnection, cid: str, revision: int) -> date:
    """First day whose rows are prospective for a revision.

    A revision that changes what is tested (a threshold, a limit, the declared coverage or
    the data set) restarts the prospective window at its own freeze. A wording-only revision
    keeps the earlier window. Revision 1 always opens one.
    """
    rows = conn.execute(
        f"SELECT revision, frozen_at, {', '.join(MATERIAL)} FROM lab_changes "
        "WHERE change_id = ? AND revision <= ? ORDER BY revision",
        [cid, revision],
    ).fetchall()
    start = rows[0][1]
    for prev, cur in pairwise(rows):
        if prev[2:] != cur[2:]:
            start = cur[1]
    return start.date()


def freeze_change(
    conn: duckdb.DuckDBPyConnection,
    fields: dict[str, Any],
    reason: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Freeze a production change; a changed threshold is a new revision needing a reason."""
    now = now or datetime.now()
    missing = [k for k in CHANGE_FIELDS if fields.get(k) is None or fields.get(k) == ""]
    if missing:
        raise ScorecardError(f"missing {missing}")
    cid = _sha([fields[k] for k in ("incumbent", "candidate", "input_snapshot", "horizon")])[:16]
    cur = _change(conn, cid)
    if cur and all(cur[k] == fields[k] for k in CHANGE_FIELDS):
        return {"change_id": cid, "revision": cur["revision"], "duplicate": True}
    if cur and not (reason or "").strip():
        raise ScorecardError("a changed frozen field is a new revision and needs a reason")
    rev = (cur["revision"] if cur else 0) + 1
    vals = [fields[k] for k in CHANGE_FIELDS]
    conn.execute(
        "INSERT INTO lab_changes (change_id, revision, reason, incumbent, candidate, "
        "input_snapshot, horizon, min_improvement, max_subgroup_degradation, "
        "calibration_limit, nominal_coverage, rollback_rule, set_id, frozen_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [cid, rev, reason, *vals, now],
    )
    return {"change_id": cid, "revision": rev, "duplicate": False}


def record_gate(
    conn: duckdb.DuckDBPyConnection,
    cid: str,
    gate: str,
    ok: bool,
    evidence: str,
    now: datetime | None = None,
) -> None:
    """Record a replication, editor_review or input_valid gate with its evidence."""
    if _change(conn, cid) is None:
        raise ScorecardError(f"no change {cid}")
    if gate not in GATES:
        raise ScorecardError(f"gate must be one of {GATES}")
    if not evidence.strip():
        raise ScorecardError("a gate needs evidence")
    conn.execute(
        "INSERT INTO lab_change_gates VALUES (?, ?, ?, ?, ?)",
        [cid, gate, ok, evidence, now or datetime.now()],
    )


def _curve(p: dict[str, Any]) -> dict[str, Any]:
    """Prospective gain against 0, .5, 1 and 2 wOBA points; no winner, no approved threshold."""
    ci = p.get("ci95")
    if not p.get("n") or ci is None:
        return effect_curve(None, None)
    return effect_curve(p["mean"] * 1000, (ci[0] * 1000, ci[1] * 1000))


def evaluate(
    conn: duckdb.DuckDBPyConnection, cid: str, revision: int | None = None
) -> dict[str, Any]:
    """Return hold, revert or promote_eligible with every failed criterion named."""
    ch = _change(conn, cid, revision)
    if ch is None:
        raise ScorecardError(f"no change {cid}")
    split = _prospective_since(conn, cid, ch["revision"])
    inc, cand = (
        _rows(conn, ch["set_id"], ch["incumbent"]),
        _rows(conn, ch["set_id"], ch["candidate"]),
    )
    keys = sorted(set(inc) & set(cand))
    pro = [k for k in keys if k[1] >= split]
    reh = [k for k in keys if k[1] < split]
    gates = {
        g: ok
        for g, ok in conn.execute(
            "SELECT gate, arg_max(ok, recorded_at) FROM lab_change_gates "
            "WHERE change_id = ? AND recorded_at >= ? GROUP BY gate",
            [cid, ch["frozen_at"]],
        ).fetchall()
    }
    out: dict[str, Any] = {
        "change_id": cid, "revision": ch["revision"], "gates": gates, "authority": "scorecards",
        "effect_curve": _curve(_pair(inc, cand, pro)),
        "rehearsal": _pair(inc, cand, reh), "prospective": _pair(inc, cand, pro),
    }  # fmt: skip
    if gates.get("input_valid") is False:
        return {**out, "verdict": "revert", "failed": ["input_valid"],
                "rollback_rule": ch["rollback_rule"]}  # fmt: skip
    failed = []
    p = out["prospective"]
    if len(pro) < MIN_PROSPECTIVE:
        failed.append(f"prospective_sample {len(pro)} < {MIN_PROSPECTIVE}")
    elif p["ci95"][0] < ch["min_improvement"]:
        failed.append(f"improvement_ci_low {p['ci95'][0]:.4g} < {ch['min_improvement']}")
    if only := sorted(set(inc) ^ set(cand)):
        failed.append(f"cohort_mismatch {len(only)} keys appear in only one arm")
    mismatch = [k for k in keys if inc[k]["obs"] != cand[k]["obs"]]
    if mismatch:
        failed.append(f"observed_mismatch {len(mismatch)} of {len(keys)} keys")
    if pro and any(inc[k]["grp"] is None or cand[k]["grp"] is None for k in pro):
        failed.append("subgroup_missing: prospective rows without a group label")
    elif pro and any(inc[k]["grp"] != cand[k]["grp"] for k in pro):
        failed.append("subgroup_mismatch: the two arms label a row with different groups")
    bad = {}
    for g in {inc[k]["grp"] for k in pro if inc[k]["grp"] is not None}:
        ks = [k for k in pro if inc[k]["grp"] == g]
        worse = float(np.mean([cand[k]["err"] - inc[k]["err"] for k in ks]))
        if worse > ch["max_subgroup_degradation"]:
            bad[g] = round(worse, 6)
    if bad:
        failed.append(f"subgroup_degradation {bad}")
    cov = _coverage({k: cand[k] for k in pro})
    out["coverage"] = cov
    if ch["nominal_coverage"] == 0:
        out["calibration"] = "not_declared"
    elif cov is None:
        failed.append("calibration_missing: no prediction intervals on prospective rows")
    elif pro and any(cand[k]["lo"] is None for k in pro):
        failed.append("interval_coverage: declared intervals are missing on some prospective rows")
    elif abs(cov - ch["nominal_coverage"]) > ch["calibration_limit"]:
        failed.append(f"calibration coverage {cov:.3f} vs nominal {ch['nominal_coverage']}")
    for g in GATES:
        if gates.get(g) is not True:
            failed.append(f"gate_{g}")
    return {**out, "verdict": "hold" if failed else "promote_eligible", "failed": failed}
