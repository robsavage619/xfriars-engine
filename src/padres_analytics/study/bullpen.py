"""As-of bullpen packet: the staff state at a cutoff, with gaps stated, never filled."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import duckdb

VERSION = 1
ROSTER_MAX_AGE_HOURS = 36
PLAYED = ("Final", "Completed")
PLACED = re.compile(
    r"\b(placed|transferred)\b.*\b(injured list|disabled list)\b", re.IGNORECASE | re.DOTALL
)
ACTIVATED = re.compile(
    r"\b(activated|reinstated|returned)\b.*\b(injured list|disabled list)\b",
    re.IGNORECASE | re.DOTALL,
)
STATUSES = ("pass", "fail", "not_run")


def _stamp(value: str) -> datetime:
    if not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", value):
        raise ValueError("as-of must be UTC ISO 8601 ending in Z")
    return datetime.fromisoformat(value[:-1])


def outs(innings: str | None) -> int:
    """Convert a box-score innings string such as "1.2" to outs."""
    whole, _, part = (innings or "0.0").partition(".")
    return int(whole) * 3 + int(part or 0)


def canonical(packet: dict[str, Any]) -> bytes:
    """Serialize one packet to its stable byte form."""
    text = json.dumps(packet, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return text.encode() + b"\n"


def sha256(packet: dict[str, Any]) -> str:
    """Hash the stable byte form, which is what a replay evidence row cites."""
    return hashlib.sha256(canonical(packet)).hexdigest()


def build_packet(
    *,
    team_id: int,
    as_of: str,
    vintage: str,
    schedule: list[dict[str, Any]],
    team_games: list[dict[str, Any]],
    lines: list[dict[str, Any]],
    roster: list[dict[str, Any]],
    transactions: list[dict[str, Any]],
    proofs: dict[str, str],
    schema_version: int | None,
    excluded: dict[str, dict[str, Any]],
    roster_source: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the packet from rows already filtered to what the vintage allows.

    Args:
        team_id: MLB team ID.
        as_of: Cutoff, UTC ISO 8601 ending in Z.
        vintage: "live" or "retrospective".
        schedule: Series games in order: game_pk, date, opponent, venue, status.
        team_games: The team's played games in the prior 7 days: game_pk, date.
        lines: Pitching lines: game_pk, player_id, date, pitches, innings.
        roster: Roster rows: player_id, position_code, from a snapshot. Empty if unknown.
        roster_source: Snapshot id, hash, capture time and max age, when a roster was used.
        transactions: Rows: id, date, description, player_ids.
        proofs: Check ID to pass, fail or not_run.
        schema_version: Stored schema version, or None.
        excluded: Per-source counts of rows left out, by reason.

    Returns:
        The packet. No clock, I/O or randomness.
    """
    day = _stamp(as_of).date()
    if vintage not in ("live", "retrospective"):
        raise ValueError("vintage must be live or retrospective")
    if any(v not in STATUSES for v in proofs.values()):
        raise ValueError("proof status must be pass, fail or not_run")
    seen: dict[tuple[int, int], dict[str, Any]] = {}
    for ln in lines:
        seen.setdefault((ln["game_pk"], ln["player_id"]), ln)
    played: dict[str, int] = {}
    for g in team_games:
        played[g["date"]] = played.get(g["date"], 0) + 1
    logged = {ln["date"] for ln in seen.values()}
    roster_known = bool(roster)
    ids = sorted({r["player_id"] for r in roster if r["position_code"] in ("P", "TWP")})
    notes = {"workload_incomplete_dates": [], "roster_unknown": not roster_known}
    days = [(day - timedelta(days=k)).isoformat() for k in range(1, 8)]
    for d in days:
        if d in played and d not in logged:
            notes["workload_incomplete_dates"].append(d)
    workload = {}
    for pid in ids:
        mine = [ln for ln in seen.values() if ln["player_id"] == pid]
        row_outs: list[int | None] = []
        row_pitches: list[int | None] = []
        appeared = []
        for d in days:
            if d not in played or d in notes["workload_incomplete_dates"]:
                row_outs.append(None)
                row_pitches.append(None)
                appeared.append(False)
                continue
            today = [ln for ln in mine if ln["date"] == d]
            row_outs.append(sum(outs(ln["innings"]) for ln in today))
            row_pitches.append(sum(int(ln["pitches"] or 0) for ln in today))
            appeared.append(bool(today))
        run = 0
        for hit in appeared:
            if not hit:
                break
            run += 1
        workload[str(pid)] = {
            "outs": row_outs,
            "pitches": row_pitches,
            "consecutive_days": run,
            "appearances_7d": sum(appeared),
        }
    state: dict[int, tuple[str, int, str]] = {}
    for t in sorted(transactions, key=lambda r: (r["date"], r["id"])):
        text = t["description"] or ""
        kind = "placed" if PLACED.search(text) else "activated" if ACTIVATED.search(text) else None
        if kind:
            for pid in t["player_ids"] or []:
                state[pid] = (kind, t["id"], t["date"])
    availability = {}
    for pid in ids:
        kind, tid, when = state.get(pid, (None, None, None))
        if kind == "placed":
            availability[str(pid)] = {
                "state": "confirmed_unavailable",
                "source": f"mlb_transactions/{tid}",
                "observed": when,
                "reason": "injured list placement",
            }
        else:
            availability[str(pid)] = {
                "state": "unknown",
                "source": f"mlb_transactions/{tid}" if tid else None,
                "observed": when,
                "reason": "activated" if kind else "no dated status record",
            }
    notes["unknown_availability"] = [p for p in ids if availability[str(p)]["state"] == "unknown"]
    notes["excluded"] = excluded
    complete = roster_known and all(v == "pass" for v in proofs.values())
    return {
        "version": VERSION,
        "team_id": team_id,
        "as_of": as_of,
        "vintage": vintage if vintage == "live" else "retrospective, unvalidated",
        "schedule": schedule,
        "pitchers": ids,
        "roster": "known" if roster_known else "unknown",
        "workload": workload,
        "availability": availability,
        "missingness": notes,
        "proofs": [{"id": k, "status": proofs[k]} for k in sorted(proofs)],
        "sources": {"schema_version": schema_version, **(roster_source or {})},
        "complete": complete,
    }


def _day(value: Any) -> str:
    return value.isoformat() if isinstance(value, date) else str(value)[:10]


def load_inputs(
    conn: duckdb.DuckDBPyConnection,
    team_id: int,
    as_of: str,
    games: list[int],
    vintage: str,
    proofs: dict[str, str],
) -> dict[str, Any]:
    """Read the rows the vintage allows and count what it leaves out."""
    cutoff = _stamp(as_of)
    day = cutoff.date()
    start = day - timedelta(days=7)
    live = vintage == "live"
    excluded: dict[str, dict[str, Any]] = {}

    def keep(name: str, rows: list[Any], when: int, ingested: int) -> list[Any]:
        out = []
        counts = {"late_ingested": 0}
        for r in rows:
            if date.fromisoformat(_day(r[when])) >= day:
                continue
            if live and (r[ingested] is None or r[ingested] > cutoff):
                counts["late_ingested"] += 1
            else:
                out.append(r)
        excluded[name] = counts
        return out

    sched = []
    for pk in games:
        row = conn.execute(
            "SELECT game_pk, game_date, game_type, status, home_team_id, away_team_id, "
            "venue_id, ingested_at FROM game_schedule WHERE game_pk = ?",
            [pk],
        ).fetchone()
        if row is None or row[2] != "R" or date.fromisoformat(_day(row[1])) < day:
            raise ValueError(f"Game {pk} is not a regular-season game on or after as-of")
        if live and (row[7] is None or row[7] > cutoff):
            raise ValueError(f"Game {pk} was not known at as-of")
        if team_id not in (row[4], row[5]):
            raise ValueError(f"Game {pk} does not involve team {team_id}")
        sched.append(
            {
                "game_pk": row[0],
                "date": _day(row[1]),
                "opponent": row[5] if row[4] == team_id else row[4],
                "venue": row[6],
                "status": row[3],
            }
        )
    games_rows = conn.execute(
        "SELECT game_pk, game_date, status, ingested_at FROM game_schedule "
        "WHERE game_type = 'R' AND (home_team_id = ? OR away_team_id = ?) "
        "AND game_date >= ? AND game_date < ?",
        [team_id, team_id, start, day],
    ).fetchall()
    team_games = [
        {"game_pk": r[0], "date": _day(r[1])}
        for r in keep("game_schedule", games_rows, 1, 3)
        if str(r[2]).startswith(PLAYED)
    ]
    log_rows = conn.execute(
        "SELECT game_pk, player_id, game_date, "
        "json_extract_string(stats_json, '$.numberOfPitches'), "
        "json_extract_string(stats_json, '$.inningsPitched'), ingested_at "
        "FROM player_game_logs WHERE team_id = ? AND group_type = 'pitching' "
        "AND game_date >= ?",
        [team_id, start],
    ).fetchall()
    lines = [
        {"game_pk": r[0], "player_id": r[1], "date": _day(r[2]), "pitches": r[3], "innings": r[4]}
        for r in keep("player_game_logs", log_rows, 2, 5)
        if _day(r[2]) >= start.isoformat()
    ]
    roster: list[dict[str, Any]] = []
    roster_source: dict[str, Any] = {}
    if live:
        from padres_analytics.ingest.roster_snapshots import eligible

        snap, why = eligible(conn, team_id, cutoff, ROSTER_MAX_AGE_HOURS)
        if snap:
            roster = [
                {"player_id": p["player_id"], "position_code": p["position_code"]}
                for p in snap["players"]
            ]
            roster_source = {
                "roster_snapshot_id": snap["snapshot_id"],
                "roster_sha256": snap["sha256"],
                "roster_captured_at": snap["captured_at"],
                "roster_max_age_hours": ROSTER_MAX_AGE_HOURS,
            }
        else:
            excluded["roster_snapshots"] = why
    tx_rows = conn.execute(
        "SELECT transaction_id, transaction_date, description, player_ids, ingested_at "
        "FROM mlb_transactions WHERE team_id = ?",
        [team_id],
    ).fetchall()
    transactions = [
        {"id": r[0], "date": _day(r[1]), "description": r[2], "player_ids": list(r[3] or [])}
        for r in keep("mlb_transactions", tx_rows, 1, 4)
    ]
    version = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()
    return {
        "team_id": team_id,
        "as_of": as_of,
        "vintage": vintage,
        "schedule": sched,
        "team_games": team_games,
        "lines": lines,
        "roster": roster,
        "roster_source": roster_source,
        "transactions": transactions,
        "proofs": proofs,
        "schema_version": version[0] if version else None,
        "excluded": excluded,
    }


def build(
    conn: duckdb.DuckDBPyConnection,
    team_id: int,
    as_of: str,
    games: list[int],
    vintage: str,
    proofs: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Build a packet from the database."""
    return build_packet(**load_inputs(conn, team_id, as_of, games, vintage, proofs or {}))


def write(path: Path, packet: dict[str, Any]) -> None:
    """Publish atomically. An identical file is reused. A different one is never replaced."""
    publish(path, canonical(packet))


def publish(path: Path, data: bytes) -> None:
    """Atomically create path, reusing identical bytes and refusing different ones."""
    with NamedTemporaryFile(dir=path.parent) as tmp:
        tmp.write(data)
        tmp.flush()
        try:
            path.hardlink_to(tmp.name)
        except FileExistsError:
            if path.read_bytes() != data:
                raise


def verify(conn: duckdb.DuckDBPyConnection, path: Path) -> tuple[int, list[str]]:
    """Check a stored packet against the database: 0 same, 3 changed, 4 schedule drift."""
    old = json.loads(path.read_text(encoding="utf-8"))
    drift = []
    for g in old["schedule"]:
        row = conn.execute(
            "SELECT game_date, status, home_team_id, away_team_id, venue_id "
            "FROM game_schedule WHERE game_pk = ?",
            [g["game_pk"]],
        ).fetchone()
        now = None
        if row:
            opp = row[3] if row[2] == old["team_id"] else row[2]
            now = (_day(row[0]), row[1], opp, row[4])
        if now != (g["date"], g["status"], g["opponent"], g["venue"]):
            drift.append(f"SCHEDULE_CHANGED/{g['game_pk']}")
    if drift:
        return 4, drift
    proofs = {p["id"]: p["status"] for p in old["proofs"]}
    new = build(
        conn,
        old["team_id"],
        old["as_of"],
        [g["game_pk"] for g in old["schedule"]],
        "live" if old["vintage"] == "live" else "retrospective",
        proofs,
    )
    if canonical(new) == path.read_bytes():
        return 0, []
    changed = []
    for k in sorted(set(old) | set(new)):
        if old.get(k) == new.get(k):
            continue
        a, b = old.get(k), new.get(k)
        if k == "sources" and isinstance(a, dict) and isinstance(b, dict):
            changed.extend(
                f"CHANGED/sources.{f}" for f in sorted(set(a) | set(b)) if a.get(f) != b.get(f)
            )
        else:
            changed.append(f"CHANGED/{k}")
    return 3, changed
