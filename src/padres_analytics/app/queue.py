"""The lead queue: one ranked list for the Desk and Triage.

Reads ``stat_candidates`` and shows why each lead sits where it does. It invents
no score. Surprise and relevance come from ``detect.interest``; reliability is
the learned detector multiplier. The learned editorial prior only reorders, and
the top slots are reserved for the best raw interest so unproven work still
surfaces (the same floor the scanner keeps).
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from padres_analytics.detect.interest import BORING_CUTOFF, claim_key, score_candidate
from padres_analytics.learn.apply import latest_reliability, latest_stats
from padres_analytics.learn.features import _star_ids, candidate_features
from padres_analytics.learn.priors import combine

if TYPE_CHECKING:
    import duckdb

EXPLORATION_SLOTS = 2


def _loads(raw: Any) -> Any:
    return json.loads(raw) if isinstance(raw, str) else raw


def sources_for(provenance: Any, as_of: Any) -> dict[str, Any]:
    """Data sources and through date behind a candidate's numbers.

    An empty ``sources`` list means the candidate names no table, which the
    approval gate treats as unsourced.
    """
    rows = _loads(provenance) or []
    rows = [p for p in rows if isinstance(p, dict)] if isinstance(rows, list) else []
    tables = sorted({str(p["source_table"]) for p in rows if p.get("source_table")})
    dates = [str(p["as_of"]) for p in rows if p.get("as_of")]
    return {"sources": tables, "through": max(dates) if dates else (str(as_of) if as_of else None)}


def ship_rate(conn: duckdb.DuckDBPyConnection) -> dict[str, Any]:
    """Share of surfaced leads that were shipped (a posted draft exists).

    Surfaced means a candidate that reached Rob: still new, rejected, or drafted.
    Superseded candidates were replaced by the engine before anyone saw them.
    """
    row = conn.execute(
        """
        SELECT COUNT(*),
               COUNT(*) FILTER (WHERE EXISTS (
                   SELECT 1 FROM tweet_drafts d
                   WHERE d.candidate_id = c.candidate_id AND d.status = 'posted'))
        FROM stat_candidates c
        WHERE c.status != 'superseded'
        """
    ).fetchone()
    queued, shipped = (int(row[0]), int(row[1])) if row else (0, 0)
    return {"queued": queued, "shipped": shipped, "rate": shipped / queued if queued else None}


def _settled_claims(conn: duckdb.DuckDBPyConnection) -> set[tuple[str, str, str]]:
    """Claim keys already rejected or shipped, so a re-detected claim stays out."""
    rows = conn.execute(
        """
        SELECT c.detector, c.facts_json FROM stat_candidates c
        WHERE c.status = 'rejected'
           OR EXISTS (SELECT 1 FROM tweet_drafts d WHERE d.candidate_id = c.candidate_id
                      AND d.status IN ('approved', 'posted', 'rejected'))
        """
    ).fetchall()
    return {claim_key(det, _loads(facts)) for det, facts in rows}


def ranked_queue(conn: duckdb.DuckDBPyConnection, *, limit: int = 100) -> dict[str, Any]:
    """Rank open candidates and attach the scores that explain the order.

    Returns:
        ``leads`` best first, each with ``scores`` (surprise, relevance,
        reliability), plus counts for what was held back and the ship rate.
    """
    from padres_analytics.daily import _readable_subject

    rows = conn.execute(
        """
        SELECT sc.candidate_id, sc.detector, sc.subject, CAST(sc.as_of AS VARCHAR),
               sc.novelty_score, sc.status, sc.facts_json, sc.provenance_json,
               sc.claim_scope, sc.coverage_window, sc.payload_kind,
               EXISTS(SELECT 1 FROM tweet_drafts td WHERE td.candidate_id = sc.candidate_id)
        FROM stat_candidates sc
        WHERE sc.status = 'new'
        """
    ).fetchall()

    settled = _settled_claims(conn)
    stats = latest_stats(conn)
    reliability = latest_reliability(conn)
    stars = _star_ids(conn) if stats else frozenset()

    best: dict[tuple[str, str, str], dict[str, Any]] = {}
    n_settled = n_repeats = 0
    for r in rows:
        facts = _loads(r[6])
        key = claim_key(r[1], facts)
        if key in settled:
            n_settled += 1
            continue
        interest = score_candidate(r[1], facts)
        feats = candidate_features(r[1], facts, _loads(r[7]), interest.score, stars)
        editorial = combine(stats, feats) if stats else 1.0
        rel = reliability.get(r[1], 1.0)
        item = {
            "candidate_id": r[0],
            "detector": r[1],
            "subject": _readable_subject(conn, r[2], facts) or r[2],
            "as_of": r[3],
            "novelty_score": round(r[4], 3),
            "status": r[5],
            "facts": facts,
            "claim_scope": r[8],
            "coverage_window": r[9],
            "payload_kind": r[10],
            "has_draft": bool(r[11]),
            "scores": {
                "surprise": interest.components.get("surprise", 0.0),
                # ponytail: relevance is stakes/occasion from the interest model;
                # the fan-taste rubric is unvalidated and stays in prompts.
                "relevance": max(
                    interest.components.get("stakes", 0.0),
                    interest.components.get("occasion", 0.0),
                ),
                "reliability": round(rel, 3),
                "interest": round(interest.score, 3),
                "editorial_prior": round(editorial, 3),
                "verdict": interest.verdict,
                "scored": interest.scored,
                "flags": interest.flags,
            },
            "_rank": interest.score * editorial * rel,
        }
        if key in best:
            n_repeats += 1
            if item["_rank"] <= best[key]["_rank"]:
                continue
        best[key] = item

    # An unscored claim means "could not judge", never "boring": keep it visible.
    eligible = [
        i for i in best.values() if i["scores"]["verdict"] != "boring" or not i["scores"]["scored"]
    ]
    held = len(best) - len(eligible)
    eligible.sort(key=lambda i: i["_rank"], reverse=True)
    if stats:
        floor = sorted(eligible, key=lambda i: i["scores"]["interest"], reverse=True)
        floor = floor[:EXPLORATION_SLOTS]
        ids = {i["candidate_id"] for i in floor}
        eligible = floor + [i for i in eligible if i["candidate_id"] not in ids]
    for pos, item in enumerate(eligible, 1):
        item["rank"] = pos
        del item["_rank"]
    return {
        "leads": eligible[:limit],
        "settled_held_out": n_settled,
        "repeats_collapsed": n_repeats,
        "boring_held_back": held,
        "ship_rate": ship_rate(conn),
        "boring_cutoff": BORING_CUTOFF,
    }
