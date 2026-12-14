"""Pregame reliever availability, frozen before first pitch. Append only."""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from padres_analytics.study import absence

if TYPE_CHECKING:
    import duckdb

MAX_SNAPSHOT_AGE_HOURS = 30.0
ROLE_DAYS = 30
COLUMNS = (
    "game_date", "club_id", "player_id", "state", "reason", "source", "source_observed_at",
    "cutoff", "role", "pitches_d1", "pitches_d2", "pitches_d3", "appearances_7d", "pitches_7d",
    "days_rest", "frozen_at",
)  # fmt: skip


class HindsightError(ValueError):
    """The freeze would use information from after the games began."""


def _snapshot(
    conn: duckdb.DuckDBPyConnection, club: int, kind: str, cutoff: datetime
) -> tuple[str, datetime, dict[int, str]] | None:
    row = conn.execute(
        "SELECT snapshot_id, captured_at FROM roster_snapshots WHERE team_id = ? "
        "AND roster_type = ? AND captured_at <= ? ORDER BY captured_at DESC LIMIT 1",
        [club, kind, cutoff],
    ).fetchone()
    if row is None or (cutoff - row[1]) > timedelta(hours=MAX_SNAPSHOT_AGE_HOURS):
        return None
    players = conn.execute(
        "SELECT player_id, position_code FROM roster_snapshot_players WHERE snapshot_id = ?",
        [row[0]],
    ).fetchall()
    return row[0], row[1], {p: c for p, c in players}


def _workload(
    conn: duckdb.DuckDBPyConnection, game_date: date, pitchers: set[int]
) -> dict[int, dict[str, Any]]:
    """Per pitcher, from pitches dated before game_date only."""
    rows = conn.execute(
        """
        WITH starters AS (
            SELECT game_pk, inning_topbot,
                   arg_min(pitcher, at_bat_number * 1000 + pitch_number) AS p
            FROM statcast_all_pitches
            WHERE CAST(game_date AS DATE) >= ? AND CAST(game_date AS DATE) < ?
            GROUP BY game_pk, inning_topbot
        )
        SELECT sp.pitcher, CAST(sp.game_date AS DATE) AS game_date, sp.game_pk, count(*) AS n,
               bool_or(st.p = sp.pitcher) AS started
        FROM statcast_all_pitches sp
        LEFT JOIN starters st ON st.game_pk = sp.game_pk AND st.inning_topbot = sp.inning_topbot
        WHERE CAST(sp.game_date AS DATE) >= ? AND CAST(sp.game_date AS DATE) < ?
        GROUP BY sp.pitcher, CAST(sp.game_date AS DATE), sp.game_pk
        """,
        [game_date - timedelta(days=ROLE_DAYS), game_date] * 2,
    ).fetchall()
    games: dict[int, list[tuple[date, int, bool]]] = defaultdict(list)
    for pitcher, day, _pk, n, started in rows:
        if pitcher in pitchers:
            games[pitcher].append((day, n, bool(started)))
    out: dict[int, dict[str, Any]] = {}
    for p in pitchers:
        g = games.get(p, [])
        by_day = defaultdict(int)
        for day, n, _ in g:
            by_day[(game_date - day).days] += n
        week = [x for x in g if (game_date - x[0]).days <= 7]
        out[p] = {
            "role": "unused" if not g else "starter" if any(x[2] for x in g) else "reliever",
            "pitches_d1": by_day[1],
            "pitches_d2": by_day[2],
            "pitches_d3": by_day[3],
            "appearances_7d": len(week),
            "pitches_7d": sum(x[1] for x in week),
            "days_rest": (game_date - max(x[0] for x in g)).days if g else None,
        }
    return out


def freeze(
    conn: duckdb.DuckDBPyConnection,
    game_date: date,
    cutoff: datetime,
    available_reports: dict[int, tuple[str, datetime]] | None = None,
    frozen_at: datetime | None = None,
) -> dict[str, Any]:
    """Write the pregame state of every 40-man pitcher for clubs playing on game_date.

    Args:
        conn: Padres database connection.
        game_date: The day of the games.
        cutoff: Only information observed at or before this time is used.
        available_reports: Optional player id to (source, observed time) for attributed
            reports of availability, which make a pitcher confirmed_available.
        frozen_at: Write time. Defaults to now.

    Raises:
        HindsightError: When the cutoff is after game_date or any game that day is final.
    """
    if cutoff.date() > game_date:
        raise HindsightError(f"cutoff {cutoff} is after game date {game_date}")
    games = conn.execute(
        "SELECT home_team_id, away_team_id, status FROM game_schedule WHERE game_date = ?",
        [game_date],
    ).fetchall()
    if any(g[2] == "F" for g in games):
        raise HindsightError(f"games on {game_date} are already final")
    clubs = sorted({t for g in games for t in g[:2] if t is not None})
    if not clubs:
        return {"game_date": game_date.isoformat(), "clubs": 0, "rows": 0, "unverified": []}
    stamp = frozen_at or datetime.now()
    absent: dict[int, dict[str, Any]] = {}
    for e in absence.episodes(conn, cutoff.date(), "known")["episodes"]:
        if e["status"] == "superseded" or e["start_observed_at"] > cutoff:
            continue
        if e["end_observed_at"] is None or e["end_observed_at"] > cutoff:
            absent[e["player_id"]] = e
    rows: list[list[Any]] = []
    unverified: list[int] = []
    pending: list[tuple[int, int, str, str | None, str, datetime | None]] = []
    for club in clubs:
        full, active = (
            _snapshot(conn, club, "40Man", cutoff),
            _snapshot(conn, club, "active", cutoff),
        )
        if full is None or active is None:
            unverified.append(club)
            continue
        for pid, pos in full[2].items():
            if pos != "P":
                continue
            ep = absent.get(pid)
            if ep:
                state, reason, src, seen = (
                    "confirmed_unavailable", "injured_list", "transactions", ep["start_observed_at"]
                )  # fmt: skip
            elif pid not in active[2]:
                state, reason, src, seen = (
                    "confirmed_unavailable", "not_on_active_roster", active[0], active[1]
                )  # fmt: skip
            elif available_reports and pid in available_reports:
                state, reason = "confirmed_available", "reported_available"
                src, seen = available_reports[pid]
            else:
                state, reason, src, seen = "unknown", "active_roster", active[0], active[1]
            pending.append((club, pid, state, reason, src, seen))
    load = _workload(conn, game_date, {p[1] for p in pending})
    for club, pid, state, reason, src, seen in pending:
        w = load[pid]
        rows.append([game_date, club, pid, state, reason, src, seen, cutoff, w["role"],
                     w["pitches_d1"], w["pitches_d2"], w["pitches_d3"], w["appearances_7d"],
                     w["pitches_7d"], w["days_rest"], stamp])  # fmt: skip
    if rows:
        conn.executemany(
            f"INSERT INTO availability_freezes ({', '.join(COLUMNS)}) "
            f"VALUES ({', '.join('?' * len(COLUMNS))})",
            rows,
        )
    return {
        "game_date": game_date.isoformat(),
        "freeze_id": uuid.uuid4().hex[:12],
        "clubs": len(clubs),
        "rows": len(rows),
        "unverified": unverified,
    }


def report(conn: duckdb.DuckDBPyConnection, game_date: date) -> dict[str, Any]:
    """Verified fraction by club and role from the newest freeze for game_date."""
    rows = conn.execute(
        """
        SELECT club_id, role, state, count(*) FROM availability_freezes
        WHERE game_date = ? AND frozen_at = (
            SELECT max(frozen_at) FROM availability_freezes WHERE game_date = ?)
        GROUP BY ALL ORDER BY club_id, role, state
        """,
        [game_date, game_date],
    ).fetchall()
    cells: dict[tuple[int, str], dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for club, role, state, n in rows:
        cells[(club, role)][state] += n
    out = []
    for (club, role), c in cells.items():
        total = sum(c.values())
        confirmed = c["confirmed_available"] + c["confirmed_unavailable"]
        out.append({"club_id": club, "role": role, "pitchers": total, **c,
                    "verified_fraction": round(confirmed / total, 4)})  # fmt: skip
    return {"game_date": game_date.isoformat(), "cells": out}
