"""Checks on league plate appearances: game coverage, duplicates and official totals."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import duckdb

# outcomes with no batted ball: expected statistics count them as they happened
NON_BIP = ("strikeout", "strikeout_double_play", "walk", "intent_walk", "hit_by_pitch",
           "catcher_interf", "truncated_pa")  # fmt: skip
# Statcast's event values also credit errors, fielder's choices and bunts; a season wOBA does not.
WOBA_EVENTS = ("single", "double", "triple", "home_run", "walk", "hit_by_pitch")
PUBLISHED_ROUNDING = 0.0005  # Savant publishes wOBA and xwOBA to three places
PA_TOLERANCE = 0.001  # first value; the first iMac run is recorded in docs/evaluation.md
STATS = ("pa", "ab", "h", "doubles", "triples", "hr", "bb", "so")
OFFICIAL = {"h": "hits", "doubles": "doubles", "triples": "triples", "hr": "hr", "bb": "bb",
            "so": "so", "pa": "pa", "ab": "ab"}  # fmt: skip


def games(
    conn: duckdb.DuckDBPyConnection, season: int, through: date | None = None
) -> dict[str, Any]:
    """Scheduled regular-season finals against pitched games, compared by game ID.

    A postponed game keeps its first date on the schedule while its pitches carry the day it was
    played, so ``through`` picks the games to check and the match itself ignores dates.
    """
    end = through or date.max
    finals = {
        r[0]: r[1:]
        for r in conn.execute(
            "SELECT game_pk, game_date, home_team_abbr, away_team_abbr FROM game_schedule "
            "WHERE season = ? AND game_type = 'R' AND status = 'F'",
            [season],
        ).fetchall()
    }
    played = dict(
        conn.execute(
            "SELECT game_pk, min(CAST(game_date AS DATE)) FROM statcast_all_pitches "
            "WHERE season = ? AND game_type = 'R' GROUP BY 1",
            [season],
        ).fetchall()
    )
    sched = {g: (str(day), home, away) for g, (day, home, away) in finals.items() if day <= end}
    have = {g for g, day in played.items() if day <= end}
    missing = sorted(set(sched) - set(played))
    extra = sorted(have - set(finals))
    return {
        "scheduled": len(sched),
        "pitched": len(have),
        "played_later": len((set(sched) & set(played)) - have),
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


def reconcile_players(
    conn: duckdb.DuckDBPyConnection, season: int, through: date | None = None
) -> dict[str, Any]:
    """Derived season totals per batter against ``player_season_batting``.

    Informational only: that table is built from per-team roster pulls, so a player who
    changed clubs can be missing a stint and look short. The first iMac run showed it.
    """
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


LAHMAN = {"ab": "AB", "h": "H", "doubles": '"2B"', "triples": '"3B"', "hr": "HR", "bb": "BB",
          "so": "SO", "hbp": "HBP", "sf": "SF", "sh": "SH"}  # fmt: skip


def reconcile_league(conn: duckdb.DuckDBPyConnection, season: int) -> dict[str, Any]:
    """League totals for a finished season against Lahman, which sums every stint.

    Lahman's plate appearances are AB + BB + HBP + SF + SH, so they leave out catcher
    interference; the derived side counts it, and the gap is expected to be about that size.
    """
    try:
        row = conn.execute(
            "SELECT "
            + ", ".join(f"coalesce(sum({c}), 0)" for c in LAHMAN.values())
            + " FROM lahman_batting WHERE yearID = ?",
            [season],
        ).fetchone()
    except duckdb.CatalogException:
        return {"status": "lahman_batting does not exist"}
    if row is None or not row[0]:
        return {"status": f"no Lahman rows for {season}"}
    off = dict(zip(LAHMAN, row, strict=True))
    off["pa"] = off["ab"] + off["bb"] + off["hbp"] + off["sf"] + off["sh"]
    dcols = ", ".join(f"coalesce(sum({k}), 0)" for k in ("pa", *LAHMAN))
    drow = conn.execute(
        f"SELECT {dcols} FROM league_hitter_days WHERE season = ? AND game_type = 'R'", [season]
    ).fetchone()
    der = dict(zip(("pa", *LAHMAN), drow or (), strict=False))
    ratio = abs(der["pa"] - off["pa"]) / max(off["pa"], 1)
    return {
        "source": "lahman_batting",
        "derived": der,
        "official": off,
        "diff": {k: der[k] - off[k] for k in der},
        "league_pa_gap_ratio": round(ratio, 6),
    }


def reconcile_expected(
    conn: duckdb.DuckDBPyConnection, season: int, through: date | None = None
) -> dict[str, Any]:
    """Derived wOBA and xwOBA per batter against Savant's published season values.

    Only batters whose plate-appearance count matches are compared, so a coverage gap is not
    read as a formula gap. A batter with any ball in play lacking an estimate has no derived
    xwOBA; they are counted as blocked and never filled. Informational: it gates nothing.

    Args:
        conn: Padres database connection.
        season: Season to compare.
        through: Cut the derived side here; never later than the day before the leaderboard
            was loaded.

    Returns:
        Match counts, the PA-weighted mean gap and the largest gaps for each of the two rates,
        or a ``status`` when there is nothing to compare.
    """
    try:
        rows = conn.execute(
            "SELECT player_id, pa, woba, est_woba, CAST(ingested_at AS DATE) "
            "FROM statcast_batting_expected WHERE year = ?",
            [season],
        ).fetchall()
    except duckdb.CatalogException:
        return {"status": "statcast_batting_expected does not exist"}
    if not rows or any(r[4] is None for r in rows):
        return {"status": f"no dated expected-statistics rows for {season}"}
    cut = min(r[4] for r in rows) - timedelta(days=1)
    if through and through < cut:
        cut = through
    events = ", ".join(f"'{e}'" for e in NON_BIP)
    credited = ", ".join(f"'{e}'" for e in WOBA_EVENTS)
    derived = {
        r[0]: r[1:]
        for r in conn.execute(
            f"""
            SELECT batter, count(*) FILTER (WHERE is_pa),
                   sum(CASE WHEN events IN ({credited}) THEN woba_value ELSE 0 END)
                       FILTER (WHERE woba_denom = 1) / nullif(sum(woba_denom), 0),
                   CASE WHEN count(*) FILTER (WHERE woba_denom = 1 AND events NOT IN ({events})
                                    AND estimated_woba_using_speedangle IS NULL) = 0
                        THEN sum(CASE WHEN events IN ({events}) THEN woba_value
                                      ELSE estimated_woba_using_speedangle * woba_denom END)
                             / nullif(sum(woba_denom), 0) END
            FROM league_plate_appearances
            WHERE season = ? AND game_type = 'R' AND game_date <= ?
            GROUP BY batter
            """,
            [season, cut],
        ).fetchall()
    }
    same = [
        (pid, o, derived[pid]) for pid, *o in rows if pid in derived and derived[pid][0] == o[0]
    ]
    out: dict[str, Any] = {
        "through": str(cut),
        "published_batters": len(rows),
        "same_pa": len(same),
    }
    for name, i in (("woba", 1), ("xwoba", 2)):
        pairs = [(abs(d[i] - o[i]), d[0], pid, d[i], o[i]) for pid, o, d in same
                 if d[i] is not None and o[i] is not None]  # fmt: skip
        weight = sum(p[1] for p in pairs)
        out[name] = {
            "compared": len(pairs),
            "blocked": sum(1 for _, _, d in same if d[i] is None),
            "within_rounding": sum(1 for p in pairs if p[0] <= PUBLISHED_ROUNDING + 1e-9),
            "pa_weighted_mean_gap": round(sum(p[0] * p[1] for p in pairs) / weight, 6)
            if weight
            else None,
            "largest": [
                {"player_id": pid, "pa": n, "derived": round(d, 4), "published": o}
                for _, n, pid, d, o in sorted(pairs, reverse=True)[:5]
            ],
        }
    return out


def check(
    conn: duckdb.DuckDBPyConnection, season: int, through: date | None = None
) -> dict[str, Any]:
    """All checks for a season. Writes nothing. ``fail`` is true on the conditions in design.md."""
    g = games(conn, season, through)
    integrity = pitch_integrity(conn, season, through)
    players = reconcile_players(conn, season, through)
    league = reconcile_league(conn, season) if through is None else {"status": "partial season"}
    gate = league if "league_pa_gap_ratio" in league else players
    fail = bool(
        g["missing_count"]
        or g["extra_count"]
        or integrity["duplicate_pitch_keys"]
        or float(gate.get("league_pa_gap_ratio", 0)) > PA_TOLERANCE
    )
    return {
        "season": season,
        "games": g,
        "pitches": integrity,
        "league": league,
        "players": players,
        "expected": reconcile_expected(conn, season, through),
        "gate": "lahman_batting" if gate is league else "player_season_batting",
        "fail": fail,
    }


def append_checks(
    conn: duckdb.DuckDBPyConnection, start: date, end: date
) -> dict[str, dict[str, Any]]:
    """The two checks the nightly append records for the days it covered.

    A makeup game keeps its first date on the schedule, so one that never arrived shows only
    if every final of the season so far is checked, not just those dated ``start`` to ``end``.
    """
    # ponytail: a makeup finished after ``end`` but already on the schedule reads as missing
    # until the next run; needs the played date on game_schedule to tell them apart.
    sched = conn.execute(
        "SELECT game_pk, game_pk IN (SELECT game_pk FROM statcast_all_pitches "
        "WHERE game_type = 'R' AND game_pk IS NOT NULL) FROM game_schedule "
        "WHERE game_type = 'R' AND status = 'F' AND season BETWEEN ? AND ? AND game_date <= ?",
        [start.year, end.year, end],
    ).fetchall()
    unknown = conn.execute(
        "SELECT count(DISTINCT game_pk) FROM statcast_all_pitches WHERE game_type = 'R' "
        "AND CAST(game_date AS DATE) BETWEEN ? AND ? AND game_pk NOT IN "
        "(SELECT game_pk FROM game_schedule WHERE status = 'F')",
        [start, end],
    ).fetchone()
    missing = sorted(g for g, found in sched if not found)
    if unknown and unknown[0] and not sched:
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
