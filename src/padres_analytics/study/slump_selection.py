"""Frozen selection lists for the slump-rebound question: history rank plus PA rank.

Queries only the selection season and the two before it, so no outcome season can reach a list.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import duckdb

SLOTS = (5, 10, 20)
MIN_PA_ELIGIBLE = 300
MIN_PA_LEAGUE = 50
PRIOR = 660  # 220 PA at the selection year's weight of 3


def select(conn: duckdb.DuckDBPyConnection, season: int) -> dict[str, Any]:
    """Rank the season's below-average regulars by the combined rule and by PA alone.

    Args:
        conn: Connection holding ``statcast_batting_expected``.
        season: Selection season. Later seasons are never queried.

    Returns:
        Eligible count, league means, history scores, a hash of the input rows, and both
        lists at each slot count as player IDs in rank order, with the picks not shared.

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


if __name__ == "__main__":
    db, year, path = sys.argv[1:4]
    with duckdb.connect(db, read_only=True) as connection:
        sys.stdout.write(f"{freeze(connection, int(year), Path(path))}  {path}\n")
