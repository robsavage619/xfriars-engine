"""Daily minor-league hitting and pitching lines for every affiliated club. Immutable."""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from datetime import date, datetime, timedelta
from itertools import pairwise
from typing import TYPE_CHECKING, Any, Protocol

from padres_analytics.ingest.league_transactions import CLUB_IDS, LIVE_LAG_DAYS
from padres_analytics.ingest.mlb_api import MlbApiError, innings_to_outs
from padres_analytics.ingest.runs import record_run

if TYPE_CHECKING:
    import duckdb

logger = logging.getLogger(__name__)

SPORTS = (11, 12, 13, 14, 15, 16)
TOLERANCE = 0.001
HIT = {
    "games": "gamesPlayed", "pa": "plateAppearances", "ab": "atBats", "runs": "runs",
    "hits": "hits", "doubles": "doubles", "triples": "triples", "hr": "homeRuns",
    "rbi": "rbi", "bb": "baseOnBalls", "so": "strikeOuts", "hbp": "hitByPitch",
    "sf": "sacFlies", "sh": "sacBunts", "sb": "stolenBases", "cs": "caughtStealing",
    "gdp": "groundIntoDoublePlay",
}  # fmt: skip
PIT = {
    "games": "gamesPlayed", "gs": "gamesStarted", "outs": "outs", "bf": "battersFaced",
    "hits": "hits", "runs": "runs", "er": "earnedRuns", "hr": "homeRuns", "bb": "baseOnBalls",
    "so": "strikeOuts", "hbp": "hitBatsmen", "wins": "wins", "losses": "losses",
    "saves": "saves", "holds": "holds", "bs": "blownSaves", "gf": "gamesFinished",
    "ir": "inheritedRunners", "irs": "inheritedRunnersScored", "pitches": "numberOfPitches",
}  # fmt: skip
FIELDS = {"hitting": HIT, "pitching": PIT}
TABLE = {"hitting": "milb_hitting_days", "pitching": "milb_pitching_days"}
RECONCILE = {
    "hitting": ("pa", "ab", "hits", "hr", "bb", "so"),
    "pitching": ("outs", "er", "hits", "bb", "so"),
}


class MilbError(ValueError):
    """A bad request to the loader."""


class MilbClient(Protocol):
    """The two client calls the loader needs."""

    def milb_clubs(self, season: int) -> list[dict[str, Any]]:  # noqa: D102
        ...

    def stat_splits(  # noqa: D102
        self, group: str, sport_id: int, season: int, start: date | None = None,
        end: date | None = None,
    ) -> list[dict[str, Any]]: ...  # fmt: skip

    def milb_game_log(  # noqa: D102
        self, player_id: int, group: str, sport_id: int, season: int
    ) -> list[dict[str, Any]]: ...


def _now() -> datetime:
    return datetime.now()


def parse(group: str, split: dict[str, Any]) -> dict[str, Any] | None:
    """One feed split as a flat row, or None when it has no player or team."""
    player, team = (split.get("player") or {}).get("id"), (split.get("team") or {}).get("id")
    if player is None or team is None:
        return None
    stat = split.get("stat") or {}
    row: dict[str, Any] = {"player_id": player, "team_id": team}
    for col, key in FIELDS[group].items():
        row[col] = int(stat.get(key) or 0)
    if group == "pitching":
        row["ip_outs"] = innings_to_outs(str(stat.get("inningsPitched") or "0.0"))
    return row


def row_hash(row: dict[str, Any]) -> str:
    """SHA-256 of the kept stat fields, so a corrected line is a new version."""
    body = {k: v for k, v in row.items() if k not in ("player_id", "team_id")}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def capture_clubs(
    conn: duckdb.DuckDBPyConnection, client: MilbClient, season: int, now: datetime | None = None
) -> dict[str, int]:
    """Store season-specific membership. A team is affiliated when an MLB club is its parent."""
    at = now or _now()
    rows = []
    for t in client.milb_clubs(season):
        # parent_org_id is in the primary key; 0 records that the feed named no parent
        ok = t["parent_org_id"] in CLUB_IDS and t["sport_id"] in SPORTS
        rows.append(
            [season, t["team_id"], t["name"], t["sport_id"], t["level"], t["league_id"],
             t["league_name"], t["parent_org_id"] or 0, ok, None if ok else "parent_not_mlb", at]
        )  # fmt: skip
    before = conn.execute("SELECT count(*) FROM milb_clubs WHERE season = ?", [season]).fetchone()
    conn.executemany(
        "INSERT INTO milb_clubs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
        rows,
    )
    after = conn.execute("SELECT count(*) FROM milb_clubs WHERE season = ?", [season]).fetchone()
    return {
        "fetched": len(rows),
        "affiliated": sum(1 for r in rows if r[8]),
        "excluded": sum(1 for r in rows if not r[8]),
        "new": (after[0] if after else 0) - (before[0] if before else 0),
    }


def affiliated(conn: duckdb.DuckDBPyConnection, season: int) -> dict[int, int]:
    """Affiliated team id to sport id for a season."""
    return dict(
        conn.execute(
            "SELECT team_id, sport_id FROM milb_clubs WHERE season = ? AND affiliated", [season]
        ).fetchall()
    )


def _held(conn: duckdb.DuckDBPyConnection, group: str, day: date, sport: int) -> int:
    row = conn.execute(
        f"SELECT count(*) FROM {TABLE[group]} WHERE game_date = ? AND sport_id = ?", [day, sport]
    ).fetchone()
    return row[0] if row else 0


def _store_day(
    conn: duckdb.DuckDBPyConnection,
    group: str,
    day: date,
    sport: int,
    rows: list[dict[str, Any]],
    at: datetime,
) -> tuple[int, int]:
    table = TABLE[group]
    have = {
        (p, t, h)
        for p, t, h in conn.execute(
            f"SELECT player_id, team_id, payload_sha256 FROM {table} "
            "WHERE game_date = ? AND sport_id = ?",
            [day, sport],
        ).fetchall()
    }
    have_pt = {(p, t) for p, t, _ in have}
    lag = (at.date() - day).days
    via = "live" if lag <= LIVE_LAG_DAYS else "backfill"
    cols = ("game_date", "player_id", "team_id", "sport_id", "season", *FIELDS[group])
    extra = ("ip_outs",) if group == "pitching" else ()
    cols = (*cols, *extra, "payload_sha256", "first_observed_at", "observed_via", "lag_days")
    new, changed, out = 0, 0, []
    for r in rows:
        h = row_hash(r)
        key = (r["player_id"], r["team_id"], h)
        if key in have:
            continue
        have.add(key)
        if (r["player_id"], r["team_id"]) in have_pt:
            changed += 1
        new += 1
        out.append([day, r["player_id"], r["team_id"], sport, day.year,
                    *(r[c] for c in (*FIELDS[group], *extra)), h, at, via, lag])  # fmt: skip
    if out:
        conn.executemany(
            f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", out
        )
    return new, changed


def load_range(
    conn: duckdb.DuckDBPyConnection,
    start: date,
    end: date,
    client: MilbClient,
    now: datetime | None = None,
    today: date | None = None,
) -> dict[str, Any]:
    """Fetch every day, sport and group in a range and store the new lines.

    Raises:
        MilbError: When end is in the future, start is after end, or the range spans seasons.
    """
    today = today or _now().date()
    if end > today or start > end or start.year != end.year:
        raise MilbError(f"BAD_RANGE: {start}..{end} (today {today}, one season at a time)")
    season = start.year
    failed: list[str] = []
    dropped_total = fetched = new_total = changed_total = 0
    with record_run(conn, "lab/milb-load", note=f"{start}..{end}") as run:
        at = now or _now()
        clubs = capture_clubs(conn, client, season, at)
        aff = affiliated(conn, season)
        sports = sorted(set(aff.values()))
        day = start
        while day <= end:
            for sport in sports:
                for group in FIELDS:
                    stamp = now or _now()
                    status, rows, dropped, new, changed = "ok", [], 0, 0, 0
                    try:
                        splits = client.stat_splits(group, sport, season, day, day)
                    except MlbApiError as exc:
                        logger.warning("%s %s sport %s failed: %s", day, group, sport, exc)
                        status, splits = "failed", []
                        failed.append(f"{day}/{sport}/{group}")
                    if status == "ok" and not splits and (n := _held(conn, group, day, sport)):
                        status = "failed"
                        failed.append(f"{day}/{sport}/{group}: empty over {n} stored lines")
                    parsed = [p for s in splits if (p := parse(group, s)) is not None]
                    rows = [p for p in parsed if aff.get(p["team_id"]) == sport]
                    dropped = len(splits) - len(rows)
                    conn.execute("BEGIN")
                    try:
                        if status == "ok":
                            new, changed = _store_day(conn, group, day, sport, rows, stamp)
                        conn.execute(
                            "INSERT INTO milb_loads VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            [str(uuid.uuid4()), season, day, sport, group, stamp, len(splits),
                             len(rows), dropped, new, changed, status],
                        )  # fmt: skip
                        conn.execute("COMMIT")
                    except BaseException:
                        conn.execute("ROLLBACK")
                        raise
                    fetched += len(splits)
                    dropped_total += dropped
                    new_total += new
                    changed_total += changed
            day += timedelta(days=1)
        run["rows_written"] = new_total
        run["source_version"] = "statsapi.mlb.com/api/v1/stats byDateRange"
        run["coverage_start"], run["coverage_through"] = start, end
        run["counts"] = {
            "fetched": fetched, "new": new_total, "changed": changed_total,
            "dropped_unaffiliated": dropped_total, "failed": len(failed),
            "clubs_affiliated": clubs["affiliated"], "clubs_excluded": clubs["excluded"],
        }  # fmt: skip
        run["checks"] = {
            "every_fetch_ok": {"ok": not failed, "detail": ", ".join(failed[:5]) or "all fetches"},
            "clubs_captured": {"ok": clubs["affiliated"] > 0, "detail": str(clubs)},
        }
    return {"season": season, "clubs": clubs, "fetched": fetched, "new": new_total,
            "changed": changed_total, "dropped": dropped_total, "failed": failed}  # fmt: skip


def _newest(table: str, season: int) -> str:
    return (
        f"(SELECT * FROM {table} WHERE season = {int(season)} QUALIFY row_number() OVER ("
        "PARTITION BY game_date, player_id, team_id ORDER BY first_observed_at DESC) = 1)"
    )


def reconcile(conn: duckdb.DuckDBPyConnection, client: MilbClient, season: int) -> dict[str, Any]:
    """Daily sums per sport and group against the official season totals."""
    aff = affiliated(conn, season)
    out: dict[str, Any] = {}
    worst = 0.0
    for group, fields in RECONCILE.items():
        for sport in sorted(set(aff.values())):
            official = {f: 0 for f in fields}
            for s in client.stat_splits(group, sport, season):
                row = parse(group, s)
                if row and aff.get(row["team_id"]) == sport:
                    for f in fields:
                        official[f] += row[f]
            sums = conn.execute(
                f"SELECT {', '.join(f'coalesce(sum({f}), 0)' for f in fields)} "
                f"FROM {_newest(TABLE[group], season)} WHERE sport_id = ?",
                [sport],
            ).fetchone()
            derived = dict(zip(fields, sums or (), strict=False))
            gap = {f: abs(derived[f] - official[f]) / max(official[f], 1) for f in fields}
            worst = max(worst, *gap.values())
            out[f"{group}/{sport}"] = {"derived": derived, "official": official,
                                       "worst_gap": round(max(gap.values()), 6)}  # fmt: skip
    return {"sports": out, "worst_gap": round(worst, 6), "ok": worst <= TOLERANCE}


def _disputed(
    conn: duckdb.DuckDBPyConnection,
    client: MilbClient,
    aff: dict[int, int],
    season: int,
    group: str,
    sport: int,
) -> tuple[list[int], dict[tuple[int, int], dict[str, int]], dict[tuple[int, int], dict[str, int]]]:
    """Players whose official season line differs from ours, with both sides per club."""
    fields = RECONCILE[group]
    zero = dict.fromkeys(fields, 0)
    official: dict[tuple[int, int], dict[str, int]] = {}
    for s in client.stat_splits(group, sport, season):
        row = parse(group, s)
        if row and aff.get(row["team_id"]) == sport:
            cell = official.setdefault((row["player_id"], row["team_id"]), dict(zero))
            for f in fields:
                cell[f] += row[f]
    ours: dict[tuple[int, int], dict[str, int]] = {}
    for pid, team, *vals in conn.execute(
        f"SELECT player_id, team_id, {', '.join(f'coalesce(sum({f}), 0)' for f in fields)} "
        f"FROM {_newest(TABLE[group], season)} WHERE sport_id = ? GROUP BY 1, 2",
        [sport],
    ).fetchall():
        ours[(pid, team)] = dict(zip(fields, vals, strict=True))
    disputed = sorted(
        {p for p, t in official.keys() | ours.keys()
         if official.get((p, t), zero) != ours.get((p, t), zero)}
    )  # fmt: skip
    return disputed, official, ours


Plan = dict[tuple[str, int], dict[date, dict[tuple[int, int], dict[str, Any]]]]


def plan_fill(
    conn: duckdb.DuckDBPyConnection, client: MilbClient, season: int, repair: bool = False
) -> Plan:
    """Game-log lines for (day, player, club) cells the daily feed never returned. Reads only.

    With repair, a cell the feed did return is planned too when the game log, which is
    attributed by game, gives different numbers: the feed credits a player's whole day to one
    club when he played for two. The corrected line is stored as a newer version.
    """
    aff = affiliated(conn, season)
    plan: Plan = {}
    for group in FIELDS:
        for sport in sorted(set(aff.values())):
            disputed = _disputed(conn, client, aff, season, group, sport)[0]
            cols = (*FIELDS[group], *(("ip_outs",) if group == "pitching" else ()))
            have = {
                (d, p, t): tuple(vals)
                for d, p, t, *vals in conn.execute(
                    f"SELECT game_date, player_id, team_id, {', '.join(cols)} "
                    f"FROM {_newest(TABLE[group], season)} WHERE sport_id = ?",
                    [sport],
                ).fetchall()
            }
            by_day: dict[date, dict[tuple[int, int], dict[str, Any]]] = {}
            for pid in disputed:
                logged: dict[tuple[date, int], dict[str, Any]] = {}
                for s in client.milb_game_log(pid, group, sport, season):
                    row = parse(group, {**s, "player": {"id": pid}})
                    if not row or aff.get(row["team_id"]) != sport or "date" not in s:
                        continue
                    key = (date.fromisoformat(s["date"]), row["team_id"])
                    cell = logged.get(key)
                    if cell is None:
                        logged[key] = row
                    else:
                        for k in cell.keys() - {"player_id", "team_id"}:
                            cell[k] += row[k]
                for (day, team), row in logged.items():
                    stored = have.get((day, pid, team))
                    if stored is not None and (not repair or stored == tuple(row[c] for c in cols)):
                        continue
                    by_day.setdefault(day, {})[(pid, team)] = row
            plan[(group, sport)] = by_day
    return plan


def summarize_plan(plan: Plan) -> dict[str, dict[str, int]]:
    """Cells and the plate appearances (hitting) or outs (pitching) each combination would add."""
    out: dict[str, dict[str, int]] = {}
    for (group, sport), by_day in plan.items():
        cells = [r for cells in by_day.values() for r in cells.values()]
        unit = "pa" if group == "hitting" else "outs"
        out[f"{group}/{sport}"] = {"cells": len(cells), unit: sum(r[unit] for r in cells)}
    return out


def fill_from_game_logs(
    conn: duckdb.DuckDBPyConnection,
    client: MilbClient | None,
    season: int,
    now: datetime | None = None,
    plan: Plan | None = None,
    repair: bool = False,
) -> dict[str, Any]:
    """Store a fill plan (made here when not given).

    Without repair only absent cells are written and a day the feed returned differently is
    left for review. Pass a plan made on a read-only connection so the write lock is held for
    the inserts alone.
    """
    if plan is None:
        if client is None:
            raise MilbError("a client or a plan is required")
        plan = plan_fill(conn, client, season, repair)
    at = now or _now()
    added: dict[str, int] = {}
    with record_run(conn, "lab/milb-fill", note=f"season {season}") as run:
        for (group, sport), by_day in plan.items():
            n = 0
            conn.execute("BEGIN")
            try:
                for day, cells in sorted(by_day.items()):
                    n += _store_day(conn, group, day, sport, list(cells.values()), at)[0]
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            added[f"{group}/{sport}"] = n
        run["rows_written"] = sum(added.values())
        run["source_version"] = "statsapi.mlb.com/api/v1/people/{id}/stats gameLog"
        run["counts"] = dict(added)
    return {"season": season, "added": added}


def gamelog_reconcile(
    conn: duckdb.DuckDBPyConnection, client: MilbClient, season: int
) -> dict[str, Any]:
    """Daily rows against each player's own game log, for players the season split disputes.

    The official league-wide split credits a traded player's whole season to one club, so
    correct daily rows can miss its totals. A player's game log is attributed by game.
    """
    aff = affiliated(conn, season)
    out: dict[str, Any] = {}
    worst = 0.0
    for group, fields in RECONCILE.items():
        for sport in sorted(set(aff.values())):
            zero = dict.fromkeys(fields, 0)
            disputed, official, ours = _disputed(conn, client, aff, season, group, sport)
            totals = {f: sum(v[f] for v in official.values()) for f in fields}
            off_by_game = dict(zero)
            for pid in disputed:
                log = dict(zero)
                for s in client.milb_game_log(pid, group, sport, season):
                    row = parse(group, {**s, "player": {"id": pid}})
                    if row and aff.get(row["team_id"]) == sport:
                        for f in fields:
                            log[f] += row[f]
                for f in fields:
                    mine = sum(v[f] for (p, _), v in ours.items() if p == pid)
                    off_by_game[f] += abs(mine - log[f])
            gap = {f: off_by_game[f] / max(totals[f], 1) for f in fields}
            worst = max(worst, *gap.values())
            out[f"{group}/{sport}"] = {"players_compared": len(disputed), "unmatched": off_by_game,
                                       "worst_gap": round(max(gap.values()), 6)}  # fmt: skip
    return {"sports": out, "worst_gap": round(worst, 6), "ok": worst <= TOLERANCE}


def moves(conn: duckdb.DuckDBPyConnection, season: int) -> dict[str, Any]:
    """Team changes in the lines and the share with a transaction leg between the two teams."""
    rows = conn.execute(
        f"""
        SELECT player_id, team_id, sport_id, min(game_date), max(game_date)
        FROM {_newest("milb_hitting_days", season)} GROUP BY ALL
        UNION ALL
        SELECT player_id, team_id, sport_id, min(game_date), max(game_date)
        FROM {_newest("milb_pitching_days", season)} GROUP BY ALL
        """
    ).fetchall()
    legs = conn.execute(
        "SELECT player_id, coalesce(CAST(effective_date AS DATE), CAST(txn_date AS DATE)) "
        "FROM transaction_legs WHERE player_id IS NOT NULL"
    ).fetchall()
    by_player: dict[int, list[date]] = {}
    for pid, d in legs:
        if d:
            by_player.setdefault(pid, []).append(d)
    stints: dict[int, dict[int, list[Any]]] = {}
    for pid, team, sport, lo, hi in rows:
        s = stints.setdefault(pid, {}).setdefault(team, [sport, lo, hi])
        s[1], s[2] = min(s[1], lo), max(s[2], hi)
    tally: dict[str, list[int]] = {}
    for pid, teams in stints.items():
        ordered = sorted(teams.values(), key=lambda s: s[1])
        for old, new in pairwise(ordered):
            hit = any(
                old[2] - timedelta(days=1) <= d <= new[1] + timedelta(days=1)
                for d in by_player.get(pid, [])
            )
            t = tally.setdefault(f"{old[0]}->{new[0]}", [0, 0])
            t[0] += 1
            t[1] += hit
    return {k: {"moves": v[0], "with_transaction": v[1], "share": round(v[1] / v[0], 3)}
            for k, v in sorted(tally.items())}  # fmt: skip


def check(
    conn: duckdb.DuckDBPyConnection, client: MilbClient, season: int, gamelog: bool = False
) -> dict[str, Any]:
    """Coverage, reconciliation, outs and membership gates, plus the moves report.

    With ``gamelog``, a season whose totals fail the official split is judged again against
    each disputed player's game log, and passes when those agree.
    """
    failed = conn.execute(
        "SELECT count(*) FROM milb_loads WHERE season = ? AND status = 'failed'", [season]
    ).fetchone()
    aff = affiliated(conn, season)
    span = conn.execute(
        "SELECT sport_id, min(game_date), max(game_date), count(DISTINCT game_date) "
        "FROM milb_loads WHERE season = ? GROUP BY sport_id",
        [season],
    ).fetchall()
    missing_days = sum((hi - lo).days + 1 - n for _, lo, hi, n in span)
    bad_outs = sum(
        conn.execute(
            f"SELECT count(*) FROM {_newest('milb_pitching_days', season)} WHERE outs <> ip_outs"
        ).fetchone()
        or (0,)
    )
    teams = {
        t
        for table in TABLE.values()
        for (t,) in conn.execute(
            f"SELECT DISTINCT team_id FROM {table} WHERE season = ?", [season]
        ).fetchall()
    }
    foreign = sorted(t for t in teams if t not in aff)
    rec = reconcile(conn, client, season) if aff else {"ok": False, "sports": {}}
    log = gamelog_reconcile(conn, client, season) if gamelog and aff and not rec["ok"] else None
    reconciled = rec["ok"] or bool(log and log["ok"])
    return {
        "season": season,
        "failed_fetches": failed[0] if failed else 0,
        "missing_load_days": missing_days,
        "outs_mismatches": bad_outs,
        "teams_not_affiliated": foreign,
        "reconcile": rec,
        "gamelog": log,
        "validated_by": "season totals" if rec["ok"] else "game logs" if reconciled else None,
        "moves": moves(conn, season),
        "fail": bool(
            (failed and failed[0])
            or missing_days
            or bad_outs
            or foreign
            or not reconciled
            or not aff
        ),
    }
