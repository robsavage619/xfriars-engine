"""Operational metrics, table backup and the restore rehearsal."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import time
from contextlib import ExitStack
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable
    from contextlib import AbstractContextManager

    import duckdb

logger = logging.getLogger(__name__)

SNAPSHOT_STALE = timedelta(hours=36)
BACKUP_STALE = timedelta(hours=48)
FEED_STALE = timedelta(hours=48)
FEEDS = {
    "milb_daily": "SELECT max(fetched_at) FROM milb_loads WHERE status = 'ok'",
    "league_transactions": "SELECT max(fetched_at) FROM transaction_loads WHERE status = 'ok'",
}
# the minor-league loader stamps machine-local wall time; the others stamp UTC
LOCAL_CLOCK_FEEDS = frozenset({"milb_daily"})
RUN_NAME = re.compile(r"^\d{8}-\d{6}$")
DRIFT_WINDOW = 30
DRIFT_MIN_ROWS = 30
PADRES = 135

_KEEP = """
availability_freezes batting_stance_daily board_cards board_leads consent_terms contract_years
corrections decision_dependencies discovery_ledger draft_signings evidence_manifest
history_known_disagreements hypothesis_log hypothesis_queue ingest_runs learned_priors
learning_runs milb_clubs milb_hitting_days milb_loads milb_pitching_days pitcher_body_daily
post_metrics predictions prospect_evaluations research_deliveries research_jobs research_ledger
research_state review_verdicts rights_imports roster_snapshot_players roster_snapshots standings
team_rosters schema_version scoring_attempts sealed_outcomes stat_candidates studio_jobs
study_dossiers team_payroll transaction_leg_events transaction_legs transaction_loads tweet_drafts
xw_allowlist xw_lahman_rejections
""".split()  # noqa: SIM905
_REBUILD = """
batting_stance game_box game_schedule game_win_probability
league_pitcher_sample
league_pitching_constants league_window_batting live_pitches milb_batting mlb_leaders
mlb_transactions mlb_transactions_league player_game_batting player_season_batting
player_season_pitching
people_register pitch_league_percentiles
player_game_logs player_season_stats team_franchise_seed
""".split()  # noqa: SIM905
REBUILDABLE_PREFIXES = ("lahman_", "negro_league_", "retrosheet_", "statcast_")


def is_backup(table: str) -> bool:
    """True for a table whose contents cannot be refetched or rebuilt."""
    return table in _KEEP or table.startswith("lab_") or table.endswith("_xw")


def is_rebuildable(table: str) -> bool:
    """True for raw history and feed tables that reload from public sources."""
    return table in _REBUILD or (
        table.startswith(REBUILDABLE_PREFIXES) and not table.endswith("_xw")
    )


class OpsError(ValueError):
    """A backup or rehearsal request broke a rule; nothing was written."""


def _age_hours(then: datetime, now: datetime) -> float:
    return round((now - then).total_seconds() / 3600, 2)


def _as_utc(local_naive: datetime) -> datetime:
    """Machine-local naive wall time as naive UTC, honoring the offset in force then."""
    return local_naive.astimezone(UTC).replace(tzinfo=None)


def _due(conn: duckdb.DuckDBPyConnection, today: date) -> dict[str, Any]:
    """Unresolved decisions past their verdict's due date, and open predictions due by today."""
    decisions = []
    for did, qid, verdict in conn.execute(
        """SELECT decision_id, question_id, verdict FROM (
               SELECT *, row_number() OVER (PARTITION BY decision_id ORDER BY revision DESC) rn
               FROM lab_decisions)
           WHERE rn = 1 AND status <> 'resolved' AND verdict IS NOT NULL ORDER BY decision_id"""
    ).fetchall():
        due = str(json.loads(verdict).get("due_date") or "")[:10]
        if due and date.fromisoformat(due) <= today:
            decisions.append({"decision_id": did, "due_date": due, "question_id": qid})
    n, oldest = conn.execute(
        "SELECT count(*), min(resolves_by) FROM predictions "
        "WHERE outcome = 'open' AND resolves_by <= ?",
        [today],
    ).fetchone() or (0, None)
    return {"decisions": decisions, "predictions": {"open_and_due": n, "oldest_due": oldest}}


def _drift(conn: duckdb.DuckDBPyConnection) -> list[dict[str, Any]]:
    out = []
    for set_id, method, top in conn.execute(
        "SELECT set_id, method, max(as_of) FROM lab_scored GROUP BY 1, 2 ORDER BY 1, 2"
    ).fetchall():
        rows = []
        for lo, hi in ((0, DRIFT_WINDOW), (DRIFT_WINDOW, 2 * DRIFT_WINDOW)):
            r = conn.execute(
                "SELECT count(*), avg(predicted - observed) FROM lab_scored "
                "WHERE set_id = ? AND method = ? AND as_of <= ? - to_days(?) "
                "AND as_of > ? - to_days(?)",
                [set_id, method, top, lo, top, hi],
            ).fetchone()
            rows.append(r or (0, None))
        (n_new, b_new), (n_old, b_old) = rows
        entry: dict[str, Any] = {"set_id": set_id, "method": method,
                                 "recent_rows": n_new, "prior_rows": n_old}  # fmt: skip
        if min(n_new, n_old) < DRIFT_MIN_ROWS:
            entry.update(change=None, reason=f"under {DRIFT_MIN_ROWS} rows in a window")
        else:
            entry.update(recent_bias=b_new, prior_bias=b_old, change=b_new - b_old)
        out.append(entry)
    return out


def metrics(conn: duckdb.DuckDBPyConnection, now: datetime | None = None) -> dict[str, Any]:
    """Snapshot and feed freshness, failed runs, research, oldest decision, drift, halt reasons."""
    from padres_analytics.research import ledger

    now = now or datetime.now(UTC).replace(tzinfo=None)
    snap = conn.execute(
        "SELECT snapshot_id, captured_at FROM roster_snapshots WHERE team_id = ? "
        "AND roster_type = '40Man' AND player_count > 0 ORDER BY captured_at DESC LIMIT 1",
        [PADRES],
    ).fetchone()
    snapshot = {"snapshot_id": snap[0], "captured_at": snap[1],
                "age_hours": _age_hours(snap[1], now)} if snap else None  # fmt: skip
    failed = [
        {"source": s, "finished_at": f}
        for s, f in conn.execute(
            """SELECT source, finished_at FROM (
                   SELECT source, finished_at, complete,
                          row_number() OVER (PARTITION BY source ORDER BY started_at DESC) rn
                   FROM ingest_runs WHERE started_at >= ?)
               WHERE rn = 1 AND NOT complete AND finished_at IS NOT NULL ORDER BY source""",
            [now - timedelta(days=7)],
        ).fetchall()
    ]
    oldest = conn.execute(
        """WITH l AS (SELECT decision_id, status, row_number() OVER
                      (PARTITION BY decision_id ORDER BY revision DESC) rn FROM lab_decisions),
                f AS (SELECT decision_id, min(recorded_at) first_at FROM lab_decisions GROUP BY 1)
           SELECT l.decision_id, l.status, f.first_at FROM l JOIN f USING (decision_id)
           WHERE rn = 1 AND status <> 'resolved' ORDER BY first_at, decision_id LIMIT 1"""
    ).fetchone()
    research = ledger.status(conn)
    halt = []
    flags = []
    feeds: dict[str, Any] = {}
    for name, sql in FEEDS.items():
        row = conn.execute(sql).fetchone()
        last = row[0] if row else None
        if last is None:
            feeds[name] = {"last_ok_load": None, "age_hours": None}
            flags.append(f"feed_never_loaded/{name}")
            continue
        utc = _as_utc(last) if name in LOCAL_CLOCK_FEEDS else last
        feeds[name] = {"last_ok_load": last, "age_hours": _age_hours(utc, now)}
        if now - utc > FEED_STALE:
            halt.append(f"feed_stale/{name}")
    if snapshot is None:
        halt.append("snapshot_missing")
    elif now - snap[1] > SNAPSHOT_STALE:  # type: ignore[index]
        halt.append("snapshot_stale")
    good = conn.execute(
        "SELECT max(recorded_at) FROM lab_restore_rehearsals WHERE verdict = 'pass'"
    ).fetchone()
    if not good or good[0] is None:
        halt.append("backup_missing")
    elif now - good[0] > BACKUP_STALE:
        halt.append("backup_stale")
    halt += [f"failed_run/{f['source']}" for f in failed if str(f["source"]).startswith("lab/")]
    if research.get("halt"):
        halt.append(f"research_halt/{research['halt']}")
    return {
        "as_of": now,
        "snapshot": snapshot,
        "failed_runs": failed,
        "feeds": feeds,
        "research": research,
        "oldest_unresolved_decision": (
            {
                "decision_id": oldest[0],
                "status": oldest[1],
                "first_recorded": oldest[2],
                "age_days": round((now - oldest[2]).total_seconds() / 86400, 2),
            }
            if oldest
            else None
        ),
        "drift": _drift(conn),
        "due": _due(conn, now.date()),
        "flags": sorted(flags),
        "halt": sorted(halt),
    }


def _tables(conn: duckdb.DuckDBPyConnection) -> list[str]:
    return [
        r[0]
        for r in conn.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'main' "
            "AND table_type = 'BASE TABLE' ORDER BY 1"
        ).fetchall()
    ]


def fingerprint(conn: duckdb.DuckDBPyConnection, table: str) -> tuple[int, str]:
    """Row count and an order-independent content hash, with columns sorted by name."""
    cols = sorted(
        conn.execute(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_schema = 'main' AND table_name = ?",
            [table],
        ).fetchall()
    )
    # DuckDB's float compression does not keep the sign of a zero; adding zero drops it.
    row = ", ".join(
        f'"{name}" + 0.0 AS "{name}"' if kind in ("DOUBLE", "FLOAT") else f'"{name}"'
        for name, kind in cols
    )
    names = ", ".join(f'"{name}"' for name, _ in cols)
    hashed = f"coalesce(sum(hash(CAST(ROW({names}) AS VARCHAR))::HUGEINT), 0)"
    n, h = conn.execute(
        f'SELECT count(*), {hashed} FROM (SELECT {row} FROM "{table}")'
    ).fetchone() or (0, 0)
    return int(n), str(h)


def _sha_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _plain(path: Path) -> str:
    text = str(path)
    if "'" in text or ";" in text:
        raise OpsError("the backup path may not contain a quote or semicolon")
    return text


def restore_statements(backup_dir: Path) -> list[str]:
    """Return restore.sql's statements pointed at ``backup_dir``, wherever the backup now lives."""
    text = (backup_dir / "restore.sql").read_text()
    m = re.search(r"read_parquet\('([^']*)/[^'/]*\.parquet'\)", text)
    if m:
        text = text.replace(m.group(1), _plain(backup_dir.resolve()))
    return [ln for ln in text.splitlines() if ln.strip()]


def _fk_depth(conn: duckdb.DuckDBPyConnection) -> dict[str, int]:
    """Each table's distance from a table with no foreign keys (parents are 0)."""
    refs: dict[str, set[str]] = {}
    for child, parent in conn.execute(
        "SELECT table_name, referenced_table FROM duckdb_constraints() "
        "WHERE constraint_type = 'FOREIGN KEY' AND referenced_table IS NOT NULL"
    ).fetchall():
        refs.setdefault(child, set()).add(parent)
    depth: dict[str, int] = {}

    def walk(table: str, seen: frozenset[str]) -> int:
        if table in depth:
            return depth[table]
        parents = refs.get(table, set()) - seen - {table}
        depth[table] = 1 + max((walk(p, seen | {table}) for p in parents), default=-1)
        return depth[table]

    for t in set(refs) | {p for ps in refs.values() for p in ps}:
        walk(t, frozenset())
    return depth


_TABLE_IN_STMT = re.compile(
    r'^(?:CREATE TABLE IF NOT EXISTS|ALTER TABLE|DELETE FROM|INSERT INTO) "([^"]+)"'
)


def restore(conn: duckdb.DuckDBPyConnection, backup_dir: Path) -> int:
    """Run a backup's restore script in an order that respects foreign keys.

    Creates and alters every table first, then deletes children before parents, then
    inserts parents before children, so a restore over a populated database works.

    Returns:
        The number of statements run.
    """
    stmts = restore_statements(backup_dir)
    for s in stmts:
        if s.startswith(("CREATE TABLE", "ALTER TABLE")):
            conn.execute(s)
    depth = _fk_depth(conn)

    def table_of(stmt: str) -> str:
        m = _TABLE_IN_STMT.match(stmt)
        return m.group(1) if m else ""

    deletes = sorted(
        (s for s in stmts if s.startswith("DELETE")), key=lambda s: -depth.get(table_of(s), 0)
    )
    inserts = sorted(
        (s for s in stmts if s.startswith("INSERT")), key=lambda s: depth.get(table_of(s), 0)
    )
    for s in deletes + inserts:
        conn.execute(s)
    return len(stmts)


def _create_statement(
    conn: duckdb.DuckDBPyConnection, table: str, columns: list[tuple[str, str]]
) -> str:
    """One-line CREATE TABLE IF NOT EXISTS that keeps the table's primary key.

    A table made with ``CREATE TABLE AS`` has no key, and an ingest's ``ON CONFLICT`` then fails.
    """
    cols = ", ".join(f'"{c}" {k}' for c, k in columns)
    key = conn.execute(
        "SELECT constraint_column_names FROM duckdb_constraints() "
        "WHERE schema_name = 'main' AND table_name = ? AND constraint_type = 'PRIMARY KEY'",
        [table],
    ).fetchone()
    if key:
        cols += ", PRIMARY KEY (" + ", ".join(f'"{c}"' for c in key[0]) + ")"
    return f'CREATE TABLE IF NOT EXISTS "{table}" ({cols});'


def backup(
    conn: duckdb.DuckDBPyConnection, out_dir: Path, now: datetime | None = None
) -> dict[str, Any]:
    """Write one parquet file per irreplaceable table, a restore script and a manifest."""
    now = now or datetime.now(UTC).replace(tzinfo=None)
    out_dir = out_dir.resolve()
    if out_dir.exists() and any(out_dir.iterdir()):
        raise OpsError(f"{out_dir} is not empty")
    present = _tables(conn)
    unknown = [t for t in present if not is_backup(t) and not is_rebuildable(t)]
    if unknown:
        raise OpsError(f"tables with no backup decision: {unknown}")
    out_dir.mkdir(parents=True, exist_ok=True)
    tables: dict[str, Any] = {}
    sql = []
    for t in (t for t in present if is_backup(t)):
        file = out_dir / f"{t}.parquet"
        conn.execute(f"COPY \"{t}\" TO '{_plain(file)}' (FORMAT PARQUET)")
        rows, fp = fingerprint(conn, t)
        tables[t] = {"rows": rows, "fingerprint": fp, "sha256": _sha_file(file),
                     "bytes": file.stat().st_size}  # fmt: skip
        columns = conn.execute(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_schema = 'main' AND table_name = ? ORDER BY ordinal_position",
            [t],
        ).fetchall()
        sql.append(_create_statement(conn, t, columns))
        for col, kind in columns:
            sql.append(f'ALTER TABLE "{t}" ADD COLUMN IF NOT EXISTS "{col}" {kind};')
        load = f"INSERT INTO \"{t}\" BY NAME SELECT * FROM read_parquet('{_plain(file)}');"
        sql += [f'DELETE FROM "{t}";', load]
    (out_dir / "restore.sql").write_text("\n".join(sql) + "\n")
    version = conn.execute("SELECT max(version) FROM schema_version").fetchone()
    manifest = {"created_at": now.isoformat(), "schema_version": version[0] if version else None,
                "rebuildable_not_saved": [t for t in present if is_rebuildable(t)],
                "tables": tables}  # fmt: skip
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True))
    return {"dir": str(out_dir), "tables": len(tables),
            "rows": sum(v["rows"] for v in tables.values()),
            "bytes": sum(v["bytes"] for v in tables.values())}  # fmt: skip


def rehearse_restore(backup_dir: Path, scratch: Path) -> dict[str, Any]:
    """Rebuild every backed-up table into a new scratch database and compare to the manifest."""
    import duckdb

    from padres_analytics.storage.schemas import initialize

    if scratch.exists():
        raise OpsError(f"{scratch} already exists")
    mfile = backup_dir / "manifest.json"
    if not mfile.exists():
        raise OpsError(f"no manifest in {backup_dir}")
    manifest = json.loads(mfile.read_text())
    problems: list[str] = []
    start = time.monotonic()
    for t, meta in manifest["tables"].items():
        f = backup_dir / f"{t}.parquet"
        if not f.exists():
            problems.append(f"{t}: file missing")
        elif _sha_file(f) != meta["sha256"]:
            problems.append(f"{t}: file changed since backup")
    if not problems:
        conn = duckdb.connect(str(scratch))
        try:
            initialize(conn)
            restore(conn, backup_dir)
            for t, meta in manifest["tables"].items():
                rows, fp = fingerprint(conn, t)
                if (rows, fp) != (meta["rows"], meta["fingerprint"]):
                    problems.append(f"{t}: restored {rows} rows, backup had {meta['rows']}")
        except duckdb.Error as exc:
            problems.append(f"restore script failed: {exc}")
        finally:
            conn.close()
    return {
        "tables": len(manifest["tables"]),
        "rows": sum(v["rows"] for v in manifest["tables"].values()),
        "seconds": round(time.monotonic() - start, 2),
        "verdict": "fail" if problems else "pass",
        "problems": problems,
        "manifest_sha256": _sha_file(mfile),
    }


def record_rehearsal(
    conn: duckdb.DuckDBPyConnection, backup_dir: Path, result: dict[str, Any],
    now: datetime | None = None,
) -> str:  # fmt: skip
    """Store a rehearsal result and return its ID."""
    now = now or datetime.now(UTC).replace(tzinfo=None)
    rid = hashlib.sha256(f"{backup_dir}|{now.isoformat()}".encode()).hexdigest()[:16]
    conn.execute(
        "INSERT INTO lab_restore_rehearsals VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [rid, now, str(backup_dir), result["tables"], result["rows"], result["seconds"],
         result["verdict"], json.dumps(result["problems"]), result["manifest_sha256"]],
    )  # fmt: skip
    return rid


def prune(root: Path, keep: int) -> list[str]:
    """Delete all but the newest ``keep`` runs this job made; touch nothing else."""
    runs = sorted(
        d.name
        for d in root.iterdir()
        if d.is_dir() and RUN_NAME.match(d.name) and (d / "manifest.json").exists()
    )
    gone = runs[: max(len(runs) - keep, 0)]
    for name in gone:
        shutil.rmtree(root / name)
    return gone


def _open(
    stack: ExitStack,
    factory: Callable[[], AbstractContextManager[duckdb.DuckDBPyConnection]],
    tries: int,
    wait: float,
    sleep: Callable[[float], None],
) -> duckdb.DuckDBPyConnection:
    """Enter ``factory()`` on the stack, retrying while another process holds the file."""
    import duckdb

    for attempt in range(1, tries + 1):
        try:
            return stack.enter_context(factory())
        except duckdb.IOException as exc:
            logger.warning("database locked (try %d of %d): %s", attempt, tries, exc)
            if attempt == tries:
                raise OpsError(f"database still locked after {tries} tries") from exc
            sleep(wait)
    raise OpsError("no tries given")


def scheduled_run(
    read: Callable[[], AbstractContextManager[duckdb.DuckDBPyConnection]],
    write: Callable[[], AbstractContextManager[duckdb.DuckDBPyConnection]],
    root: Path,
    now: datetime | None = None,
    keep: int = 7,
    tries: int = 3,
    wait: float = 60,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Back up, rehearse the restore, store the result, then prune after a pass."""
    now = now or datetime.now(UTC).replace(tzinfo=None)
    root.mkdir(parents=True, exist_ok=True)
    run = root / now.strftime("%Y%m%d-%H%M%S")
    with ExitStack() as stack:
        info = backup(_open(stack, read, tries, wait, sleep), run, now)
    scratch = run / "scratch.db"
    result = rehearse_restore(run, scratch)
    for f in (scratch, Path(f"{scratch}.wal")):
        f.unlink(missing_ok=True)
    final = run
    if result["verdict"] != "pass":
        final = run.with_name(f"{run.name}-failed")
        run.rename(final)
    with ExitStack() as stack:
        rid = record_rehearsal(_open(stack, write, tries, wait, sleep), final, result, now)
    pruned = prune(root, keep) if result["verdict"] == "pass" else []
    return {**result, "rehearsal_id": rid, "dir": str(final), "pruned": pruned, **info}
