"""Question intake, append-only revisions and the deterministic scheduling queue."""

from __future__ import annotations

import hashlib
import logging
import re
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from padres_analytics.study import concepts

if TYPE_CHECKING:
    import duckdb

logger = logging.getLogger(__name__)

IDENTITY = ("decision", "intervention", "comparison", "population", "outcome", "horizon")
REQUIRED = (*IDENTITY, "disconfirming_result", "simpler_explanation", "decision_changing_fact")
OPTIONAL = (
    "prior_belief", "competing_explanation", "cohort", "as_of", "evidence_ids", "code_revision",
    "forecast", "observed_outcome", "uncertainty", "verdict", "lesson", "owner",
    "revisit_trigger", "supersedes", "registered_design", "blocked_reason", "kind",
    "decision_by", "expires_on", "revisit_on", "est_cost", "est_days", "reversal_plausible",
    "is_long", "prohibited_source", "player_ids", "club_ids", "mechanisms",
    "effect_bar",
)  # fmt: skip
MOVES = {
    "proposed": {"exploratory", "retired"},
    "exploratory": {"registered", "blocked", "retired"},
    "registered": {"supported", "inconclusive", "blocked", "disputed", "retired"},
    "blocked": {"registered", "retired"},
    "disputed": {"registered", "retired"},
    "inconclusive": {"registered", "retired"},
    "supported": {"disputed", "retired"},
    "retired": {"exploratory"},
}
CLOSED = {"supported", "inconclusive", "retired"}
SCHEDULABLE = {"exploratory", "registered"}
IMMINENT = timedelta(hours=72)
PRIOR_SHOWN = ("question_id", "state", "relation", "look_spent", "verdict", "lesson")
CLOSE = 0.6  # share of a question's ideas found in another before the two are compared


class QuestionError(ValueError):
    """A proposal or revision broke an intake rule; nothing was written."""


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", str(text).strip().lower())


def question_id(fields: dict[str, Any]) -> str:
    """Stable ID from the six identity fields, ignoring case and spacing."""
    blob = "\x1f".join(_norm(fields.get(k) or "") for k in IDENTITY)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def _columns(conn: duckdb.DuckDBPyConnection) -> list[str]:
    cur = conn.execute("SELECT * FROM lab_questions LIMIT 0")
    return [d[0] for d in cur.description]


def _insert(conn: duckdb.DuckDBPyConnection, row: dict[str, Any]) -> None:
    cols = _columns(conn)
    conn.execute(
        f"INSERT INTO lab_questions ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
        [row.get(c) for c in cols],
    )


def latest(conn: duckdb.DuckDBPyConnection, qid: str) -> dict[str, Any] | None:
    """Newest revision of a question as a dict, or None."""
    cur = conn.execute(
        "SELECT * FROM lab_questions WHERE question_id = ? ORDER BY revision DESC LIMIT 1", [qid]
    )
    row = cur.fetchone()
    if row is None:
        return None
    return dict(zip([d[0] for d in cur.description], row, strict=True))


def prior_evidence(conn: duckdb.DuckDBPyConnection, fields: dict[str, Any]) -> list[dict[str, Any]]:
    """Questions on file that ask the same or nearly the same thing, nearest first.

    ``relation`` is ``same`` (nothing differs), ``another_look`` (only the seasons or a
    threshold do) or ``neighbor``. ``adds_nothing`` marks a question whose every idea the
    earlier one already holds, whatever its wording. Read from the text each time, so rows
    written before this existed are covered.
    """
    out = []
    for q in _newest(conn):
        close = concepts.closeness(fields, q)
        if close < CLOSE or q["question_id"] == fields.get("question_id"):
            continue
        parts = concepts.differences(fields, q)
        new_years = concepts.window(fields)[1] - concepts.window(q)[1]
        relation = "neighbor" if parts else "another_look" if new_years else "same"
        out.append(
            {
                "question_id": q["question_id"], "relation": relation, "closeness": round(close, 2),
                "differs_in": {p: sorted(v) for p, v in parts.items()},
                "new_seasons": sorted(new_years),
                "adds_nothing": concepts.adds_nothing(fields, q),
                "look_spent": bool(q["verdict"]) and q["state"] in CLOSED,
                **{k: q[k] for k in ("state", "decision", "verdict", "lesson", "recorded_at")},
            }
        )  # fmt: skip
    return sorted(out, key=lambda p: (-p["closeness"], p["question_id"]))


def _check_prior(fields: dict[str, Any], differs_in: list[str], prior: list[dict]) -> None:
    """Refuse a question already on file until it says what is new about it."""
    linked = next((p for p in prior if p["question_id"] == fields.get("supersedes")), None)
    for p in [linked] if linked else prior:
        told = (
            f"{p['question_id']} ({p['state']}) asks: {p['decision'][:160]}. "
            f"Verdict: {p['verdict'] or 'none'}. Lesson: {p['lesson'] or 'none'}."
        )
        if linked:
            if p["state"] in CLOSED and not p["new_seasons"] and not fields.get("evidence_ids"):
                raise QuestionError(
                    f"another look at a closed question needs new seasons or evidence_ids. {told}"
                )
        elif p["relation"] == "same":
            raise QuestionError(f"already asked. {told} Add the wording as an alias, or revise it.")
        elif p["relation"] == "another_look":
            raise QuestionError(f"another look at one on file: set supersedes to its ID. {told}")
        elif not set(differs_in) & set(p["differs_in"]):
            raise QuestionError(
                f"close to one on file. Set differs_in to the parts that are new "
                f"({', '.join(p['differs_in'])}), or supersedes to its ID for another look. {told}"
            )


def propose(
    conn: duckdb.DuckDBPyConnection, fields: dict[str, Any], now: datetime | None = None
) -> str:
    """Write revision 1 in state proposed and return the question ID.

    A question close to one on file must carry ``differs_in`` (a list from exposure,
    comparison, population, outcome and window) or ``supersedes``. ``differs_in`` is checked,
    not stored: :func:`prior_evidence` recomputes it.

    Raises:
        QuestionError: A required field is empty, an unknown field is given, the question
            already exists, or it is close to one on file and does not say what is new.
    """
    now = now or datetime.now()
    fields = dict(fields)
    differs_in = fields.pop("differs_in", None) or []
    differs_in = [differs_in] if isinstance(differs_in, str) else differs_in
    unknown = set(fields) - set(REQUIRED) - set(OPTIONAL)
    if unknown:
        raise QuestionError(f"unknown fields: {sorted(unknown)}")
    missing = [k for k in REQUIRED if not str(fields.get(k) or "").strip()]
    if missing:
        raise QuestionError(f"missing required fields: {missing}")
    qid = question_id(fields)
    if latest(conn, qid) is not None:
        raise QuestionError(f"already exists as {qid}")
    _check_prior(fields, differs_in, prior_evidence(conn, fields))
    _insert(conn, {**fields, "question_id": qid, "revision": 1, "state": "proposed",
                   "recorded_at": now})  # fmt: skip
    logger.info("question %s proposed", qid)
    return qid


def alias(
    conn: duckdb.DuckDBPyConnection, qid: str, phrasing: str, now: datetime | None = None
) -> None:
    """Link another phrasing to an existing question."""
    if latest(conn, qid) is None:
        raise QuestionError(f"no question {qid}")
    if not phrasing.strip():
        raise QuestionError("empty phrasing")
    conn.execute(
        "INSERT OR IGNORE INTO lab_question_aliases VALUES (?, ?, ?)",
        [qid, phrasing.strip(), now or datetime.now()],
    )


def _check_power(conn: duckdb.DuckDBPyConnection, row: dict[str, Any]) -> None:
    """Refuse to spend the look on a design its stored rehearsal says cannot see the bar."""
    bar = row.get("effect_bar")
    stored = conn.execute(
        "SELECT detectable_effect_points FROM lab_power_rehearsals WHERE question_id = ? "
        "ORDER BY recorded_at DESC LIMIT 1",
        [row["question_id"]],
    ).fetchone()
    if stored is None or bar is None:
        raise QuestionError(
            "registered needs a stored rehearsal and an effect_bar: run "
            f"`pad lab rehearse-forecast --question {row['question_id']}` and set effect_bar; "
            "stay exploratory until the design has one"
        )
    got = stored[0]
    if got > bar:
        raise QuestionError(
            f"underpowered: rehearsal detectable effect {got} is worse than the bar {bar}; "
            "no look spent. Widen the design or move the bar before registering"
        )


def revise(
    conn: duckdb.DuckDBPyConnection,
    qid: str,
    changes: dict[str, Any],
    now: datetime | None = None,
) -> int:
    """Append revision n+1 with ``changes`` applied and return n+1.

    Raises:
        QuestionError: Unknown ID or field, identity change, no change from the current
            revision, illegal state move, or a missing lesson, registered design, blocked
            reason or evidence, or a move to registered with no stored rehearsal or effect_bar, or a
            stored detectable effect above the bar.
    """
    cur = latest(conn, qid)
    if cur is None:
        raise QuestionError(f"no question {qid}")
    if set(changes) & set(IDENTITY):
        raise QuestionError("identity fields cannot change; propose a new question")
    unknown = set(changes) - set(OPTIONAL) - {"state", *REQUIRED}
    if unknown:
        raise QuestionError(f"unknown fields: {sorted(unknown)}")
    # str() so a JSON date string matches the stored DATE
    if all(str(cur.get(k)) == str(v) for k, v in changes.items()):
        raise QuestionError(
            f"{qid} revision {cur['revision']} already has these values; nothing written"
        )
    row = {**cur, **changes}
    new = row["state"]
    if new != cur["state"]:
        if new not in MOVES.get(cur["state"], set()):
            raise QuestionError(f"cannot move {cur['state']} to {new}")
        if cur["state"] == "retired" and not set(row.get("evidence_ids") or []) - set(
            cur.get("evidence_ids") or []
        ):
            raise QuestionError("reopening a retired question needs new evidence_ids")
    if new == "registered" and not str(row.get("registered_design") or "").strip():
        raise QuestionError("registered needs registered_design")
    if new == "registered" and cur["state"] != "registered":
        _check_power(conn, row)
    if (
        new == cur["state"]
        and new in CLOSED
        and any(row.get(k) != cur.get(k) for k in ("verdict", "observed_outcome"))
        and not set(row.get("evidence_ids") or []) - set(cur.get("evidence_ids") or [])
    ):
        raise QuestionError("a closed verdict changes only with new evidence_ids")
    if new in CLOSED and not str(row.get("lesson") or "").strip():
        raise QuestionError(f"{new} needs a lesson")
    if new == "blocked":
        if not str(row.get("blocked_reason") or "").strip():
            raise QuestionError("blocked needs blocked_reason")
        if row.get("verdict"):
            raise QuestionError("a failed data check is a collection task, not a verdict")
    row["revision"] = cur["revision"] + 1
    row["recorded_at"] = now or datetime.now()
    _insert(conn, row)
    return row["revision"]


def search(
    conn: duckdb.DuckDBPyConnection,
    player_id: int | None = None,
    club_id: int | None = None,
    mechanism: str | None = None,
) -> list[dict[str, Any]]:
    """Newest revision of every question matching all the given keys."""
    where, args = ["1=1"], []
    if player_id is not None:
        where.append("list_contains(player_ids, ?)")
        args.append(player_id)
    if club_id is not None:
        where.append("list_contains(club_ids, ?)")
        args.append(club_id)
    if mechanism is not None:
        where.append("list_contains(mechanisms, ?)")
        args.append(mechanism)
    cur = conn.execute(
        f"""SELECT * FROM lab_questions q WHERE {" AND ".join(where)}
        AND revision = (SELECT MAX(revision) FROM lab_questions WHERE question_id = q.question_id)
        ORDER BY question_id""",
        args,
    )
    names = [d[0] for d in cur.description]
    return [dict(zip(names, r, strict=True)) for r in cur.fetchall()]


def _newest(conn: duckdb.DuckDBPyConnection) -> list[dict[str, Any]]:
    cur = conn.execute(
        """SELECT * FROM lab_questions q WHERE revision =
        (SELECT MAX(revision) FROM lab_questions WHERE question_id = q.question_id)"""
    )
    names = [d[0] for d in cur.description]
    return [dict(zip(names, r, strict=True)) for r in cur.fetchall()]


def _count(conn: duckdb.DuckDBPyConnection, sql: str, args: list[Any]) -> int:
    row = conn.execute(sql, args).fetchone()
    return int(row[0]) if row else 0


def _exclusion(q: dict[str, Any], today: date, now: datetime, running: set[tuple]) -> str | None:
    if q["expires_on"] is not None and q["expires_on"] < today:
        return "expired"
    key = tuple(_norm(q[k]) for k in ("intervention", "comparison", "population", "outcome"))
    if q["state"] != "registered" and key in running:
        return "duplicate_active"
    if q["prohibited_source"]:
        return "prohibited_source"
    if q["est_cost"] is None:
        return "unbounded_cost"
    if q["decision_by"] is not None and now + timedelta(days=q["est_days"] or 0) > q["decision_by"]:
        return "cannot_finish"
    return None


def _tier(q: dict[str, Any], today: date, now: datetime) -> int:
    due = q["decision_by"]
    if (
        q["kind"] == "rehearsal"
        and q["reversal_plausible"]
        and due
        and now <= due <= now + IMMINENT
    ):
        return 0
    if q["kind"] == "replication" and q["revisit_on"] is not None and q["revisit_on"] < today:
        return 1
    return 2


def queue(
    conn: duckdb.DuckDBPyConnection, now: datetime | None = None, slots: int = 3
) -> dict[str, list[dict[str, Any]]]:
    """Order schedulable questions, log why each was taken or waited, and return them.

    Args:
        conn: Write-mode connection.
        now: The run time; defaults to the current time.
        slots: Short proposals funded today. One long investigation may also take the
            weekly deep slot.

    Returns:
        ``taken``, ``waited`` and ``excluded`` lists of ``{question_id, reason, ...}``. Taken
        and waited rows carry ``prior``, the closed questions close to them. One that adds
        nothing to a closed question waits behind the others in its tier. Every row,
        excluded ones too, carries ``days_open`` since the question was first proposed.
    """
    now = now or datetime.now()
    today = now.date()
    newest = [q for q in _newest(conn) if q["state"] in SCHEDULABLE]
    running = {
        tuple(_norm(q[k]) for k in ("intervention", "comparison", "population", "outcome"))
        for q in _newest(conn)
        if q["state"] == "registered"
    }
    first = dict(
        conn.execute(
            "SELECT question_id, MIN(recorded_at) FROM lab_questions GROUP BY 1"
        ).fetchall()
    )
    days_open = {qid: (now - at).days for qid, at in first.items()}
    out: dict[str, list[dict[str, Any]]] = {"taken": [], "waited": [], "excluded": []}
    logs: list[tuple] = []
    eligible = []
    for q in newest:
        why = _exclusion(q, today, now, running)
        if why:
            qid = q["question_id"]
            out["excluded"].append({"question_id": qid, "reason": why, "days_open": days_open[qid]})
            logs.append((now, q["question_id"], q["revision"], None, why, None))
        else:
            eligible.append(q)
    prior = {q["question_id"]: prior_evidence(conn, q) for q in eligible}

    def repeats(q: dict[str, Any]) -> int:
        """Closed questions that already hold every idea in this one, with no new seasons."""
        return sum(
            p["adds_nothing"] and p["state"] in CLOSED and not p["new_seasons"]
            for p in prior[q["question_id"]]
        )

    eligible.sort(
        key=lambda q: (
            _tier(q, today, now),
            q["decision_by"] or datetime.max,
            repeats(q),
            q["est_cost"],
            q["question_id"],
        )
    )
    monday = today - timedelta(days=today.weekday())
    week_has_deep = _count(
        conn, "SELECT COUNT(*) FROM lab_queue_log WHERE reason = 'deep' AND run_at >= ?", [monday]
    )
    deep = None if week_has_deep else next((q for q in eligible if q["is_long"]), None)
    if deep and any(_tier(q, today, now) == 0 for q in eligible):
        carried = _count(
            conn,
            "SELECT COUNT(*) FROM lab_queue_log WHERE question_id = ? AND reason = 'preempted'",
            [deep["question_id"]],
        )
        if carried == 0:
            logs.append((now, deep["question_id"], deep["revision"], None, "preempted",
                         "imminent reversal took the deep slot; carried once"))  # fmt: skip
            deep = None
    shorts = [q for q in eligible if not q["is_long"]]
    for rank, q in enumerate(eligible, 1):
        qid, rev = q["question_id"], q["revision"]
        if q is deep:
            reason, bucket = "deep", "taken"
        elif not q["is_long"] and shorts.index(q) < slots:
            reason, bucket = "short", "taken"
        else:
            reason, bucket = "waited", "waited"
        closed = [p for p in prior[qid] if p["state"] in CLOSED]
        out[bucket].append(
            {
                "question_id": qid,
                "reason": reason,
                "rank": rank,
                "days_open": days_open[qid],
                "prior": [{k: p[k] for k in PRIOR_SHOWN} for p in closed],
            }
        )
        detail = (
            "answered before: " + ", ".join(p["question_id"] for p in closed) if closed else None
        )
        logs.append((now, qid, rev, rank, reason, detail))
    conn.executemany("INSERT INTO lab_queue_log VALUES (?, ?, ?, ?, ?, ?)", logs)
    return out
