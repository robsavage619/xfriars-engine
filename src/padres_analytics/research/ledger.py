"""Job queue, leases, cost ledger and delivery rules. The service is the only writer."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Any, Literal

import duckdb
from pydantic import Field, ValidationError

from padres_analytics.learn.lab import Record, Text

MAX_PACKET = 64 * 1024
MAX_PROPOSALS = 20
HYPOTHESIS_KEYS = {"specs"}
NO_STORY_KEYS = {"verdict", "why"}
Lander = Callable[[dict[str, Any]], Any]


class RefusedError(Exception):
    """A request the rules forbid. The code is stable and goes in the response."""

    def __init__(self, code: str, detail: str = "") -> None:
        """Keep the stable code beside the message."""
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


class Proposal(Record):
    """One proposal. Only shapes the existing results door already accepts."""

    kind: Literal["hypothesis", "no_story"]
    payload: dict[str, Any]


class Result(Record):
    """What a dispatcher returns. Anything outside this is refused, not interpreted."""

    model_id: Text
    prompt_version: Text
    usd: Annotated[Decimal, Field(ge=0, allow_inf_nan=False)]
    proposals: list[Proposal] = Field(max_length=MAX_PROPOSALS)


def _sha(value: Any) -> str:
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str)
    return hashlib.sha256(text.encode()).hexdigest()


def _utc(now: datetime) -> datetime:
    return now.astimezone(UTC).replace(tzinfo=None)


def _tx(conn: duckdb.DuckDBPyConnection, work: Callable[[], Any]) -> Any:
    conn.begin()
    try:
        value = work()
        conn.commit()
        return value
    except BaseException:
        conn.rollback()
        raise


def _state(conn: duckdb.DuckDBPyConnection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM research_state WHERE key = ?", [key]).fetchone()
    return row[0] if row else None


def _put(conn: duckdb.DuckDBPyConnection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO research_state VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = ?",
        [key, value, value],
    )


def set_budget(conn: duckdb.DuckDBPyConnection, cap: Decimal, period_start: str) -> None:
    """Set the spending cap and the date its ledger window starts."""
    if cap < 0:
        raise ValueError("cap must not be negative")
    datetime.fromisoformat(period_start)
    _tx(conn, lambda: (_put(conn, "cap_usd", str(cap)), _put(conn, "period_start", period_start)))


def resume(conn: duckdb.DuckDBPyConnection) -> None:
    """Clear the halt flag. A human command only."""
    conn.execute("DELETE FROM research_state WHERE key = 'halt'")


def _job(conn: duckdb.DuckDBPyConnection, job_id: str) -> dict[str, Any]:
    cur = conn.execute("SELECT * FROM research_jobs WHERE job_id = ?", [job_id])
    row = cur.fetchone()
    if row is None:
        raise RefusedError("UNKNOWN_JOB", job_id)
    return dict(zip([d[0] for d in cur.description], row, strict=True))


def _set(conn: duckdb.DuckDBPyConnection, job_id: str, now: datetime, **fields: Any) -> None:
    cols = ", ".join(f"{k} = ?" for k in fields)
    conn.execute(
        f"UPDATE research_jobs SET {cols}, updated_at = ? WHERE job_id = ?",
        [*fields.values(), _utc(now), job_id],
    )


def _ledger(
    conn: duckdb.DuckDBPyConnection, job_id: str, kind: str, usd: Decimal, now: datetime
) -> None:
    row = conn.execute("SELECT count(*) FROM research_ledger WHERE job_id = ?", [job_id]).fetchone()
    entry = _sha([job_id, kind, str(usd), row[0] if row else 0])[:24]
    conn.execute(
        "INSERT INTO research_ledger VALUES (?, ?, ?, ?, ?)",
        [entry, job_id, kind, usd, _utc(now)],
    )


def enqueue(
    conn: duckdb.DuckDBPyConnection,
    kind: str,
    body: dict[str, Any],
    deadline: str,
    template_version: str,
    now: datetime,
) -> tuple[str, bool]:
    """Freeze a bounded packet as a job. An identical request returns the first job."""
    text = json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False)
    if len(text.encode()) > MAX_PACKET:
        raise RefusedError("PACKET_TOO_LARGE")
    when = datetime.fromisoformat(deadline.removesuffix("Z"))
    if not deadline.endswith("Z") or when <= _utc(now):
        raise RefusedError("DEADLINE", "deadline must be a future UTC time ending in Z")
    packet_sha = hashlib.sha256(text.encode()).hexdigest()
    key = _sha([kind, packet_sha, template_version])
    job_id = f"job_{key[:16]}"

    def work() -> tuple[str, bool]:
        if conn.execute("SELECT 1 FROM research_jobs WHERE idempotency_key = ?", [key]).fetchone():
            return job_id, False
        stamp = _utc(now)
        conn.execute(
            "INSERT INTO research_jobs (job_id, idempotency_key, kind, packet_json, packet_sha256,"
            " template_version, deadline, state, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'queued', ?, ?)",
            [job_id, key, kind, text, packet_sha, template_version, when, stamp, stamp],
        )
        return job_id, True

    return _tx(conn, work)


def sweep(conn: duckdb.DuckDBPyConnection, now: datetime) -> None:
    """Resolve expired leases: requeue before dispatch, quarantine after."""
    stamp = _utc(now)
    conn.execute(
        "UPDATE research_jobs SET state = 'queued', attempts = attempts + 1, lease_owner = NULL,"
        " lease_expires = NULL, updated_at = ? WHERE state = 'leased' AND lease_expires <= ?",
        [stamp, stamp],
    )
    conn.execute(
        "UPDATE research_jobs SET state = 'quarantined',"
        " last_error = 'LEASE_EXPIRED_AFTER_DISPATCH', updated_at = ?"
        " WHERE state = 'dispatched' AND lease_expires <= ?",
        [stamp, stamp],
    )


def lease(
    conn: duckdb.DuckDBPyConnection, owner: str, seconds: int, now: datetime
) -> dict[str, Any] | None:
    """Lease the earliest-deadline queued job that has not expired."""
    if seconds <= 0:
        raise RefusedError("LEASE_SECONDS")

    def work() -> dict[str, Any] | None:
        sweep(conn, now)
        row = conn.execute(
            "SELECT job_id FROM research_jobs WHERE state = 'queued' AND deadline > ?"
            " ORDER BY deadline, job_id LIMIT 1",
            [_utc(now)],
        ).fetchone()
        if row is None:
            return None
        _set(
            conn,
            row[0],
            now,
            state="leased",
            lease_owner=owner,
            lease_expires=_utc(now) + timedelta(seconds=seconds),
        )
        job = _job(conn, row[0])
        return {
            "job_id": job["job_id"],
            "kind": job["kind"],
            "packet": json.loads(job["packet_json"]),
            "packet_sha256": job["packet_sha256"],
            "template_version": job["template_version"],
            "attempt": job["attempts"],
        }

    return _tx(conn, work)


def _own(job: dict[str, Any], owner: str, now: datetime, states: tuple[str, ...]) -> None:
    if job["state"] not in states or job["lease_owner"] != owner:
        raise RefusedError("NOT_LEASED", job["state"])
    if job["lease_expires"] is None or job["lease_expires"] <= _utc(now):
        raise RefusedError("LEASE_EXPIRED")


def heartbeat(
    conn: duckdb.DuckDBPyConnection, job_id: str, owner: str, seconds: int, now: datetime
) -> None:
    """Extend a valid lease."""

    def work() -> None:
        job = _job(conn, job_id)
        _own(job, owner, now, ("leased", "dispatched"))
        _set(conn, job_id, now, lease_expires=_utc(now) + timedelta(seconds=seconds))

    _tx(conn, work)


def _committed(conn: duckdb.DuckDBPyConnection) -> Decimal:
    start = _state(conn, "period_start")
    rows = conn.execute(
        "SELECT job_id, kind, usd FROM research_ledger WHERE recorded_at >= ?"
        " ORDER BY recorded_at, entry_id",
        [datetime.fromisoformat(start) if start else datetime.min],
    ).fetchall()
    per: dict[str, dict[str, Any]] = {}
    for job, kind, usd in rows:
        slot = per.setdefault(job, {"reserve": Decimal(0), "settle": None, "released": False})
        if kind == "reserve":
            slot["reserve"], slot["released"] = usd, False
        elif kind == "release":
            slot["released"] = True
        else:
            slot["settle"] = usd
    total = Decimal(0)
    for slot in per.values():
        if slot["settle"] is not None:
            total += slot["settle"]
        elif not slot["released"]:
            total += slot["reserve"]
    return total


def dispatch(
    conn: duckdb.DuckDBPyConnection, job_id: str, owner: str, max_usd: Decimal, now: datetime
) -> Decimal:
    """Reserve the worst-case cost. The only way spend begins.

    Raises:
        RefusedError: HALTED, NO_BUDGET or BUDGET. The last two reject the job and commit that.
    """
    if max_usd <= 0:
        raise RefusedError("MAX_USD")

    def work() -> str | None:
        job = _job(conn, job_id)
        _own(job, owner, now, ("leased",))
        if _state(conn, "halt"):
            raise RefusedError("HALTED", _state(conn, "halt") or "")
        cap = _state(conn, "cap_usd")
        reason = None
        if cap is None:
            reason = "NO_BUDGET"
        elif Decimal(cap) - _committed(conn) < max_usd:
            reason = "BUDGET"
        if reason:
            _set(conn, job_id, now, state="rejected", last_error=reason)
            return reason
        _ledger(conn, job_id, "reserve", max_usd, now)
        _set(conn, job_id, now, state="dispatched", dispatched_at=_utc(now), reserved_usd=max_usd)
        return None

    reason = _tx(conn, work)
    if reason:
        raise RefusedError(reason)
    return max_usd


def _unsolicited(error: ValidationError) -> list[str]:
    return [
        "UNSOLICITED_KEY/" + ".".join(str(p) for p in e["loc"])
        for e in error.errors()
        if e["type"] == "extra_forbidden"
    ]


def _payload_keys(result: Result) -> list[str]:
    bad = []
    for i, p in enumerate(result.proposals):
        allowed = HYPOTHESIS_KEYS if p.kind == "hypothesis" else NO_STORY_KEYS
        bad += [
            f"UNSOLICITED_KEY/proposals.{i}.payload.{k}" for k in sorted(set(p.payload) - allowed)
        ]
    return bad


def _settle(
    conn: duckdb.DuckDBPyConnection, job: dict[str, Any], usd: Decimal, now: datetime
) -> None:
    _ledger(conn, job["job_id"], "settle", usd, now)
    if usd > job["reserved_usd"]:
        _put(conn, "halt", f"OVERSPEND/{job['job_id']}")


def deliver(
    conn: duckdb.DuckDBPyConnection,
    job_id: str,
    attempt: int,
    raw: str,
    lander: Lander,
    now: datetime,
) -> dict[str, Any]:
    """Validate and apply one result exactly once.

    Args:
        conn: Write-mode connection.
        job_id: The dispatched job.
        attempt: The attempt number from the lease.
        raw: The result as sent. Its hash is the delivery key.
        lander: Applies one accepted proposal through the existing results door.
        now: UTC clock.

    Returns:
        The outcome. A repeat of an earlier delivery returns the stored outcome unchanged.
    """
    digest = hashlib.sha256(raw.encode()).hexdigest()

    def work() -> dict[str, Any]:
        job = _job(conn, job_id)
        stored = conn.execute(
            "SELECT outcome_json FROM research_deliveries WHERE job_id = ? AND attempt = ?"
            " AND result_sha256 = ?",
            [job_id, attempt, digest],
        ).fetchone()
        if stored:
            return json.loads(stored[0])
        earlier = conn.execute(
            "SELECT 1 FROM research_deliveries WHERE job_id = ?", [job_id]
        ).fetchone()
        if earlier:
            _set(conn, job_id, now, state="quarantined", last_error="DIVERGENT_DELIVERY")
            return {"state": "quarantined", "reasons": ["DIVERGENT_DELIVERY"], "proposals": []}
        ambiguous = job["state"] == "quarantined" and job["last_error"] == (
            "LEASE_EXPIRED_AFTER_DISPATCH"
        )
        if job["state"] != "dispatched" and not ambiguous:
            raise RefusedError("NOT_DISPATCHED", job["state"])
        reasons: list[str] = []
        result: Result | None = None
        try:
            result = Result.model_validate_json(raw)
            reasons = _payload_keys(result)
        except ValidationError as exc:
            reasons = _unsolicited(exc) or ["SCHEMA"]
        spent = job["reserved_usd"]
        if result is not None:
            spent = result.usd
        state = "delivered"
        landed: list[Any] = []
        if reasons:
            state = (
                "quarantined" if any(r.startswith("UNSOLICITED") for r in reasons) else "rejected"
            )
        elif result is not None:
            for p in result.proposals:
                landed.append(lander(p.payload))
        _settle(conn, job, spent, now)
        _set(
            conn, job_id, now, state=state, settled_usd=spent, last_error=";".join(reasons) or None
        )
        outcome = {"state": state, "reasons": reasons, "proposals": landed, "usd": str(spent)}
        conn.execute(
            "INSERT INTO research_deliveries VALUES (?, ?, ?, ?)",
            [job_id, attempt, digest, json.dumps(outcome, default=str)],
        )
        return outcome

    return _tx(conn, work)


def release(
    conn: duckdb.DuckDBPyConnection,
    job_id: str,
    now: datetime,
    *,
    settle: Decimal | None = None,
) -> None:
    """Resolve a quarantined job on a human's say: settle a known amount, or requeue."""

    def work() -> None:
        job = _job(conn, job_id)
        if job["state"] != "quarantined":
            raise RefusedError("NOT_QUARANTINED", job["state"])
        if settle is not None:
            if settle > job["reserved_usd"]:
                raise RefusedError("SETTLE_ABOVE_RESERVE")
            _settle(conn, job, settle, now)
            _set(
                conn, job_id, now, state="failed", settled_usd=settle, last_error="RELEASED_SETTLED"
            )
        else:
            _ledger(conn, job_id, "release", job["reserved_usd"], now)
            _set(
                conn,
                job_id,
                now,
                state="queued",
                attempts=job["attempts"] + 1,
                reserved_usd=0,
                lease_owner=None,
                lease_expires=None,
                dispatched_at=None,
                last_error=None,
            )

    _tx(conn, work)


def audit(conn: duckdb.DuckDBPyConnection) -> list[str]:
    """Recompute the ledger invariants. Any failure sets the halt flag."""
    problems: list[str] = []
    jobs = {r[0]: r[1] for r in conn.execute("SELECT job_id, state FROM research_jobs").fetchall()}
    rows = conn.execute(
        "SELECT job_id, kind, usd FROM research_ledger ORDER BY recorded_at, entry_id"
    ).fetchall()
    per: dict[str, list[tuple[str, Decimal]]] = {}
    for job, kind, usd in rows:
        per.setdefault(job, []).append((kind, usd))
    for job, entries in per.items():
        if job not in jobs:
            problems.append(f"ORPHAN_LEDGER/{job}")
            continue
        reserves = [u for k, u in entries if k == "reserve"]
        releases = [u for k, u in entries if k == "release"]
        settles = [u for k, u in entries if k == "settle"]
        if len(settles) > 1:
            problems.append(f"DOUBLE_SETTLE/{job}")
        if len(reserves) - len(releases) not in (0, 1):
            problems.append(f"RESERVE_COUNT/{job}")
        if settles and reserves and settles[-1] > reserves[-1]:
            problems.append(f"SETTLE_ABOVE_RESERVE/{job}")
    for job, state in jobs.items():
        if state in ("dispatched", "delivered") and not any(
            k == "reserve" for k, _ in per.get(job, [])
        ):
            problems.append(f"NO_RESERVE/{job}")
    cap = _state(conn, "cap_usd")
    if cap is not None and _committed(conn) > Decimal(cap):
        problems.append("OVER_CAP")
    if problems and not _state(conn, "halt"):
        _put(conn, "halt", problems[0])
    return sorted(problems)


def status(conn: duckdb.DuckDBPyConnection) -> dict[str, Any]:
    """Counts and money, taken directly from the tables."""
    counts = dict(
        conn.execute("SELECT state, count(*) FROM research_jobs GROUP BY state").fetchall()
    )
    oldest = conn.execute(
        "SELECT job_id, created_at FROM research_jobs"
        " WHERE state IN ('queued', 'leased', 'dispatched', 'quarantined')"
        " ORDER BY created_at, job_id LIMIT 1"
    ).fetchone()
    last = conn.execute(
        "SELECT max(updated_at) FROM research_jobs WHERE state = 'delivered'"
    ).fetchone()
    return {
        "counts": counts,
        "oldest_unresolved": oldest[0] if oldest else None,
        "last_delivered": str(last[0]) if last and last[0] else None,
        "reserved_usd": str(_committed(conn)),
        "cap_usd": _state(conn, "cap_usd"),
        "halt": _state(conn, "halt"),
    }
