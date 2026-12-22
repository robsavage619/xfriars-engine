"""League transaction legs with two clocks: when a move took effect and when we knew of it.

``transaction_legs`` holds every version of a leg the feed has shown, once each.
``transaction_leg_events`` holds what a version row cannot say: that the feed went back to an
earlier version (``restated``) or stopped returning a leg (``withdrawn``). A leg's state at any
moment is its newest observation by then, so an old answer never moves when a correction lands.

:func:`legs_as_of` is the one read. ``effective_by`` is baseball time, ``known_at`` is ours.
"""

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
# A response missing more of the stored window than this is read as cut short, not as withdrawals.
MAX_WITHDRAWN = 5
MAX_WITHDRAWN_SHARE = 0.05
# A window this far under the quietest earlier year is a feed problem, not a quiet week.
QUIET_SHARE = 0.25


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


# Newest observation of each leg by a moment (NULL for now). Event rows settle a tie: they are
# only ever written about a version already held.
_STATE = """
    WITH seen AS (
        SELECT transaction_id, leg_index, payload_sha256,
            first_observed_at AS seen_at, 'seen' AS event, 0 AS seq
        FROM transaction_legs
        {events}
    )
    SELECT * FROM seen WHERE seen_at < coalesce($known::TIMESTAMP, 'infinity'::TIMESTAMP)
    QUALIFY row_number() OVER (PARTITION BY transaction_id, leg_index
        ORDER BY seen_at DESC, seq DESC, payload_sha256) = 1
"""


_EVENTS = """UNION ALL
        SELECT transaction_id, leg_index, payload_sha256, observed_at, event, seq
        FROM transaction_leg_events"""


def _state_sql(conn: duckdb.DuckDBPyConnection) -> str:
    """The state query for this store. A copy older than schema v50 has no event rows to read."""
    held = _table_exists(conn, "transaction_leg_events")
    return _STATE.format(events=_EVENTS if held else "")


def current_legs_sql(conn: duckdb.DuckDBPyConnection) -> str:
    """A subquery giving the live, newest version of every leg, for SQL that filters it."""
    state = _state_sql(conn).replace("$known", "NULL")
    return (
        f"(SELECT l.* FROM transaction_legs l JOIN ({state}) s "
        "USING (transaction_id, leg_index, payload_sha256) WHERE s.event <> 'withdrawn')"
    )


def _log(
    conn: duckdb.DuckDBPyConnection, keys: list[tuple[int, int, str]], at: list[datetime], what: str
) -> None:
    row = conn.execute("SELECT coalesce(max(seq), 0) FROM transaction_leg_events").fetchone()
    start = (row[0] if row else 0) + 1
    if keys:
        conn.executemany(
            "INSERT INTO transaction_leg_events VALUES (?, ?, ?, ?, ?, ?)",
            [[start + i, *k, t, what] for i, (k, t) in enumerate(zip(keys, at, strict=True))],
        )


def _store(
    conn: duckdb.DuckDBPyConnection,
    legs: list[dict[str, Any]],
    observed: dict[tuple[int, int, str], datetime] | datetime,
    via: str,
) -> tuple[int, int, int]:
    """Insert unseen versions and log returns to a seen one. Returns (new, changed, held)."""
    ids = sorted({leg["transaction_id"] for leg in legs})
    have: set[tuple[int, int, str]] = set()
    state: dict[tuple[int, int], tuple[str, datetime, str]] = {}
    now_sql = _state_sql(conn)
    for i in range(0, len(ids), 5000):
        chunk = ids[i : i + 5000]
        have.update(
            conn.execute(
                "SELECT transaction_id, leg_index, payload_sha256 FROM transaction_legs "
                "WHERE transaction_id IN (SELECT unnest(?))",
                [chunk],
            ).fetchall()
        )
        for tid, idx, h, at, event in conn.execute(
            f"SELECT transaction_id, leg_index, payload_sha256, seen_at, event FROM ({now_sql}) "
            "WHERE transaction_id IN (SELECT unnest($ids))",
            {"known": None, "ids": chunk},
        ).fetchall():
            state[(tid, idx)] = (h, at, event)
    rows, changed, held = [], 0, 0
    restated: list[tuple[int, int, str]] = []
    restated_at: list[datetime] = []
    for leg in legs:
        key = (leg["transaction_id"], leg["leg_index"], leg["payload_sha256"])
        at = observed if isinstance(observed, datetime) else observed[key]
        now = state.get(key[:2])
        if key in have:
            held += 1
            # The feed is back on a version it had left. An older import cannot say so.
            if now and (now[0] != key[2] or now[2] == "withdrawn") and at >= now[1]:
                restated.append(key)
                restated_at.append(at)
                state[key[:2]] = (key[2], at, "restated")
                changed += 1
            continue
        have.add(key)
        if now:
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
    _log(conn, restated, restated_at, "restated")
    return len(rows), changed, held


def _absent(
    conn: duckdb.DuckDBPyConnection, lo: date, hi: date, legs: list[dict[str, Any]]
) -> tuple[list[tuple[int, int, str]], int]:
    """Live legs dated inside the window that the response did not return, and the live count.

    The feed selects on the transaction date, and a transaction has one, so a leg dated inside
    the window that a whole response omits is gone from the feed.
    """
    live = [
        (x["transaction_id"], x["leg_index"], x["payload_sha256"])
        for x in legs_as_of(conn)
        if x["txn_date"] and lo <= x["txn_date"] <= hi
    ]
    got = {(leg["transaction_id"], leg["leg_index"]) for leg in legs}
    return sorted(k for k in live if k[:2] not in got), len(live)


def usual_low(conn: duckdb.DuckDBPyConnection, lo: date, hi: date) -> int | None:
    """Fewest legs dated in the same calendar window in any earlier year the store covers.

    None when fewer than three earlier years are held, because then nothing says what is usual.
    """
    days = (hi - lo).days
    counts = []
    for year in range(FIRST_DATE.year, lo.year):
        try:
            start = lo.replace(year=year)
        except ValueError:  # February 29
            start = date(year, 2, 28)
        counts.append((start, start + timedelta(days=days)))
    if not counts:
        return None
    rows = conn.execute(
        "SELECT w.a, count(t.transaction_id) FROM (SELECT unnest($a::DATE[]) AS a, "
        "unnest($b::DATE[]) AS b) w JOIN transaction_loads l ON l.status = 'ok' "
        "AND l.start_date <= w.a AND l.end_date >= w.b "
        "LEFT JOIN transaction_legs t ON t.txn_date BETWEEN w.a AND w.b "
        "GROUP BY w.a, l.load_id",
        {"a": [a for a, _ in counts], "b": [b for _, b in counts]},
    ).fetchall()
    by_year = {a: n for a, n in rows}
    return min(by_year.values()) if len(by_year) >= 3 else None


def _too_few(conn: duckdb.DuckDBPyConnection, lo: date, hi: date, got: int) -> str | None:
    """Why a window's row count cannot be a whole answer, or None when it can."""
    low = usual_low(conn, lo, hi)
    if low is not None:
        # Under 20 rows in the quietest year, zero can happen: Christmas week, not a failure.
        if low >= 20 and got < QUIET_SHARE * low:
            return f"{lo}..{hi} returned {got} rows; the fewest in an earlier year is {low}"
        return None
    in_season = date(lo.year, 3, 15) <= lo and hi <= date(hi.year, 10, 5)
    if got == 0 and in_season and (hi - lo).days >= 2:
        return f"{lo}..{hi} returned 0 rows during the season"
    return None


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
    """Fetch league-wide legs window by window, store what is new and record what is gone.

    A leg the feed no longer returns is withdrawn, but only on a whole answer for its window. A
    response that is empty over stored legs, drops too many of them, or is far below any earlier
    year is stored as ``suspect``: its rows are kept, nothing is withdrawn, the window stays an
    open coverage gap and the run is not complete.

    Raises:
        LegsError: BAD_RANGE when end is in the future or start before 2010-01-01.
    """
    today = today or _now().date()
    if end > today or start < FIRST_DATE or start > end:
        raise LegsError(f"BAD_RANGE: {start}..{end} (today {today}, first {FIRST_DATE})")
    results, failed, hashes = [], [], []
    suspect: list[str] = []
    withdrawn_total = 0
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
                gone, live = _absent(conn, lo, hi, indexed)
                why = _too_few(conn, lo, hi, len(legs))
                if gone and not legs:
                    why = f"{lo}..{hi} returned 0 rows over {live} stored legs"
                elif len(gone) > max(MAX_WITHDRAWN, MAX_WITHDRAWN_SHARE * live):
                    why = f"{lo}..{hi} omits {len(gone)} of {live} stored legs"
                new, changed, held = _store(conn, indexed, at, "stats_api")
                if why:
                    ids = ", ".join(str(k[0]) for k in gone[:10])
                    suspect.append(why + (f" (transactions {ids})" if ids else ""))
                else:
                    _log(conn, gone, [at] * len(gone), "withdrawn")
                    withdrawn_total += len(gone)
                status = "suspect" if why else "ok"
                _record_load(
                    conn, "api", lo, hi, at, (len(legs), new, changed), status, "stats_api"
                )
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            hashes.extend(indexed)
            results.append({"start": lo.isoformat(), "end": hi.isoformat(), "rows": len(legs),
                            "new": new, "changed": changed, "held": held,
                            "withdrawn": 0 if why else len(gone), "suspect": why})  # fmt: skip
        fetched = sum(r["rows"] for r in results)
        new_total = sum(r["new"] for r in results)
        held_total = sum(r["held"] for r in results)
        run["rows_written"] = new_total
        run["source_version"] = "statsapi.mlb.com/api/v1/transactions"
        if results:
            run["coverage_start"] = date.fromisoformat(results[0]["start"])
            run["coverage_through"] = date.fromisoformat(results[-1]["end"])
        run["counts"] = {"fetched": fetched, "new": new_total, "held": held_total,
                         "withdrawn": withdrawn_total, "failed_windows": len(failed),
                         "suspect_windows": len(suspect)}  # fmt: skip
        run["checks"] = {
            "every_window_ok": {"ok": not failed, "detail": ", ".join(failed) or "all windows"},
            "every_window_whole": {
                "ok": not suspect,
                "detail": "; ".join(suspect) or f"{withdrawn_total} legs withdrawn upstream",
            },
            "fetched_equals_new_plus_held": {
                "ok": fetched == new_total + held_total,
                "detail": f"{fetched} vs {new_total}+{held_total}",
            },
        }
        run["content_sha256"] = _content_hash(hashes)
    return {"windows": results, "failed": failed, "suspect": suspect}


def _moment(value: date | datetime | None) -> datetime | None:
    """Exclusive upper bound: the end of a day, or just after an exact time."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value + timedelta(microseconds=1)
    return datetime.combine(value, datetime.min.time()) + timedelta(days=1)


def legs_as_of(
    conn: duckdb.DuckDBPyConnection,
    *,
    effective_by: date | None = None,
    known_at: date | datetime | None = None,
) -> list[dict[str, Any]]:
    """Every live leg, on two separate clocks.

    The version is settled first, from what had been observed by ``known_at``; only then is its
    own effective date compared. A move corrected to a later date is therefore not read at its
    old one, and a withdrawn leg is not read at all.

    Args:
        conn: Padres database connection.
        effective_by: Keep legs effective (else dated) on or before this day.
        known_at: Use only what this lab had observed by the end of this day, or by this exact
            time. None reads everything known now. Before :func:`first_known` this is empty,
            which means unknown, not that nothing happened.
    """
    cur = conn.execute(
        f"SELECT l.*, s.seen_at AS version_observed_at FROM transaction_legs l "
        f"JOIN ({_state_sql(conn)}) s "
        "USING (transaction_id, leg_index, payload_sha256) WHERE s.event <> 'withdrawn' "
        "AND COALESCE(l.effective_date, l.txn_date) <= coalesce($day::DATE, 'infinity'::DATE)",
        {"known": _moment(known_at), "day": effective_by},
    )
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row, strict=True)) for row in cur.fetchall()]


def first_known(conn: duckdb.DuckDBPyConnection) -> date | None:
    """The first day this lab observed any leg. No known-basis answer exists before it."""
    row = conn.execute("SELECT CAST(min(first_observed_at) AS DATE) FROM transaction_legs")
    got = row.fetchone()
    return got[0] if got else None


def basis_note(conn: duckdb.DuckDBPyConnection, as_of: date, basis: str) -> dict[str, Any]:
    """What an as-of answer on this basis can claim, to print beside it.

    ``dated`` says what had taken effect by the day, in the feed's present wording. ``known``
    says what this lab had seen by the day, so it can answer only from the first observation on.
    """
    since = first_known(conn)
    can = basis == "dated" or (since is not None and as_of >= since)
    if basis == "dated":
        text = f"Moves effective by {as_of}, as the feed words them now; not what was known then."
    elif can:
        text = f"Moves this lab had observed by {as_of}."
    else:
        text = (
            f"Unanswerable: this lab first observed a transaction on {since}. "
            "Ask on the dated basis, which gives effective dates only."
        )
    return {
        "basis": basis,
        "as_of": str(as_of),
        "known_from": str(since) if since else None,
        "answerable": can,
        "note": text,
    }


def dated_by(conn: duckdb.DuckDBPyConnection, as_of: date) -> list[dict[str, Any]]:
    """Legs effective by as_of, in the version known now. Hindsight: corrections show."""
    return legs_as_of(conn, effective_by=as_of)


def known_by(conn: duckdb.DuckDBPyConnection, as_of: date) -> list[dict[str, Any]]:
    """Legs this lab had observed by the end of as_of, in the version it held then."""
    return legs_as_of(conn, known_at=as_of)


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
