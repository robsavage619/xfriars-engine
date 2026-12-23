"""The private watchlist: odds that hold up, no future rows, and never called a lead."""

from __future__ import annotations

from datetime import date, timedelta
from typing import TYPE_CHECKING

import numpy as np
import pytest

from padres_analytics.detect.watchlist import LABEL, change_chance, watchlist

if TYPE_CHECKING:
    import duckdb

START = date(2026, 4, 1)


def _store(conn: duckdb.DuckDBPyConnection, hits: dict[int, list[int]]) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS team_rosters (player_id INTEGER, player_name VARCHAR)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS player_game_batting (player_id INTEGER, season INTEGER, "
        "game_date DATE, game_pk INTEGER, ab INTEGER, hits INTEGER, bb INTEGER, hbp INTEGER)"
    )
    for pid, games in hits.items():
        conn.execute("INSERT INTO team_rosters VALUES (?, ?)", [pid, f"Test, T{pid}"])
        conn.executemany(
            "INSERT INTO player_game_batting VALUES (?, 2026, ?, ?, 4, ?, 0, 0)",
            [(pid, START + timedelta(days=i), i, h) for i, h in enumerate(games)],
        )


def test_watchlist_ranks_the_mover_and_reads_no_later_game(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    steady, asked = [1, 2, 0, 1] * 27, START + timedelta(days=99)
    _store(padres_db, {1: [1, 1, 1, 0] * 15 + [2, 2, 2, 1] * 12, 2: steady, 3: steady, 4: steady})
    padres_db.execute("INSERT INTO team_rosters VALUES (9, 'New, Guy')")
    then = watchlist(padres_db, 2026, asked, prevalence=0.05)
    padres_db.execute("UPDATE player_game_batting SET hits = 4 WHERE game_date > ?", [asked])
    assert watchlist(padres_db, 2026, asked, prevalence=0.05) == then
    assert then["label"] == LABEL and "not a lead" in LABEL
    assert [r["player_id"] for r in then["rows"]] == [1, 2, 3]
    assert then["rows"][0]["chance"] > 0.5 > 0.05 > then["rows"][1]["chance"]
    assert then["rows"][0]["estimate"] > 0
    assert then["skipped"] == [
        {"player_id": 9, "missing_reason": "0 plate appearances, 100 needed"}
    ]
    with pytest.raises(ValueError, match="prevalence"):
        watchlist(padres_db, 2026, asked, prevalence=0)


def test_the_odds_mean_what_they_say() -> None:
    """Of hitters given a chance of c, about c have changed, when the stated prevalence is true."""
    rng = np.random.default_rng(7)
    said, truth = [], []
    for _ in range(4000):
        rate = np.full(110, rng.normal(0.33, 0.027))
        changed = rng.random() < 0.3 and (at := int(rng.integers(1, 151))) < 110
        if changed:
            rate[at:] += rng.normal(0, 0.08)
        games = rng.binomial(4, rate.clip(0.05, 0.9)).astype(float)
        said.append(change_chance(games, np.full(110, 4.0), (300.0, 0.33), 0.3)[0])
        truth.append(changed)
    said, truth = np.array(said), np.array(truth)
    assert abs(said.mean() - truth.mean()) < 0.02
    high = said > 0.5
    assert high.sum() > 100 and abs(said[high].mean() - truth[high].mean()) < 0.08
