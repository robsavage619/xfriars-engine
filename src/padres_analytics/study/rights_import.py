"""Read-only import of the Trade Lab's contract, payroll, prospect and draft tables."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import duckdb

from padres_analytics.config import PADRES_TEAM_ID

if TYPE_CHECKING:
    from collections.abc import Callable

PAYROLL_LOW, PAYROLL_HIGH = 0.5, 1.5
TERM_KINDS = ("no_trade", "ten_and_five", "waiver_rights", "other_veto")
CONSENT_STATES = ("unknown", "confirmed_none", "confirmed_present", "disputed")

# table -> natural key columns, used to pick the newest observation per key.
KEYS = {
    "contract_years": ("source", "team_bref", "player_id", "season", "kind"),
    "team_payroll": ("team_bref", "season"),
    "prospect_evaluations": ("rank_year", "rank", "player_name"),
    "draft_signings": ("draft_year", "pick_round", "pick_number", "player_name"),
}

# A Baseball Reference club page runs from its first season to the last year of any deal, so a
# year it does not reach is a year with no deal. A Spotrac page speaks for its own season only.
_STILL_LISTED = """
    AND NOT EXISTS (
        SELECT 1 FROM (
            SELECT source, team_bref, observed_on, min(season) AS lo,
                CASE WHEN source = 'bref' THEN 9999 ELSE max(season) END AS hi
            FROM contract_years
            WHERE source IN ('bref', 'spotrac') AND observed_on <= $as_of
            GROUP BY source, team_bref, observed_on
        ) page
        WHERE page.source = t.source AND page.team_bref = t.team_bref
            AND page.observed_on > t.observed_on AND t.season BETWEEN page.lo AND page.hi
    )
"""

ALLOWED_USE = (
    "Private research use only. Spotrac and Baseball Reference contract terms, FanGraphs "
    "The Board and MLB Draft Tracker data stay out of the public site; credit the source."
)


class RightsImportError(ValueError):
    """An import refused with a stable code in front. Nothing is stored."""


def _day(value: Any) -> date:
    return value.date() if isinstance(value, datetime) else value


def _blob(rows: list[tuple[Any, ...]]) -> str:
    text = json.dumps(sorted(rows, key=repr), default=str, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def _dedupe(
    rows: list[tuple[Any, ...]],
    key: Callable[[tuple[Any, ...]], tuple[Any, ...]],
    counts: dict[str, int],
) -> list[tuple[Any, ...]]:
    seen: dict[tuple[Any, ...], tuple[Any, ...]] = {}
    for row in rows:
        if key(row) in seen:
            counts["duplicate_key"] = counts.get("duplicate_key", 0) + 1
        else:
            seen[key(row)] = row
    return list(seen.values())


def _read(src: duckdb.DuckDBPyConnection) -> dict[str, Any]:
    """Map each source table to rows shaped for the new tables, with per-table counts."""
    q = lambda sql: src.execute(sql).fetchall()  # noqa: E731
    out: dict[str, Any] = {"counts": {}, "rejected": {}}

    def contract(name: str, rows: list[tuple[Any, ...]]) -> list[Any]:
        rejected: dict[str, int] = {}
        usable = []
        for r in rows:
            if r[2] is None:
                rejected["no_player_id"] = rejected.get("no_player_id", 0) + 1
            else:
                usable.append(r)
        kept = _dedupe(usable, lambda r: (*r[:5], r[12]), rejected)
        out["counts"][name] = {"source": len(rows), "imported": len(kept)}
        out["rejected"][name] = rejected
        return kept

    spotrac = [
        # source, team_bref, player_id, season, kind, amount, option fields, terms fields, observed
        (
            "spotrac",
            r[0],
            r[1],
            r[2],
            r[3],
            r[4] if r[4] is not None else r[5],
            None,
            None,
            None,
            None,
            None,
            None,
            _day(r[6]),
        )
        for r in q(
            "SELECT team_bref, mlb_player_id, season, table_type, cap_hit, base_salary, "
            "ingested_at FROM spotrac_player_contracts"
        )
    ]
    terms = [
        (
            "spotrac_terms",
            "",
            r[0],
            r[1],
            "terms",
            r[2],
            None,
            None,
            None,
            r[3],
            r[4],
            r[5],
            _day(r[6]),
        )
        for r in q(
            "SELECT mlb_player_id, season, contract_total, contract_years, aav, "
            "free_agent_year, ingested_at FROM spotrac_contract_terms"
        )
    ]
    bref = [
        ("bref", r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], None, None, None, _day(r[8]))
        for r in q(
            "SELECT y.team_bref, p.mlb_player_id, y.season, y.kind, y.amount, y.option_type, "
            "y.option_value, y.status_if_declined, y.as_of FROM bref_contract_years y "
            "LEFT JOIN bref_contract_players p USING (team_bref, as_of, bref_id)"
        )
    ]
    keyed = []
    for name, rows in (
        ("spotrac_player_contracts", spotrac),
        ("spotrac_contract_terms", terms),
        ("bref_contract_years", bref),
    ):
        keyed += contract(name, rows)
    out["contract_years"] = keyed

    payroll = [
        (r[0], r[1], r[2], r[3], r[4], r[5], _day(r[6]))
        for r in q(
            "SELECT team_bref, season, active_payroll, dead_money, injured_payroll, "
            "total_payroll, ingested_at FROM spotrac_team_payroll"
        )
    ]
    rej: dict[str, int] = {}
    out["team_payroll"] = _dedupe(payroll, lambda r: r[:2], rej)
    out["counts"]["spotrac_team_payroll"] = {
        "source": len(payroll),
        "imported": len(out["team_payroll"]),
    }
    out["rejected"]["spotrac_team_payroll"] = rej

    prospects = [
        (r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8], _day(r[9]))
        for r in q(
            "SELECT rank_year, rank, player_name, fangraphs_player_id, org, position, fv, risk, "
            "eta, ingested_at FROM prospect_rankings"
        )
    ]
    rej = {}
    out["prospect_evaluations"] = _dedupe(prospects, lambda r: r[:3], rej)
    out["counts"]["prospect_rankings"] = {
        "source": len(prospects),
        "imported": len(out["prospect_evaluations"]),
    }
    out["rejected"]["prospect_rankings"] = rej

    draft = [
        (r[0], r[1], r[2], r[3], r[4], r[5], r[6], _day(r[7]))
        for r in q(
            "SELECT draft_year, pick_round, pick_number, player_name, mlb_player_id, "
            "signing_bonus, team_id, ingested_at FROM draft_picks"
        )
    ]
    rej = {}
    named = [r for r in draft if r[3] is not None]
    if len(named) < len(draft):
        rej["no_player_name"] = len(draft) - len(named)
    out["draft_signings"] = _dedupe(named, lambda r: r[:4], rej)
    out["counts"]["draft_picks"] = {"source": len(draft), "imported": len(out["draft_signings"])}
    out["rejected"]["draft_picks"] = rej

    ratios: dict[str, float] = {}
    for team, season, summed, active in q(
        "SELECT p.team_bref, p.season, SUM(p.cap_hit), t.active_payroll "
        "FROM spotrac_player_contracts p JOIN spotrac_team_payroll t USING (team_bref, season) "
        "WHERE p.table_type = 'active' GROUP BY p.team_bref, p.season, t.active_payroll"
    ):
        if active and summed is not None:
            ratios[f"{team}-{season}"] = round(float(summed) / float(active), 4)
    out["ratios"] = ratios
    return out


def _spans(data: dict[str, Any]) -> dict[str, list[str]]:
    spans = {}
    for table, idx in (
        ("contract_years", 12),
        ("team_payroll", 6),
        ("prospect_evaluations", 9),
        ("draft_signings", 7),
    ):
        days = [r[idx] for r in data[table]]
        spans[table] = [min(days).isoformat(), max(days).isoformat()] if days else []
    return spans


def _import_trade_lab(
    conn: duckdb.DuckDBPyConnection,
    source_db: Path,
    now: Callable[[], datetime] | None = None,
) -> dict[str, Any]:
    """Copy the Trade Lab's rights and cost tables into dated, append-only tables.

    Args:
        conn: Write-mode padres.db connection at schema v32.
        source_db: Trade Lab DuckDB file, opened read-only and never written.
        now: Clock for tests. Defaults to the current UTC time.

    Returns:
        import_id, status ("imported" or "unchanged"), table_counts, rejected, spans.

    Raises:
        RightsImportError: COUNT_MISMATCH or PAYROLL_MISMATCH. Nothing is stored.
    """
    with duckdb.connect(str(source_db), read_only=True) as src:
        data = _read(src)
    for name, c in data["counts"].items():
        lost = sum(data["rejected"][name].values())
        if c["imported"] + lost != c["source"]:
            raise RightsImportError(f"COUNT_MISMATCH: {name} {c['imported']}+{lost}!={c['source']}")
    bad = {k: v for k, v in data["ratios"].items() if not PAYROLL_LOW <= v <= PAYROLL_HIGH}
    if bad:
        raise RightsImportError(f"PAYROLL_MISMATCH: {json.dumps(bad, sort_keys=True)}")

    tables = ("contract_years", "team_payroll", "prospect_evaluations", "draft_signings")
    hashes = {t: _blob(data[t]) for t in tables}
    last = conn.execute(
        "SELECT import_id, table_hashes FROM rights_imports ORDER BY imported_at DESC LIMIT 1"
    ).fetchone()
    summary = {
        "table_counts": data["counts"],
        "rejected": data["rejected"],
        "spans": _spans(data),
    }
    if last and json.loads(last[1]) == hashes:
        return {"import_id": last[0], "status": "unchanged", **summary}

    import_id = str(uuid.uuid4())
    stamp = (now or (lambda: datetime.now(UTC)))().replace(tzinfo=None)
    conn.execute("BEGIN")
    try:
        conn.execute(
            "INSERT INTO rights_imports VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                import_id,
                stamp,
                str(source_db),
                json.dumps(data["counts"], sort_keys=True),
                json.dumps(hashes, sort_keys=True),
                json.dumps(data["rejected"], sort_keys=True),
                json.dumps(data["ratios"], sort_keys=True),
                json.dumps(summary["spans"], sort_keys=True),
            ],
        )
        for table, width in (
            ("contract_years", 13),
            ("team_payroll", 7),
            ("prospect_evaluations", 10),
            ("draft_signings", 8),
        ):
            marks = ",".join("?" * (width + 1))
            conn.executemany(
                f"INSERT INTO {table} VALUES ({marks})",
                [[import_id, *row] for row in data[table]],
            )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return {"import_id": import_id, "status": "imported", **summary}


def import_trade_lab(
    conn: duckdb.DuckDBPyConnection,
    source_db: Path,
    now: Callable[[], datetime] | None = None,
) -> dict[str, Any]:
    """Run the import and record its provenance. See ``_import_trade_lab`` for the rules."""
    from padres_analytics.ingest.runs import record_run

    with record_run(conn, "lab/rights-import", note=str(source_db)) as run:
        out = _import_trade_lab(conn, source_db, now)
        spans = [d for v in out["spans"].values() for d in v]
        stat = source_db.stat()
        run["source_version"] = f"{source_db.name} {stat.st_size} bytes mtime {int(stat.st_mtime)}"
        if spans:
            run["coverage_start"] = date.fromisoformat(min(spans))
            run["coverage_through"] = date.fromisoformat(max(spans))
        run["counts"] = {"status": out["status"], "tables": out["table_counts"],
                         "rejected": out["rejected"]}  # fmt: skip
        run["checks"] = {
            "counts_match": {"ok": True, "detail": "imported plus rejected equals source"},
            "payroll_in_band": {"ok": True, "detail": f"{PAYROLL_LOW}..{PAYROLL_HIGH}"},
        }
        row = conn.execute(
            "SELECT table_hashes FROM rights_imports WHERE import_id = ?", [out["import_id"]]
        ).fetchone()
        run["content_sha256"] = hashlib.sha256((row[0] if row else "").encode()).hexdigest()
    return out


def known_as_of(conn: duckdb.DuckDBPyConnection, table: str, as_of: date) -> list[dict[str, Any]]:
    """Rows observed on or before as_of, newest observation per natural key.

    A contract row is dropped once its club's newer page no longer lists it: the player was
    traded, or the salary was settled under another heading. A page speaks only for the seasons
    it covers, so older seasons that a page has rolled past stay.

    Args:
        conn: padres.db connection.
        table: One of KEYS.
        as_of: Required. There is no default, so a caller must name the decision date.

    Returns:
        Row dicts. Empty when nothing was observed by that date; the latest import is never
        substituted.
    """
    if table not in KEYS:
        raise ValueError(f"unknown table {table!r}")
    keys = ", ".join(KEYS[table])
    cur = conn.execute(
        f"SELECT t.* FROM {table} t JOIN rights_imports i USING (import_id) "
        f"WHERE t.observed_on <= $as_of "
        f"{_STILL_LISTED if table == 'contract_years' else ''} "
        f"QUALIFY row_number() OVER (PARTITION BY {keys} "
        f"ORDER BY t.observed_on DESC, i.imported_at DESC) = 1",
        {"as_of": as_of},
    )
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row, strict=True)) for row in cur.fetchall()]


def consent_state(
    conn: duckdb.DuckDBPyConnection, player_id: int, term_kind: str, as_of: datetime
) -> str:
    """The newest recorded consent state at as_of, or "unknown" when none or it has expired."""
    if term_kind not in TERM_KINDS:
        raise ValueError(f"unknown term kind {term_kind!r}")
    row = conn.execute(
        "SELECT state, valid_through FROM consent_terms WHERE player_id = ? AND term_kind = ? "
        "AND recorded_at <= ? ORDER BY recorded_at DESC LIMIT 1",
        [player_id, term_kind, as_of],
    ).fetchone()
    if row is None or (row[1] is not None and _day(as_of) > row[1]):
        return "unknown"
    return row[0]


def coverage(conn: duckdb.DuckDBPyConnection, as_of: date | None = None) -> dict[str, Any]:
    """Counts for the newest roster snapshot against the newest import. Writes nothing."""
    last = conn.execute(
        "SELECT import_id, imported_at, spans, rejected FROM rights_imports "
        "ORDER BY imported_at DESC LIMIT 1"
    ).fetchone()
    if last is None:
        return {"import": None, "note": "no import yet"}
    out: dict[str, Any] = {
        "import": {"import_id": last[0], "imported_at": str(last[1])},
        "spans": json.loads(last[2]),
        "rejected": json.loads(last[3]),
    }
    if as_of is not None:
        out["known_as_of"] = {t: len(known_as_of(conn, t, as_of)) for t in KEYS}
        out["nothing_observed_by"] = [t for t, n in out["known_as_of"].items() if n == 0]
    snap = conn.execute(
        "SELECT snapshot_id FROM roster_snapshots WHERE team_id = ? "
        "ORDER BY captured_at DESC LIMIT 1",
        [PADRES_TEAM_ID],
    ).fetchone()
    if snap is None:
        out["roster"] = "no roster snapshot"
        return out
    ids = conn.execute(
        "SELECT player_id, player_name FROM roster_snapshot_players WHERE snapshot_id = ?",
        [snap[0]],
    ).fetchall()
    pid = [r[0] for r in ids]
    names = [r[1] for r in ids]
    iid = last[0]

    def n(sql: str, args: list[Any]) -> int:
        return conn.execute(sql, args).fetchone()[0]  # type: ignore[index]

    out["roster"] = {
        "players": len(ids),
        "with_contract_row": n(
            "SELECT COUNT(DISTINCT player_id) FROM contract_years WHERE import_id = ? "
            "AND list_contains(?, player_id)",
            [iid, pid],
        ),
        "with_option_state": n(
            "SELECT COUNT(DISTINCT player_id) FROM contract_years WHERE import_id = ? "
            "AND source = 'bref' AND list_contains(?, player_id)",
            [iid, pid],
        ),
        "with_option_row": n(
            "SELECT COUNT(DISTINCT player_id) FROM contract_years WHERE import_id = ? "
            "AND option_type IS NOT NULL AND list_contains(?, player_id)",
            [iid, pid],
        ),
        "with_confirmed_consent": n(
            "SELECT COUNT(DISTINCT player_id) FROM consent_terms WHERE state "
            "IN ('confirmed_none','confirmed_present') AND list_contains(?, player_id)",
            [pid],
        ),
        "consent_confirmed_by_term": {
            term: n(
                "SELECT COUNT(DISTINCT player_id) FROM consent_terms WHERE term_kind = ? AND "
                "state IN ('confirmed_none','confirmed_present') AND list_contains(?, player_id)",
                [term, pid],
            )
            for term in TERM_KINDS
        },
        "with_draft_record": n(
            "SELECT COUNT(DISTINCT player_id) FROM draft_signings WHERE import_id = ? "
            "AND list_contains(?, player_id)",
            [iid, pid],
        ),
        "with_prospect_record": n(
            "SELECT COUNT(DISTINCT player_name) FROM prospect_evaluations WHERE import_id = ? "
            "AND list_contains(?, player_name)",
            [iid, names],
        ),
    }
    return out
