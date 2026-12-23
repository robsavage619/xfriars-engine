"""Grade recorded on-base forecasts from the plate appearances that came after them.

A chance is counted the way the forecast was made: at-bats, walks and hit batters. Sacrifices,
catcher interference and trips cut short by a runner's out are left out, so this is not the
official on-base percentage. The count stops at the horizon even in the middle of a game.

A missing game would quietly push the horizon later, so nothing is graded until every game
through the date asked is final and has pitch data.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

import duckdb

from padres_analytics.study.forecast_ledger import Ledger, baseball_day

NEVER_PLAYED = ("C", "D")  # cancelled, postponed


class GradingError(ValueError):
    """The games on file are not complete enough to grade anything."""


def _require_complete(conn: duckdb.DuckDBPyConnection, season: int, through: date) -> None:
    # A postponed game keeps its first date on the schedule but its pitches carry the day it was
    # played, so look for its pitches on any day.
    row = conn.execute(
        """
        SELECT count(*), CAST(max(ingested_at) AS DATE),
               count(*) FILTER (WHERE status IS DISTINCT FROM 'F'
                                AND NOT coalesce(list_contains(?, status), false)),
               count(*) FILTER (WHERE status = 'F' AND game_pk NOT IN (
                   SELECT game_pk FROM statcast_all_pitches
                   WHERE season = ? AND game_type = 'R' AND game_pk IS NOT NULL))
        FROM game_schedule WHERE season = ? AND game_type = 'R' AND game_date <= ?
        """,
        [list(NEVER_PLAYED), season, season, through],
    ).fetchone()
    scheduled, refreshed, unfinished, missing = row or (0, None, 0, 0)
    if not scheduled:
        raise GradingError(f"no schedule on file for {season}")
    # The schedule holds finished games only, so an old one cannot show what is missing.
    if refreshed is None or refreshed <= through:
        raise GradingError(f"the {season} schedule was last refreshed {refreshed}: sync it first")
    if unfinished:
        raise GradingError(f"{unfinished} games through {through} are not final on the schedule")
    if missing:
        raise GradingError(f"{missing} final games have no pitch data")


def _chances(
    conn: duckdb.DuckDBPyConnection, pid: int, after: date, until: date
) -> list[tuple[int, date, bool]]:
    """``(game, day, reached)`` for each chance after ``after`` through ``until``, in order."""
    # ponytail: no start time on file, so a doubleheader goes by game id; add one if it matters.
    return conn.execute(
        """
        SELECT game_pk, game_date, events IN ('single', 'double', 'triple', 'home_run',
                                              'walk', 'intent_walk', 'hit_by_pitch')
        FROM league_plate_appearances
        WHERE batter = ? AND game_type = 'R' AND game_date > ? AND game_date <= ?
          AND (is_ab OR events IN ('walk', 'intent_walk', 'hit_by_pitch'))
        ORDER BY game_date, game_pk, at_bat_number
        """,
        [pid, after, until],
    ).fetchall()


def _disagreements(
    conn: duckdb.DuckDBPyConnection,
    pid: int,
    after: date,
    until: date,
    chances: list[tuple[int, date, bool]],
) -> list[int]:
    """Games where his official log, when there is one, shows other totals."""
    try:
        log = conn.execute(
            "SELECT game_pk, sum(ab + bb + hbp), sum(hits + bb + hbp) FROM player_game_batting "
            "WHERE player_id = ? AND game_date > ? AND game_date <= ? GROUP BY 1",
            [pid, after, until],
        ).fetchall()
    except duckdb.CatalogException:
        return []
    seen: dict[int, list[int]] = {}
    for game, _, reached in chances:
        total = seen.setdefault(game, [0, 0])
        total[0] += 1
        total[1] += reached
    return sorted(g for g, pa, reached in log if seen.get(g, [0, 0]) != [pa, reached])


def grade_due(
    ledger: Ledger,
    conn: duckdb.DuckDBPyConnection,
    through: date,
    snapshot_sha256: str,
    now: datetime,
) -> dict[str, Any]:
    """Grade every forecast whose horizon is full or whose time is up.

    Safe to repeat: an unchanged result adds nothing and a changed one is added as a correction.

    Args:
        ledger: The forecast record.
        conn: Read connection to the store.
        through: Last day whose games count.
        snapshot_sha256: Hash of the store.
        now: The clock.

    Returns:
        Counts graded and still waiting, and each forecast refused with the games in dispute.

    Raises:
        GradingError: If a game through ``through`` is missing or not final. Nothing is written.
    """
    if through >= baseball_day(now):
        raise GradingError("through must be a day that is over")
    calls = [
        r["data"]
        for r in ledger.lines()
        if r["event"] == "forecast" and r["data"]["prediction"] is not None
    ]
    made = {c["record_id"]: baseball_day(datetime.fromisoformat(c["made_at"])) for c in calls}
    for season in sorted({day.year for day in made.values() if day < through}):
        _require_complete(conn, season, min(through, date(season, 12, 31)))
    graded, waiting, refused = 0, 0, []
    for call in calls:
        day, last_day = made[call["record_id"]], date.fromisoformat(call["matures_when"])
        until, n = min(through, last_day), call["horizon"]["n"]
        every = _chances(conn, call["subject_id"], day, until)
        chances = every[:n]
        if len(chances) < n and through < last_day:
            waiting += 1
            continue
        # Past the horizon the log no longer matters, so compare only through its last day.
        end = chances[-1][1] if len(chances) == n else until
        used = [c for c in every if c[1] <= end]
        if bad := _disagreements(conn, call["subject_id"], day, end, used):
            refused.append(
                {"record_id": call["record_id"], "subject_id": call["subject_id"], "games": bad}
            )
            continue
        ledger.grade(
            call["record_id"],
            pa=len(chances),
            reached=sum(c[2] for c in chances),
            first_game=chances[0][1] if chances else None,
            data_through=through,
            snapshot_sha256=snapshot_sha256,
            now=now,
        )
        graded += 1
    return {"graded": graded, "waiting": waiting, "refused": refused}
