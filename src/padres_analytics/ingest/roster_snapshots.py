"""Append-only roster captures, so a live packet can name pitchers known before a game."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from padres_analytics.config import PADRES_TEAM_ID
from padres_analytics.ingest.league_transactions import CLUB_IDS
from padres_analytics.ingest.mlb_api import MlbApiError
from padres_analytics.ingest.runs import record_run

if TYPE_CHECKING:
    from collections.abc import Callable

    import duckdb

FIELDS = ("player_id", "player_name", "position_code", "position_name", "status", "jersey_number")


class SnapshotError(ValueError):
    """A capture refused with a stable code in front."""


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def roster_hash(players: list[dict[str, Any]]) -> str:
    """SHA-256 of the players sorted by id, as canonical JSON."""
    rows = sorted(
        ({k: p.get(k) for k in FIELDS} for p in players), key=lambda r: int(r["player_id"] or 0)
    )
    blob = json.dumps(rows, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode()).hexdigest()


def capture(
    conn: duckdb.DuckDBPyConnection,
    team_id: int = PADRES_TEAM_ID,
    roster_type: str = "40Man",
    players: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Store today's roster as a new immutable snapshot stamped with the clock now.

    Args:
        conn: Write-mode padres.db connection.
        team_id: MLB team id.
        roster_type: Roster type to fetch.
        players: Roster rows. Fetched live when omitted. Tests pass rows in.

    Returns:
        snapshot_id, captured_at, player_count and sha256.

    Raises:
        SnapshotError: EMPTY_ROSTER or DUPLICATE_PLAYER. Nothing is stored.
    """
    if players is None:
        from padres_analytics.ingest.mlb_api import MlbStatsClient

        with MlbStatsClient() as client:
            players = client.roster(team_id, None, roster_type)
    if not players:
        raise SnapshotError(f"EMPTY_ROSTER: no {roster_type} players for team {team_id}")
    ids = [p["player_id"] for p in players]
    if None in ids or len(set(ids)) != len(ids):
        raise SnapshotError("DUPLICATE_PLAYER: missing or repeated player_id")
    captured = _now()
    snap = str(uuid.uuid4())
    digest = roster_hash(players)
    conn.begin()
    try:
        conn.execute(
            "INSERT INTO roster_snapshots (snapshot_id, team_id, season, roster_type, "
            "captured_at, source, player_count, sha256) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                snap,
                team_id,
                captured.year,
                roster_type,
                captured,
                f"mlb-stats-api/roster/{team_id}",
                len(players),
                digest,
            ],
        )
        for p in players:
            conn.execute(
                "INSERT INTO roster_snapshot_players VALUES (?, ?, ?, ?, ?, ?, ?)",
                [snap, *(p.get(k) for k in FIELDS)],
            )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return {
        "snapshot_id": snap,
        "captured_at": captured.isoformat(),
        "player_count": len(players),
        "sha256": digest,
    }


def listing(conn: duckdb.DuckDBPyConnection, limit: int = 10) -> list[dict[str, Any]]:
    """Newest snapshots first, with status counts."""
    rows = conn.execute(
        "SELECT snapshot_id, captured_at, player_count, sha256 FROM roster_snapshots "
        "ORDER BY captured_at DESC LIMIT ?",
        [limit],
    ).fetchall()
    out = []
    for snap, at, n, digest in rows:
        counts = dict(
            conn.execute(
                "SELECT coalesce(status, 'unknown'), count(*) FROM roster_snapshot_players "
                "WHERE snapshot_id = ? GROUP BY ALL",
                [snap],
            ).fetchall()
        )
        out.append(
            {
                "snapshot_id": snap,
                "captured_at": at.isoformat(),
                "player_count": n,
                "sha256": digest,
                "statuses": counts,
            }
        )
    return out


def age_hours(conn: duckdb.DuckDBPyConnection, now: datetime | None = None) -> float | None:
    """Hours since the newest snapshot, or None when there is none."""
    row = conn.execute("SELECT max(captured_at) FROM roster_snapshots").fetchone()
    if row is None or row[0] is None:
        return None
    return ((now or _now()) - row[0]) / timedelta(hours=1)


def eligible(
    conn: duckdb.DuckDBPyConnection, team_id: int, cutoff: datetime, max_age_hours: float
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Newest snapshot captured at or before the cutoff and fresh enough at it.

    Returns:
        The snapshot (with its players) or None, and the reason record when None.
    """
    row = conn.execute(
        "SELECT snapshot_id, captured_at, sha256 FROM roster_snapshots "
        "WHERE team_id = ? AND roster_type = '40Man' AND captured_at <= ? "
        "ORDER BY captured_at DESC LIMIT 1",
        [team_id, cutoff],
    ).fetchone()
    if row is None:
        return None, {"reason": "no_snapshot"}
    age = (cutoff - row[1]) / timedelta(hours=1)
    if age > max_age_hours:
        return None, {"reason": "stale_snapshot", "age_hours": round(age, 2)}
    players = conn.execute(
        "SELECT player_id, position_code, status FROM roster_snapshot_players "
        "WHERE snapshot_id = ? ORDER BY player_id",
        [row[0]],
    ).fetchall()
    return {
        "snapshot_id": row[0],
        "captured_at": row[1].isoformat(),
        "sha256": row[2],
        "players": [{"player_id": r[0], "position_code": r[1], "status": r[2]} for r in players],
    }, {}


ROSTER_TYPES = ("40Man", "active")


def capture_all(
    conn: duckdb.DuckDBPyConnection,
    roster_types: tuple[str, ...] = ROSTER_TYPES,
    club_ids: list[int] | None = None,
    fetch: Callable[[int, str], list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Capture every club's rosters, one immutable snapshot each, and report what failed.

    Args:
        conn: Write-mode padres.db connection.
        roster_types: Roster types to capture for each club.
        club_ids: Club IDs. Read from the teams endpoint when omitted.
        fetch: Roster source for tests. Defaults to the live client.

    Returns:
        captured (snapshot summaries) and failed (club, type, reason). A club that fails does
        not stop the others, and a missing club stays missing.
    """
    from padres_analytics.ingest.mlb_api import MlbStatsClient

    captured: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    with MlbStatsClient() as client, record_run(conn, "lab/roster-snapshot-all") as run:
        if club_ids is None:
            club_ids = client.club_ids(_now().year)
        source = fetch or (lambda team, kind: client.roster(team, None, kind))
        for club in club_ids:
            for kind in roster_types:
                try:
                    info = capture(conn, club, kind, players=source(club, kind))
                except (SnapshotError, MlbApiError) as exc:
                    failed.append({"club": club, "type": kind, "reason": str(exc)})
                    continue
                captured.append({"club": club, "type": kind, **info})
        want = len(club_ids) * len(roster_types)
        run["rows_written"] = len(captured)
        run["source_version"] = "statsapi.mlb.com/api/v1/teams/{id}/roster"
        run["coverage_start"] = run["coverage_through"] = _now().date()
        run["counts"] = {"captured": len(captured), "failed": len(failed), "expected": want}
        run["checks"] = {
            "all_clubs_captured": {
                "ok": not failed and len(captured) == want,
                "detail": f"{len(captured)} of {want}",
            }
        }
        digests = sorted(c["sha256"] for c in captured)
        run["content_sha256"] = hashlib.sha256("\n".join(digests).encode()).hexdigest()
    return {"captured": captured, "failed": failed}


def check_all(
    conn: duckdb.DuckDBPyConnection,
    max_age_hours: float,
    roster_types: tuple[str, ...] = ROSTER_TYPES,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Clubs and types with no snapshot or one older than the limit. Writes nothing."""
    newest = {
        (r[0], r[1]): r[2]
        for r in conn.execute(
            "SELECT team_id, roster_type, max(captured_at) FROM roster_snapshots GROUP BY ALL"
        ).fetchall()
    }
    stamp = now or _now()
    problems = []
    for club in CLUB_IDS:
        for kind in roster_types:
            at = newest.get((club, kind))
            age = None if at is None else (stamp - at) / timedelta(hours=1)
            if age is None or age > max_age_hours:
                problems.append({"club": club, "type": kind, "age_hours": age})
    return problems
