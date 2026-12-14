"""Build the frozen held-out table and fitted model that `pad study calibrate` scores.

History comes from Retrosheet play by play. The fit sees only the fit seasons. Test
packets see only events dated before their series start.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

from padres_analytics.study import series

if TYPE_CHECKING:
    import duckdb

MIN_CELL_OUTS = 500
MAX_OUTS = 12
DEMAND_POINTS = 101
SOURCE_WINDOW = "retrosheet_events gate window 1908-2025"


class Line(NamedTuple):
    """One pitcher's events in one game."""

    game_id: str
    season: int
    day: int
    number: str
    home: str
    away: str
    team: str
    pit: str
    outs: int
    runs: int
    starter: bool


def parse_seasons(text: str) -> tuple[int, ...]:
    """Parse "2010-2019,2021-2022" into sorted distinct seasons."""
    out: set[int] = set()
    for part in text.split(","):
        lo, _, hi = part.strip().partition("-")
        out.update(range(int(lo), int(hi or lo) + 1))
    return tuple(sorted(out))


def _ordinal(game_day: str) -> int:
    return date(int(game_day[:4]), int(game_day[4:6]), int(game_day[6:8])).toordinal()


def _iso(ordinal: int) -> str:
    return date.fromordinal(ordinal).isoformat()


def canonical(obj: Any) -> bytes:
    """Sorted-key compact JSON with a final newline."""
    return (json.dumps(obj, sort_keys=True, separators=(",", ":")) + "\n").encode()


def sha(data: bytes) -> str:
    """SHA-256 hex digest."""
    return hashlib.sha256(data).hexdigest()


def load_lines(conn: duckdb.DuckDBPyConnection, seasons: tuple[int, ...]) -> list[Line]:
    """Per pitcher and game outs and runs for regular season games."""
    marks = ", ".join("?" for _ in seasons)
    rows = conn.execute(
        f"""
        SELECT m.GAME_ID, m.season, m.game_day, m.game_number, min(e.HOME_TEAM_ID),
               min(e.AWAY_TEAM_ID), e.FLD_TEAM_ID, e.PIT_ID,
               sum(e.EVENT_OUTS_CT), sum(e.EVENT_RUNS_CT), bool_or(e.PIT_START_FL)
        FROM retrosheet_events e JOIN retrosheet_events_matched m ON e.GAME_ID = m.GAME_ID
        WHERE m.season IN ({marks})
        GROUP BY m.GAME_ID, m.season, m.game_day, m.game_number, e.FLD_TEAM_ID, e.PIT_ID
        ORDER BY m.GAME_ID, e.FLD_TEAM_ID, e.PIT_ID
        """,
        list(seasons),
    ).fetchall()
    return [
        Line(
            r[0],
            r[1],
            _ordinal(r[2]),
            r[3],
            r[4],
            r[5],
            r[6],
            r[7],
            int(r[8] or 0),
            int(r[9] or 0),
            bool(r[10]),
        )
        for r in rows
    ]


def load_responsible(
    conn: duckdb.DuckDBPyConnection, seasons: tuple[int, ...]
) -> dict[tuple[str, str], int]:
    """Runs charged to the responsible pitcher, per game and pitcher.

    A batter or runner scoring (destination 4 to 6) is charged to the pitcher responsible
    for that batter or runner. Season totals must equal event runs within 0.1 percent.
    """
    marks = ", ".join("?" for _ in seasons)
    legs = [
        ("RESP_PIT_ID", "BAT_DEST_ID"),
        ("RUN1_RESP_PIT_ID", "RUN1_DEST_ID"),
        ("RUN2_RESP_PIT_ID", "RUN2_DEST_ID"),
        ("RUN3_RESP_PIT_ID", "RUN3_DEST_ID"),
    ]
    parts = " UNION ALL ".join(
        f"SELECT GAME_ID, season, {who} AS pit FROM retrosheet_events "
        f"WHERE {dest} BETWEEN 4 AND 6 AND {who} IS NOT NULL"
        for who, dest in legs
    )
    rows = conn.execute(
        f"""
        SELECT e.GAME_ID, e.pit, e.season, count(*)
        FROM ({parts}) e JOIN retrosheet_events_matched m ON e.GAME_ID = m.GAME_ID
        WHERE m.season IN ({marks})
        GROUP BY e.GAME_ID, e.pit, e.season
        """,
        list(seasons),
    ).fetchall()
    totals = dict(
        conn.execute(
            f"""
            SELECT m.season, sum(e.EVENT_RUNS_CT)
            FROM retrosheet_events e JOIN retrosheet_events_matched m ON e.GAME_ID = m.GAME_ID
            WHERE m.season IN ({marks}) GROUP BY m.season
            """,
            list(seasons),
        ).fetchall()
    )
    charged: dict[int, int] = defaultdict(int)
    out: dict[tuple[str, str], int] = {}
    for gid, pit, season, n in rows:
        out[(gid, pit)] = out.get((gid, pit), 0) + int(n)
        charged[season] += int(n)
    for season, total in totals.items():
        if total and abs(charged[season] - total) > 0.001 * total:
            raise ValueError(
                f"RESPONSIBLE_MISMATCH: season {season} charged {charged[season]} runs, "
                f"events hold {total}"
            )
    return out


def load_entries(
    conn: duckdb.DuckDBPyConnection, seasons: tuple[int, ...]
) -> dict[tuple[str, str], tuple[int, int, int]]:
    """Entry state per pitcher and game: fielding lead, inning, runners on (0 or 1).

    Read from the pitcher's first event of the game. The lead is the fielding team's score
    minus the batting team's, so a home fielder leads when the home score is higher.
    """
    marks = ", ".join("?" for _ in seasons)
    rows = conn.execute(
        f"""
        SELECT GAME_ID, PIT_ID, lead, INN_CT, runners FROM (
            SELECT e.GAME_ID, e.PIT_ID, e.INN_CT,
                   CASE WHEN e.BAT_HOME_ID = 0 THEN e.HOME_SCORE_CT - e.AWAY_SCORE_CT
                        ELSE e.AWAY_SCORE_CT - e.HOME_SCORE_CT END AS lead,
                   CASE WHEN coalesce(e.START_BASES_CD, 0) > 0 THEN 1 ELSE 0 END AS runners,
                   row_number() OVER (
                       PARTITION BY e.GAME_ID, e.PIT_ID ORDER BY e.EVENT_ID
                   ) AS n
            FROM retrosheet_events e JOIN retrosheet_events_matched m ON e.GAME_ID = m.GAME_ID
            WHERE m.season IN ({marks})
        ) WHERE n = 1
        """,
        list(seasons),
    ).fetchall()
    return {(r[0], r[1]): (int(r[2]), int(r[3]), int(r[4])) for r in rows}


def _consecutive(days: set[int], day: int) -> int:
    run = 0
    while day - 1 - run in days:
        run += 1
    return run


class Unit(NamedTuple):
    """One fielding team's bullpen over one series."""

    uid: str
    start: int
    team: str
    games: list[str]
    outs_by_game: list[int]
    runs: int
    pitchers: list[str]


def find_units(lines: list[Line]) -> tuple[list[Unit], dict[str, int]]:
    """Group games into series and build a bullpen unit for each fielding team."""
    games: dict[str, Line] = {}
    for ln in lines:
        games.setdefault(ln.game_id, ln)
    by_home: dict[str, list[Line]] = defaultdict(list)
    for g in games.values():
        by_home[g.home].append(g)
    skipped = {"series_length": 0, "no_bullpen_outs": 0}
    chunks: list[list[Line]] = []
    for home in sorted(by_home):
        cur: list[Line] = []
        for g in sorted(by_home[home], key=lambda x: (x.day, x.number, x.game_id)):
            if cur and (g.away != cur[-1].away or g.day - cur[-1].day > 2):
                chunks.append(cur)
                cur = []
            cur.append(g)
        if cur:
            chunks.append(cur)
    mine: dict[tuple[str, str], list[Line]] = defaultdict(list)
    for ln in lines:
        if not ln.starter:
            mine[(ln.game_id, ln.team)].append(ln)
    units: list[Unit] = []
    for chunk in chunks:
        if not 2 <= len(chunk) <= 4:
            skipped["series_length"] += 1
            continue
        for team in sorted({chunk[0].home, chunk[0].away}):
            ids = [g.game_id for g in chunk]
            per_game = [sum(x.outs for x in mine[(i, team)]) for i in ids]
            if sum(per_game) == 0:
                skipped["no_bullpen_outs"] += 1
                continue
            totals: dict[str, int] = defaultdict(int)
            for i in ids:
                for x in mine[(i, team)]:
                    totals[x.pit] += x.outs
            order = sorted(totals, key=lambda p: (-totals[p], p))
            runs = sum(x.runs for i in ids for x in mine[(i, team)])
            uid = f"{chunk[0].season}/{chunk[0].home}/{chunk[0].away}/{chunk[0].day}/{team}"
            units.append(Unit(uid, chunk[0].day, team, ids, per_game, runs, order))
    return units, skipped


def fit_model(
    lines: list[Line],
    pitchers: list[str],
    ids: dict[str, int],
    prior: int,
    slots: int,
    seasons: tuple[int, ...],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Fit the frozen model from fit season lines only."""
    pen = [ln for ln in lines if not ln.starter]
    total_o = sum(x.outs for x in pen)
    if total_o == 0:
        raise ValueError("NO_FIT_DATA: no bullpen outs in the fit seasons")
    league = sum(x.runs for x in pen) / total_o
    out_by: dict[str, int] = defaultdict(int)
    run_by: dict[str, int] = defaultdict(int)
    for x in pen:
        out_by[x.pit] += x.outs
        run_by[x.pit] += x.runs
    rates = {}
    for p in pitchers:
        r, o = run_by.get(p, 0), out_by.get(p, 0)
        rates[str(ids[p])] = {
            "rate": (r + prior * league) / (o + prior),
            "rate_sd": 1 / math.sqrt(max(1.0, r + prior * league)),
        }
    appeared: dict[str, set[int]] = defaultdict(set)
    for x in lines:
        appeared[x.pit].add(x.day)
    cell_o = [0] * 4
    cell_r = [0] * 4
    by_game: dict[tuple[str, str], list[Line]] = defaultdict(list)
    for x in pen:
        b = min(3, _consecutive(appeared[x.pit], x.day))
        cell_o[b] += x.outs
        cell_r[b] += x.runs
        by_game[(x.game_id, x.team)].append(x)
    base = cell_r[0] / cell_o[0] if cell_o[0] else league
    thin = []
    fatigue = {"0": 1.0}
    for b in (1, 2, 3):
        if cell_o[b] < MIN_CELL_OUTS or base == 0:
            fatigue[str(b)] = 1.0
            thin.append(b)
        else:
            fatigue[str(b)] = max(0.05, (cell_r[b] / cell_o[b]) / base)
    rank_o = [0] * slots
    rank_r = [0] * slots
    demand = []
    excess = []
    for rows in by_game.values():
        rows.sort(key=lambda x: (-x.outs, x.pit))
        for i, x in enumerate(rows):
            rank_o[min(i, slots - 1)] += x.outs
            rank_r[min(i, slots - 1)] += x.runs
        outs = sum(x.outs for x in rows)
        demand.append(outs)
        if outs >= 6:
            mu = league * outs
            excess.append(((sum(x.runs for x in rows) - mu) ** 2 - mu) / (mu * mu))
    weights = [max(1, round(100 * o / total_o)) for o in rank_o]
    weights[0] += 100 - sum(weights)
    lever = [
        max(0.05, (r / o) / league) if o and league else 1.0
        for o, r in zip(rank_o, rank_r, strict=True)
    ]
    demand.sort()
    pts = [demand[round(i * (len(demand) - 1) / (DEMAND_POINTS - 1))] for i in range(DEMAND_POINTS)]
    shock = math.sqrt(max(0.0, sum(excess) / len(excess))) if excess else 0.0
    model = {
        "version": 1,
        "provenance": (
            f"series-calibration seasons={seasons[0]}-{seasons[-1]} k={prior} slots={slots} "
            f"source={SOURCE_WINDOW}"
        ),
        "rates": rates,
        "fatigue": fatigue,
        "slots": [
            {"id": f"s{i + 1}", "leverage": lever[i], "weight": weights[i]} for i in range(slots)
        ],
        "demand": pts,
        "max_outs": dict.fromkeys(rates, MAX_OUTS),
        "game_shock_sd": shock,
        "scenarios": {
            "base": {"demand_multiplier": 1.0, "rate_multiplier": 1.0, "fatigue_multiplier": 1.0}
        },
    }
    notes = {
        "fatigue_cell_outs": cell_o,
        "fatigue_cells_defaulted": thin,
        "slot_weights": weights,
        "league_rate": league,
    }
    series.load_model(json.dumps(model))
    return model, notes


def build(
    conn: duckdb.DuckDBPyConnection,
    fit: tuple[int, ...],
    test: tuple[int, ...],
    count: int,
    seed: str,
    prior: int = 150,
    slots: int = 4,
    draws: int = 1000,
    minimum: int = 400,
) -> dict[str, bytes]:
    """Return every output file as bytes, keyed by relative path.

    Raises:
        ValueError: OVERLAP when fit and test seasons share a season, NO_FIT_DATA, NO_TEST_DATA.
    """
    if set(fit) & set(test):
        raise ValueError("OVERLAP: fit and test seasons must not share a season")
    if not fit or not test or slots < 1 or count < 1:
        raise ValueError("fit, test, slots and series must be positive")
    lines = load_lines(conn, tuple(sorted({*fit, *test})))
    fit_lines = [x for x in lines if x.season in set(fit)]
    test_lines = [x for x in lines if x.season in set(test)]
    units, skipped = find_units(test_lines)
    if not units:
        raise ValueError("NO_TEST_DATA: no usable series in the test seasons")
    chosen = sorted(units, key=lambda u: sha(f"{seed}/{u.uid}".encode()))[:count]
    chosen.sort(key=lambda u: (u.start, u.uid))
    pitchers = sorted({p for u in chosen for p in u.pitchers})
    ids = {p: i + 1 for i, p in enumerate(pitchers)}
    model, notes = fit_model(fit_lines, pitchers, ids, prior, slots, fit)
    appeared: dict[str, set[int]] = defaultdict(set)
    for x in lines:
        appeared[x.pit].add(x.day)
    day_of = {x.game_id: x.day for x in test_lines}
    files: dict[str, bytes] = {}
    rows = []
    for n, u in enumerate(chosen):
        packet = {
            "kind": "calibration_history",
            "version": 1,
            "as_of": f"{_iso(u.start)}T00:00:00Z",
            "schedule": [{"date": _iso(day_of[g]), "game_pk": g} for g in u.games],
            "pitchers": [ids[p] for p in u.pitchers],
            "workload": {
                str(ids[p]): {"consecutive_days": _consecutive(appeared[p], u.start)}
                for p in u.pitchers
            },
            "availability": {},
            "complete": False,
        }
        path = f"packets/{n:04d}.json"
        files[path] = canonical(packet)
        top = [u.pitchers[i % len(u.pitchers)] for i in range(slots)]
        assignment = {
            f"s{i + 1}": {
                "pitcher": ids[top[i]],
                "fallback": [ids[p] for p in u.pitchers if p != top[i]],
            }
            for i in range(slots)
        }
        rows.append(
            {
                "date": _iso(u.start),
                "packet": path,
                "assignment": assignment,
                "outs_by_game": u.outs_by_game,
                "actual_runs": u.runs,
            }
        )
    table = {
        "minimum_series": minimum,
        "league_rate": notes["league_rate"],
        "draws": draws,
        "seed": seed,
        "bootstrap": {"seed": f"{seed}/boot", "resamples": 2000},
        "series": rows,
    }
    files["model.json"] = canonical(model)
    files["table.json"] = canonical(table)
    files["ids.json"] = canonical(ids)
    manifest = {
        "fit_seasons": list(fit),
        "test_seasons": list(test),
        "seed": seed,
        "prior_outs": prior,
        "slots": slots,
        "draws": draws,
        "minimum_series": minimum,
        "series_selected": len(chosen),
        "series_available": len(units),
        "skipped": skipped,
        "source": SOURCE_WINDOW,
        "fit_notes": notes,
        "claim": (
            "Conditional on the bullpen usage that happened, do pitcher rates, fatigue and slot "
            "leverage predict series bullpen runs better than the league rate times the same "
            "outs? Availability is empty because history cannot say who was available."
        ),
        "sha256": {name: sha(data) for name, data in sorted(files.items())},
    }
    files["manifest.json"] = canonical(manifest)
    return files


def write(out: Path, files: dict[str, bytes]) -> str:
    """Publish all files together. Identical output is a no-op, different output is refused.

    Returns:
        "written" or "unchanged".

    Raises:
        ValueError: EXISTS when the directory holds different files.
    """
    if out.exists():
        have = {
            str(p.relative_to(out)): p.read_bytes() for p in sorted(out.rglob("*")) if p.is_file()
        }
        if have == files:
            return "unchanged"
        raise ValueError(f"EXISTS: {out} already holds different files")
    tmp = out.with_name(out.name + ".partial")
    if tmp.exists():
        shutil.rmtree(tmp)
    for name, data in files.items():
        target = tmp / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    os.rename(tmp, out)
    return "written"
