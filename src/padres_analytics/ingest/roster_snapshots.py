"""Append-only roster captures, so a live packet can name pitchers known before a game."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from padres_analytics.config import PADRES_TEAM_ID

if TYPE_CHECKING:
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
