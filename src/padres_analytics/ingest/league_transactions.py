"""Immutable league transaction legs: backfill from the Trade Lab, then a league-wide feed."""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any, Protocol

import duckdb

from padres_analytics.ingest.mlb_api import MlbApiError
from padres_analytics.ingest.runs import record_run

if TYPE_CHECKING:
    from pathlib import Path

logger = logging.getLogger(__name__)

FIRST_DATE = date(2010, 1, 1)
MAX_WINDOW_DAYS = 31
LIVE_LAG_DAYS = 3
CLUB_IDS = (
    108, 109, 110, 111, 112, 113, 114, 115, 116, 117, 118, 119, 120, 121, 133,
    134, 135, 136, 137, 138, 139, 140, 141, 142, 143, 144, 145, 146, 147, 158,
)  # fmt: skip
LEG_FIELDS = (
    "txn_date", "effective_date", "resolution_date", "type_code", "type_desc",
    "description", "from_team_id", "to_team_id", "player_id", "player_name",
)  # fmt: skip
COLUMNS = (
    "transaction_id", "leg_index", "payload_sha256", *LEG_FIELDS,
    "first_observed_at", "observed_via", "lag_days",
)  # fmt: skip
KIND_RANK = {"import": 0, "api": 1}


class LegsError(ValueError):
    """A load or import refused with a stable code in front. Nothing is stored."""


class LegsClient(Protocol):
    """The slice of MlbStatsClient this module needs."""

    def league_transaction_legs(self, start: date, end: date) -> list[dict[str, Any]]:
        """Every leg in a window."""
        ...


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _iso(value: Any) -> str | None:
    if value is None or value == "":
        return None
    return value.isoformat()[:10] if hasattr(value, "isoformat") else str(value)[:10]


def leg_hash(leg: dict[str, Any]) -> str:
    """SHA-256 of a leg's feed fields as canonical JSON."""
    body = {k: (_iso(leg.get(k)) if k.endswith("_date") else leg.get(k)) for k in LEG_FIELDS}
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


def index_legs(legs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Give each leg a leg_index and hash that do not depend on feed order."""
    by_id: dict[int, list[dict[str, Any]]] = {}
    for leg in legs:
        by_id.setdefault(leg["transaction_id"], []).append(leg)

    def order(leg: dict[str, Any]) -> tuple[Any, ...]:
        return (
            leg.get("player_id") is None,
            leg.get("player_id") or 0,
            leg.get("from_team_id") or 0,
            leg.get("to_team_id") or 0,
            leg.get("description") or "",
        )

    out = []
    for group in by_id.values():
        for i, leg in enumerate(sorted(group, key=order)):
            out.append({**leg, "leg_index": i, "payload_sha256": leg_hash(leg)})
    return out


def _store(
    conn: duckdb.DuckDBPyConnection,
    legs: list[dict[str, Any]],
    observed: dict[tuple[int, int, str], datetime] | datetime,
    via: str,
) -> tuple[int, int, int]:
    """Insert legs whose key is new. Returns (new, changed, already_held)."""
    ids = sorted({leg["transaction_id"] for leg in legs})
    have: set[tuple[int, int, str]] = set()
    have_leg: set[tuple[int, int]] = set()
    for i in range(0, len(ids), 5000):
        for tid, idx, h in conn.execute(
            "SELECT transaction_id, leg_index, payload_sha256 FROM transaction_legs "
            "WHERE transaction_id IN (SELECT unnest(?))",
            [ids[i : i + 5000]],
        ).fetchall():
            have.add((tid, idx, h))
            have_leg.add((tid, idx))
    rows, changed, held = [], 0, 0
    for leg in legs:
        key = (leg["transaction_id"], leg["leg_index"], leg["payload_sha256"])
        if key in have:
            held += 1
            continue
        have.add(key)
        at = observed if isinstance(observed, datetime) else observed[key]
        if (key[0], key[1]) in have_leg:
            changed += 1
        event = leg.get("effective_date") or leg.get("txn_date")
        event_text = _iso(event)
        event_day = date.fromisoformat(event_text) if event_text else None
        lag = (at.date() - event_day).days if event_day else None
        rows.append(
            [
                key[0], key[1], key[2],
                *(_iso(leg.get(k)) if k.endswith("_date") else leg.get(k) for k in LEG_FIELDS),
                at, via, lag,
            ]
        )  # fmt: skip
    for i in range(0, len(rows), 5000):
        conn.executemany(
            f"INSERT INTO transaction_legs ({', '.join(COLUMNS)}) "
            f"VALUES ({', '.join('?' * len(COLUMNS))})",
            rows[i : i + 5000],
        )
    return len(rows), changed, held


def _record_load(
    conn: duckdb.DuckDBPyConnection,
    kind: str,
    start: date,
    end: date,
    at: datetime,
    counts: tuple[int, int, int],
    status: str,
    source: str,
) -> str:
    load_id = str(uuid.uuid4())
    conn.execute(
        "INSERT INTO transaction_loads VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [load_id, kind, start, end, at, *counts, status, source],
    )
    return load_id


def import_from_trade_lab(
    conn: duckdb.DuckDBPyConnection, source_db: Path, now: datetime | None = None
) -> dict[str, Any]:
    """Copy the Trade Lab's Stats API legs dated 2010-01-01 or later, read-only.

    Raises:
        LegsError: COUNT_MISMATCH when stored plus already-held plus rejected rows differ
            from the source count. Nothing is stored.
    """
    with duckdb.connect(str(source_db), read_only=True) as src:
        raw = src.execute(
            "SELECT transaction_id, date, effective_date, resolution_date, type_code, type_desc, "
            "description, from_team_id, to_team_id, player_id, player_name, ingested_at "
            "FROM transactions WHERE source = 'mlb-stats-api' AND date >= ?",
            [FIRST_DATE],
        ).fetchall()
    legs, rejected = [], 0
    for r in raw:
        if r[0] is None:
            rejected += 1
            continue
        legs.append(
            {**dict(zip(("transaction_id", *LEG_FIELDS), r[:11], strict=True)), "_obs": r[11]}
        )
    indexed = index_legs(legs)
    observed = {
        (leg["transaction_id"], leg["leg_index"], leg["payload_sha256"]): leg["_obs"]
        for leg in indexed
    }
    at = now or _now()
    with record_run(conn, "lab/transactions-import", note=str(source_db)) as run:
        conn.execute("BEGIN")
        try:
            new, changed, held = _store(conn, indexed, observed, "trade_lab")
            if new + held + rejected != len(raw):
                raise LegsError(f"COUNT_MISMATCH: {new}+{held}+{rejected}!={len(raw)}")
            days = [d for d in (_iso(leg["txn_date"]) for leg in indexed) if d]
            last = date.fromisoformat(max(days)) if days else FIRST_DATE
            _record_load(
                conn, "import", FIRST_DATE, last, at, (len(raw), new, changed), "ok", str(source_db)
            )
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        run["rows_written"] = new
        run["source_version"] = f"{source_db.name} {source_db.stat().st_size} bytes"
        run["coverage_start"], run["coverage_through"] = FIRST_DATE, last
        run["counts"] = {"source": len(raw), "new": new, "changed": changed, "held": held,
                         "rejected": {"no_transaction_id": rejected}}  # fmt: skip
        run["checks"] = {
            "count_matches": {"ok": True, "detail": f"{new}+{held}+{rejected}={len(raw)}"}
        }
        run["content_sha256"] = _content_hash(indexed)
    return {"status": "imported", "source_rows": len(raw), "rejected": rejected,
            "new": new, "changed": changed}  # fmt: skip


def _content_hash(legs: list[dict[str, Any]]) -> str:
    """SHA-256 of the sorted per-leg keys and hashes a run saw."""
    keys = sorted(f"{x['transaction_id']}:{x['leg_index']}:{x['payload_sha256']}" for x in legs)
    return hashlib.sha256("\n".join(keys).encode()).hexdigest()


def windows(start: date, end: date) -> list[tuple[date, date]]:
    """Split [start, end] into windows of at most MAX_WINDOW_DAYS days."""
    out, cur = [], start
    while cur <= end:
        stop = min(cur + timedelta(days=MAX_WINDOW_DAYS - 1), end)
        out.append((cur, stop))
        cur = stop + timedelta(days=1)
    return out


def load_window_range(
    conn: duckdb.DuckDBPyConnection,
    start: date,
    end: date,
    client: LegsClient,
    now: datetime | None = None,
    today: date | None = None,
) -> dict[str, Any]:
    """Fetch league-wide legs window by window and store the new ones.

    Raises:
        LegsError: BAD_RANGE when end is in the future or start before 2010-01-01.
    """
    today = today or _now().date()
    if end > today or start < FIRST_DATE or start > end:
        raise LegsError(f"BAD_RANGE: {start}..{end} (today {today}, first {FIRST_DATE})")
    results, failed, hashes = [], [], []
    with record_run(conn, "lab/transactions-load", note=f"{start}..{end}") as run:
        for lo, hi in windows(start, end):
            at = now or _now()
            try:
                legs = client.league_transaction_legs(lo, hi)
            except MlbApiError as exc:
                logger.warning("window %s..%s failed: %s", lo, hi, exc)
                _record_load(conn, "api", lo, hi, at, (0, 0, 0), "failed", "stats_api")
                failed.append(f"{lo}..{hi}")
                continue
            indexed = index_legs(legs)
            conn.execute("BEGIN")
            try:
                new, changed, held = _store(conn, indexed, at, "stats_api")
                _record_load(conn, "api", lo, hi, at, (len(legs), new, changed), "ok", "stats_api")
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            hashes.extend(indexed)
            results.append({"start": lo.isoformat(), "end": hi.isoformat(), "rows": len(legs),
                            "new": new, "changed": changed, "held": held})  # fmt: skip
        fetched = sum(r["rows"] for r in results)
        new_total = sum(r["new"] for r in results)
        held_total = sum(r["held"] for r in results)
        run["rows_written"] = new_total
        run["source_version"] = "statsapi.mlb.com/api/v1/transactions"
        if results:
            run["coverage_start"] = date.fromisoformat(results[0]["start"])
            run["coverage_through"] = date.fromisoformat(results[-1]["end"])
        run["counts"] = {"fetched": fetched, "new": new_total, "held": held_total,
                         "failed_windows": len(failed)}  # fmt: skip
        run["checks"] = {
            "every_window_ok": {"ok": not failed, "detail": ", ".join(failed) or "all windows"},
            "fetched_equals_new_plus_held": {
                "ok": fetched == new_total + held_total,
                "detail": f"{fetched} vs {new_total}+{held_total}",
            },
        }
        run["content_sha256"] = _content_hash(hashes)
    return {"windows": results, "failed": failed}


def _newest(conn: duckdb.DuckDBPyConnection, where: str, params: list[Any]) -> list[dict[str, Any]]:
    cur = conn.execute(
        f"SELECT * FROM transaction_legs WHERE {where} "
        "QUALIFY row_number() OVER (PARTITION BY transaction_id, leg_index "
        "ORDER BY first_observed_at DESC) = 1",
        params,
    )
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row, strict=True)) for row in cur.fetchall()]


def dated_by(conn: duckdb.DuckDBPyConnection, as_of: date) -> list[dict[str, Any]]:
    """Legs whose effective (else transaction) date is on or before as_of, newest version."""
    return _newest(conn, "COALESCE(effective_date, txn_date) <= ?", [as_of])


def known_by(conn: duckdb.DuckDBPyConnection, as_of: date) -> list[dict[str, Any]]:
    """Legs this lab had first observed by the end of as_of, newest version observed by then."""
    return _newest(
        conn,
        "first_observed_at < ?",
        [datetime.combine(as_of, datetime.min.time()) + timedelta(days=1)],
    )


def _table_exists(conn: duckdb.DuckDBPyConnection, name: str) -> bool:
    return bool(
        conn.execute(
            "SELECT COUNT(*) FROM information_schema.tables WHERE table_name = ?", [name]
        ).fetchone()[0]  # type: ignore[index]
    )


def check(conn: duckdb.DuckDBPyConnection) -> dict[str, Any]:
    """The five checks. Writes nothing. `fail` is true on coverage gaps or base misses."""
    out: dict[str, Any] = {}
    one_sided = conn.execute(
        "SELECT transaction_id FROM transaction_legs WHERE type_code = 'TR' "
        "GROUP BY transaction_id HAVING bool_and(from_team_id IS NULL) "
        "OR bool_and(to_team_id IS NULL) ORDER BY 1"
    ).fetchall()
    out["one_sided_trades"] = {"count": len(one_sided), "sample": [r[0] for r in one_sided[:20]]}

    spans = conn.execute(
        "SELECT start_date, end_date FROM transaction_loads WHERE status = 'ok' ORDER BY start_date"
    ).fetchall()
    gaps, cursor = [], FIRST_DATE
    for lo, hi in spans:
        if lo > cursor:
            gaps.append([cursor.isoformat(), (lo - timedelta(days=1)).isoformat()])
        cursor = max(cursor, hi + timedelta(days=1))
    out["coverage_gaps"] = gaps if spans else [[FIRST_DATE.isoformat(), "no loads"]]
    out["covered_through"] = (cursor - timedelta(days=1)).isoformat() if spans else None

    misses: dict[str, Any] = {}
    if _table_exists(conn, "mlb_transactions_league"):
        base = conn.execute(
            "SELECT DISTINCT transaction_id FROM mlb_transactions_league "
            "WHERE transaction_date BETWEEN DATE '2010-01-01' AND DATE '2025-12-31' "
            "AND transaction_id NOT IN (SELECT transaction_id FROM transaction_legs) ORDER BY 1"
        ).fetchall()
        misses["base_missing"] = {"count": len(base), "sample": [r[0] for r in base[:20]]}
        extra = conn.execute(
            "SELECT type_code, count(DISTINCT transaction_id) FROM transaction_legs "
            "WHERE COALESCE(effective_date, txn_date) <= DATE '2025-12-31' "
            "AND transaction_id NOT IN (SELECT transaction_id FROM mlb_transactions_league) "
            "GROUP BY 1 ORDER BY 2 DESC LIMIT 10"
        ).fetchall()
        misses["held_here_not_in_base_by_type"] = dict(extra)
    if _table_exists(conn, "mlb_transactions") and spans:
        padres = conn.execute(
            "SELECT transaction_id FROM mlb_transactions WHERE transaction_id NOT IN "
            "(SELECT transaction_id FROM transaction_legs) AND EXISTS "
            "(SELECT 1 FROM transaction_loads l WHERE l.status = 'ok' "
            "AND mlb_transactions.transaction_date BETWEEN l.start_date AND l.end_date) ORDER BY 1"
        ).fetchall()
        misses["padres_missing"] = {"count": len(padres), "sample": [r[0] for r in padres[:20]]}
    out["cross_checks"] = misses

    seen = {
        (r[0], r[1])
        for r in conn.execute(
            "SELECT club, season FROM ("
            "SELECT from_team_id club, year(COALESCE(effective_date, txn_date)) season, "
            "transaction_id "
            "FROM transaction_legs UNION ALL "
            "SELECT to_team_id, year(COALESCE(effective_date, txn_date)), transaction_id "
            "FROM transaction_legs) WHERE club IS NOT NULL GROUP BY club, season"
        ).fetchall()
    }
    last = conn.execute("SELECT max(year(txn_date)) FROM transaction_legs").fetchone()[0]  # type: ignore[index]
    out["missing_club_seasons"] = (
        [[c, s] for s in range(FIRST_DATE.year, last + 1) for c in CLUB_IDS if (c, s) not in seen]
        if last
        else []
    )

    live = conn.execute(
        "SELECT count(DISTINCT CAST(first_observed_at AS DATE)), "
        "min(CAST(first_observed_at AS DATE)), max(CAST(first_observed_at AS DATE)) "
        "FROM transaction_legs WHERE lag_days IS NOT NULL AND lag_days <= ?",
        [LIVE_LAG_DAYS],
    ).fetchone()
    out["live_vintage"] = {
        "days": live[0],  # type: ignore[index]
        "first": str(live[1]) if live[1] else None,  # type: ignore[index]
        "last": str(live[2]) if live[2] else None,  # type: ignore[index]
    }
    bad = misses.get("base_missing", {}).get("count", 0) or misses.get("padres_missing", {}).get(
        "count", 0
    )
    out["fail"] = bool(out["coverage_gaps"] or bad)
    return out
