"""Slump-rebound question: freeze the rankings, then score them once on the next season.

``select`` queries only the selection season and the two before it, so no outcome season can
reach a ranking. ``score`` reads the next season and needs the frozen file, its sha256 and
the outcome rows' sha256, all recorded beforehand.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

SLOTS = (5, 10, 20)
MIN_PA_ELIGIBLE = 300
MIN_PA_LEAGUE = 50
PRIOR = 660  # 220 PA at the selection year's weight of 3
MIN_PADRES_GAMES = 160
PADRES = 135
BOOT_REPS = 10_000
SEED = 20261219


def select(conn: duckdb.DuckDBPyConnection, season: int) -> dict[str, Any]:
    """Rank the season's below-average regulars by the combined rule and by PA alone.

    Args:
        conn: Connection holding ``statcast_batting_expected``.
        season: Selection season. Later seasons are never queried.

    Returns:
        Eligible count, league means, history scores, a hash of the input rows, the full
        order under each rule, and both lists at each slot count with the picks not shared.

    Raises:
        ValueError: One of the three seasons has no usable rows, or too few hitters qualify.
    """
    rows = conn.execute(
        "SELECT year, player_id, pa, woba FROM statcast_batting_expected "
        "WHERE year BETWEEN ? AND ? AND pa >= ? AND woba IS NOT NULL ORDER BY year, player_id",
        [season - 2, season, MIN_PA_LEAGUE],
    ).fetchall()
    years: dict[int, dict[int, tuple[int, float]]] = {}
    for year, pid, pa, woba in rows:
        years.setdefault(year, {})[pid] = (pa, float(woba))
    missing = {season - 2, season - 1, season} - set(years)
    if missing:
        raise ValueError(f"no usable rows for {sorted(missing)}")
    league = {
        y: sum(pa * w for pa, w in hitters.values()) / sum(pa for pa, _ in hitters.values())
        for y, hitters in years.items()
    }
    pa_now = {
        pid: pa
        for pid, (pa, woba) in years[season].items()
        if pa >= MIN_PA_ELIGIBLE and woba < league[season]
    }
    if len(pa_now) < max(SLOTS):
        raise ValueError(f"only {len(pa_now)} eligible hitters for {max(SLOTS)} slots")

    def history(pid: int) -> float:
        total, weight = 0.0, float(PRIOR)
        for y, hitters in years.items():
            if pid in hitters:
                pa, woba = hitters[pid]
                total += (3 - season + y) * pa * (woba - league[y])
                weight += (3 - season + y) * pa
        return total / weight

    score = {pid: history(pid) for pid in pa_now}
    by_history = sorted(pa_now, key=lambda p: (-score[p], p))
    by_pa = sorted(pa_now, key=lambda p: (-pa_now[p], p))
    h_rank = {p: i for i, p in enumerate(by_history, 1)}
    p_rank = {p: i for i, p in enumerate(by_pa, 1)}
    combined = sorted(pa_now, key=lambda p: (h_rank[p] + p_rank[p], h_rank[p]))
    return {
        "season": season,
        "input_sha256": hashlib.sha256(json.dumps(rows).encode()).hexdigest(),
        "eligible": len(pa_now),
        "league_woba": {str(y): round(v, 6) for y, v in league.items()},
        "history_score": {str(p): round(score[p], 8) for p in by_history},
        "orders": {"combined": combined, "pa_sort": by_pa, "history": by_history},
        "lists": {
            str(k): {
                "combined": combined[:k],
                "pa_sort": by_pa[:k],
                "combined_only": sorted(set(combined[:k]) - set(by_pa[:k])),
                "pa_sort_only": sorted(set(by_pa[:k]) - set(combined[:k])),
            }
            for k in SLOTS
        },
    }


def freeze(conn: duckdb.DuckDBPyConnection, season: int, out: Path) -> str:
    """Write the lists once and return the file's sha256. An existing file is never replaced."""
    data = json.dumps(select(conn, season), indent=2).encode()
    with out.open("xb") as f:
        f.write(data)
    return hashlib.sha256(data).hexdigest()


def _season_rows(
    conn: duckdb.DuckDBPyConnection, season: int
) -> tuple[list[tuple[int, int | None, float | None]], str]:
    rows = conn.execute(
        "SELECT player_id, pa, woba FROM statcast_batting_expected WHERE year = ? "
        "ORDER BY player_id",
        [season],
    ).fetchall()
    return rows, hashlib.sha256(json.dumps(rows).encode()).hexdigest()


def _season_complete(conn: duckdb.DuckDBPyConnection, season: int) -> None:
    """Stop unless the outcome season was played in full (a lockout or strike fails this)."""
    stray, finals = conn.execute(
        "SELECT count(*) FILTER (coalesce(status, '?') NOT IN ('F', 'C')), "
        "count(*) FILTER (status = 'F') "
        "FROM game_schedule WHERE season = ? AND game_type = 'R'",
        [season],
    ).fetchone() or (0, 0)
    fed = conn.execute(
        "SELECT count(DISTINCT game_pk) FROM league_plate_appearances "
        "WHERE season = ? AND game_type = 'R'",
        [season],
    ).fetchone() or (0,)
    row = conn.execute(
        "SELECT wins + losses FROM standings WHERE season = ? AND team_id = ?", [season, PADRES]
    ).fetchone()
    games = row[0] if row else 0
    if stray or not finals or finals != fed[0] or games < MIN_PADRES_GAMES:
        raise ValueError(
            f"blocked: {season} is not a complete season (unfinished {stray}, scheduled "
            f"finals {finals}, in the feed {fed[0]}, Padres games {games})"
        )


def _outcomes(
    conn: duckdb.DuckDBPyConnection, season: int, ids: set[int], sha256: str
) -> tuple[dict[int, tuple[int, float]], float]:
    """Next-season PA and wOBA for ``ids``, and the league mean."""
    rows, digest = _season_rows(conn, season)
    if digest != sha256:
        raise ValueError(f"blocked: {season} rows do not match the recorded sha256")
    pool = [
        (pa, float(w))
        for _, pa, w in rows
        if pa is not None and pa >= MIN_PA_LEAGUE and w is not None
    ]
    if not pool:
        raise ValueError(f"no usable rows for {season}")
    found = {pid: (pa, w) for pid, pa, w in rows if pid in ids}
    blank = sorted(p for p, (pa, w) in found.items() if pa is None or w is None)
    if blank:
        raise ValueError(f"blocked: null PA or wOBA in {season} for {blank}")
    feed = {
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT batter FROM league_plate_appearances "
            "WHERE season = ? AND game_type = 'R' AND is_pa",
            [season],
        ).fetchall()
    }
    if not feed:
        raise ValueError(f"blocked: no plate-appearance feed for {season}")
    gaps = sorted((ids - set(found)) & feed)
    if gaps:
        raise ValueError(f"blocked: no {season} season row but plate appearances for {gaps}")
    mean = sum(pa * w for pa, w in pool) / sum(pa for pa, _ in pool)
    return {p: (int(pa or 0), float(w or 0)) for p, (pa, w) in found.items()}, mean


def _auc(position: np.ndarray, hit: np.ndarray) -> float:
    """Share of hit and miss pairs in which the hit is ranked nearer the top."""
    return float((position[hit][:, None] < position[~hit]).mean())


def _compare(orders: dict[str, list[int]], hit: dict[int, bool], seed: int) -> dict[str, Any]:
    ids = sorted(hit)
    y = np.array([hit[p] for p in ids])
    rng = np.random.default_rng(seed)
    out: dict[str, Any] = {"hitters": len(ids), "hits": int(y.sum())}
    if not y.any() or y.all():
        return {**out, "combined_minus_pa": None, "reading": "blocked: one class only"}
    position = {}
    for name, order in orders.items():
        rank = {p: i for i, p in enumerate(order)}
        position[name] = np.array([rank[p] for p in ids])
    a, b = position["combined"], position["pa_sort"]
    diffs = []
    for _ in range(BOOT_REPS):
        pick = rng.integers(0, len(ids), len(ids))
        if y[pick].any() and not y[pick].all():
            diffs.append(_auc(a[pick], y[pick]) - _auc(b[pick], y[pick]))
    low, high = np.percentile(diffs, [2.5, 97.5])
    reading = "above zero" if low > 0 else "below zero" if high < 0 else "includes zero"
    return {
        **out,
        "reading": reading,
        "auc": {name: round(_auc(pos, y), 4) for name, pos in position.items()},
        "combined_minus_pa": round(_auc(a, y) - _auc(b, y), 4),
        "ci95": [round(float(low), 4), round(float(high), 4)],
        "boot_se": round(float(np.std(diffs)), 4),
    }


def score(
    conn: duckdb.DuckDBPyConnection, frozen: Path, sha256: str, outcome_sha256: str
) -> dict[str, Any]:
    """Score a frozen file on the season after its selection season.

    Args:
        conn: Connection holding ``statcast_batting_expected``, ``league_plate_appearances``,
            ``game_schedule`` and ``standings``.
        frozen: File written by ``freeze``.
        sha256: Hash recorded in the lab when the file was frozen.
        outcome_sha256: Hash of the outcome season's rows, recorded at the same time.

    Returns:
        Combined rule against PA sort by AUC over every eligible hitter for a rebound, for
        reaching 300 PA, and for beating the league mean among those who did; then slot counts.

    Raises:
        ValueError: The file or the outcome rows do not match their hash, or the outcome
            season has a data gap.
    """
    data = frozen.read_bytes()
    if hashlib.sha256(data).hexdigest() != sha256:
        raise ValueError("frozen file does not match its recorded sha256")
    plan = json.loads(data)
    season = plan["season"] + 1
    orders = plan["orders"]
    ids = orders["combined"]
    _season_complete(conn, season)
    found, mean = _outcomes(conn, season, set(ids), outcome_sha256)
    played = {p: p in found and found[p][0] >= MIN_PA_ELIGIBLE for p in ids}
    rebound = {p: played[p] and found[p][1] > mean for p in ids}

    def counts(picks: list[int]) -> dict[str, int]:
        return {
            "picks": len(picks),
            "reached_300": sum(played[p] for p in picks),
            "rebounds": sum(rebound[p] for p in picks),
        }

    return {
        "season": season,
        "frozen_sha256": sha256,
        "outcome_sha256": outcome_sha256,
        "code_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "league_woba": round(mean, 6),
        "primary_rebound": _compare(orders, rebound, SEED),
        "reached_300": _compare(orders, played, SEED + 1),
        "rebound_if_played": _compare(orders, {p: rebound[p] for p in ids if played[p]}, SEED + 2),
        "slots": {
            k: {name: counts(picks) for name, picks in lists.items()}
            for k, lists in plan["lists"].items()
        },
    }


def main(argv: list[str]) -> None:
    """``freeze DB SEASON OUT``, ``digest DB SEASON`` or ``score DB FROZEN SHA ROWS_SHA OUT``."""
    with duckdb.connect(argv[1], read_only=True) as conn:
        if argv[0] == "freeze":
            sys.stdout.write(f"{freeze(conn, int(argv[2]), Path(argv[3]))}  {argv[3]}\n")
        elif argv[0] == "digest":
            sys.stdout.write(f"{_season_rows(conn, int(argv[2]))[1]}\n")
        elif argv[0] == "score":
            report = json.dumps(score(conn, Path(argv[2]), argv[3], argv[4]), indent=2)
            with Path(argv[5]).open("x") as f:
                f.write(report)
            sys.stdout.write(report + "\n")
        else:
            raise SystemExit(main.__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
