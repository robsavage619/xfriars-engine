"""Checks on league plate appearances: game coverage, duplicates and official totals."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import duckdb

PA_TOLERANCE = 0.001  # first value; the first iMac run is recorded in docs/evaluation.md
STATS = ("pa", "ab", "h", "doubles", "triples", "hr", "bb", "so")
OFFICIAL = {"h": "hits", "doubles": "doubles", "triples": "triples", "hr": "hr", "bb": "bb",
            "so": "so", "pa": "pa", "ab": "ab"}  # fmt: skip


def games(
    conn: duckdb.DuckDBPyConnection, season: int, through: date | None = None
) -> dict[str, Any]:
    """Scheduled regular-season finals against pitched games, compared by game ID."""
    end = through or date.max
    sched = {
        r[0]: (str(r[1]), r[2], r[3])
        for r in conn.execute(
            "SELECT game_pk, game_date, home_team_abbr, away_team_abbr FROM game_schedule "
            "WHERE season = ? AND game_type = 'R' AND status = 'F' AND game_date <= ?",
            [season, end],
        ).fetchall()
    }
    have = {
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT game_pk FROM statcast_all_pitches WHERE season = ? "
            "AND game_type = 'R' AND CAST(game_date AS DATE) <= ?",
            [season, end],
        ).fetchall()
    }
    missing = sorted(set(sched) - have)
    extra = sorted(have - set(sched))
    return {
        "scheduled": len(sched),
        "pitched": len(have),
        "missing": [[g, *sched[g]] for g in missing[:20]],
        "missing_count": len(missing),
        "extra": extra[:20],
        "extra_count": len(extra),
    }


def pitch_integrity(
    conn: duckdb.DuckDBPyConnection, season: int, through: date | None = None
) -> dict[str, Any]:
    """Duplicate pitch keys, at-bats with no ending event and events off the last pitch."""
    end = through or date.max
    where = "season = ? AND game_type = 'R' AND CAST(game_date AS DATE) <= ?"
    dups = conn.execute(
        f"SELECT count(*) - count(DISTINCT (game_pk, at_bat_number, pitch_number)) "
        f"FROM statcast_all_pitches WHERE {where}",
        [season, end],
    ).fetchone()
    abs_total = conn.execute(
        f"SELECT count(DISTINCT (game_pk, at_bat_number)) FROM statcast_all_pitches WHERE {where}",
        [season, end],
    ).fetchone()
    pas = conn.execute(
        "SELECT count(*) FROM league_plate_appearances WHERE season = ? AND game_type = 'R' "
        "AND game_date <= ?",
        [season, end],
    ).fetchone()
    off_last = conn.execute(
        f"SELECT count(*) FROM (SELECT events, pitch_number, max(pitch_number) OVER "
        f"(PARTITION BY game_pk, at_bat_number) mx FROM statcast_all_pitches WHERE {where}) "
        f"WHERE events IS NOT NULL AND pitch_number < mx",
        [season, end],
    ).fetchone()
    a, p = (abs_total or (0,))[0], (pas or (0,))[0]
    return {
        "duplicate_pitch_keys": (dups or (0,))[0],
        "at_bats": a,
        "completed": p,
        "incomplete_at_bats": a - p,
        "events_off_last_pitch": (off_last or (0,))[0],
    }


def reconcile(
    conn: duckdb.DuckDBPyConnection, season: int, through: date | None = None
) -> dict[str, Any]:
    """Derived season totals per batter against ``player_season_batting``."""
    try:
        ing = conn.execute(
            "SELECT max(CAST(ingested_at AS DATE)) FROM player_season_batting WHERE season = ?",
            [season],
        ).fetchone()
    except duckdb.CatalogException:
        return {"status": "player_season_batting does not exist"}
    if ing is None or ing[0] is None:
        return {"status": "no official totals for the season"}
    cut = ing[0] - timedelta(days=1)
    if through and through < cut:
        cut = through
    cols = ", ".join(f"coalesce(sum({s}), 0)" for s in STATS)
    derived = {
        r[0]: r[1:]
        for r in conn.execute(
            f"SELECT batter, {cols} FROM league_hitter_days WHERE season = ? AND game_type = 'R' "
            f"AND game_date <= ? GROUP BY batter",
            [season, cut],
        ).fetchall()
    }
    ocols = ", ".join(f"coalesce(sum({OFFICIAL[s]}), 0)" for s in STATS)
    official = {
        r[0]: r[1:]
        for r in conn.execute(
            f"SELECT player_id, {ocols} FROM player_season_batting WHERE season = ? "
            f"GROUP BY player_id",
            [season],
        ).fetchall()
    }
    ids = sorted(set(derived) | set(official))
    zero = (0,) * len(STATS)
    exact, diffs, totals = 0, {s: 0 for s in STATS}, {"derived": 0, "official": 0}
    worst: list[tuple[int, int, int, int]] = []
    for pid in ids:
        d, o = derived.get(pid, zero), official.get(pid, zero)
        if d == o:
            exact += 1
        for i, s in enumerate(STATS):
            diffs[s] += abs(d[i] - o[i])
        totals["derived"] += d[0]
        totals["official"] += o[0]
        if d[0] != o[0]:
            worst.append((abs(d[0] - o[0]), pid, d[0], o[0]))
    worst.sort(reverse=True)
    ratio = abs(totals["derived"] - totals["official"]) / max(totals["official"], 1)
    return {
        "through": str(cut),
        "batters": len(ids),
        "exact_matches": exact,
        "league_pa": totals,
        "league_pa_gap_ratio": round(ratio, 6),
        "sum_abs_diff": diffs,
        "largest_pa_differences": [
            {"player_id": p, "derived": d, "official": o} for _, p, d, o in worst[:10]
        ],
    }


def check(
    conn: duckdb.DuckDBPyConnection, season: int, through: date | None = None
) -> dict[str, Any]:
    """All checks for a season. Writes nothing. ``fail`` is true on the conditions in design.md."""
    g = games(conn, season, through)
    integrity = pitch_integrity(conn, season, through)
    rec = reconcile(conn, season, through)
    fail = bool(
        g["missing_count"]
        or g["extra_count"]
        or integrity["duplicate_pitch_keys"]
        or rec.get("league_pa_gap_ratio", 0) > PA_TOLERANCE
    )
    return {"season": season, "games": g, "pitches": integrity, "reconcile": rec, "fail": fail}


def append_checks(
    conn: duckdb.DuckDBPyConnection, start: date, end: date
) -> dict[str, dict[str, Any]]:
    """The two checks the nightly append records for the days it covered."""
    sched = {
        r[0]
        for r in conn.execute(
            "SELECT game_pk FROM game_schedule WHERE game_type = 'R' AND status = 'F' "
            "AND game_date BETWEEN ? AND ?",
            [start, end],
        ).fetchall()
    }
    have = {
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT game_pk FROM statcast_all_pitches WHERE game_type = 'R' "
            "AND CAST(game_date AS DATE) BETWEEN ? AND ?",
            [start, end],
        ).fetchall()
    }
    missing = sorted(sched - have)
    if have and not sched:
        complete = {"ok": False, "detail": "unverifiable: pitches but no schedule rows"}
    else:
        detail = f"missing {missing[:10]}" if missing else f"{len(sched)} scheduled finals present"
        complete = {"ok": not missing, "detail": detail}
    dups = conn.execute(
        "SELECT count(*) - count(DISTINCT (game_pk, at_bat_number, pitch_number)) "
        "FROM statcast_all_pitches WHERE CAST(game_date AS DATE) BETWEEN ? AND ?",
        [start, end],
    ).fetchone()
    n = (dups or (0,))[0]
    return {
        "games_complete": complete,
        "no_duplicates": {"ok": n == 0, "detail": f"{n} duplicate pitch keys"},
    }
