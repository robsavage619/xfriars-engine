"""Absence search: stretches, and a teammate effect that is really there."""

from __future__ import annotations

from datetime import date, timedelta

import duckdb
import numpy as np

from padres_analytics.detect import absence
from padres_analytics.detect.overlooked import Panel


def test_a_stretch_needs_ten_missed_games_by_a_regular() -> None:
    regular = np.ones(100, bool)
    regular[40:52] = False
    regular[70:79] = False
    assert absence.stretches(regular) == [(40, 12)]
    assert absence.stretches(np.arange(100) % 3 == 0) == []


def _world(shift: float) -> list[dict]:
    cells = [(m, "all", "all") for m in absence.TEAMMATE_MEASURES]
    players, games, clubs = 16, 120, ("SD", "LAD")
    rng = np.random.default_rng(3)
    days = np.zeros((players, games), np.int64)
    club = np.full((players, games), "", "U3")
    num = np.zeros((players, games, len(cells)), np.float32)
    den = np.zeros_like(num)
    for p in range(players):
        for g in range(games):
            if p == 0 and 50 <= g < 80:
                continue
            days[p, g] = date(2025, 4, 1).toordinal() + g
            club[p, g] = clubs[p // 8]
            rate = 0.55 + (shift if p // 8 == 0 and p and 50 <= g < 80 else 0)
            den[p, g] = 15
            num[p, g] = rng.binomial(15, rate, len(cells))
    panel = Panel(
        "b", 2025, np.arange(players), [f"p{p}" for p in range(players)],
        club, days, cells, num, den,
    )  # fmt: skip
    spots = [
        (p, clubs[p // 8], date(2025, 4, 1) + timedelta(days=g), p % 8 + 1)
        for p in range(players)
        for g in range(games)
        if days[p, g]
    ]
    return absence.events(panel, spots)


def test_a_planted_teammate_shift_is_kept_and_checks_out_later() -> None:
    leads, account = absence.judge(_world(0.08), shuffles=50)
    hit = [x for x in leads if x["group"] == "all" and x["measure"] == "fastball"]
    assert len(hit) == 1 and hit[0]["effect"] > 0.05 and hit[0]["verified"]
    assert account["all:fastball"]["above_threshold_all_clubs"] == 1


def test_no_shift_keeps_nothing() -> None:
    leads, _ = absence.judge(_world(0.0), shuffles=50)
    assert leads == []


def test_lineup_spots_are_read_from_who_came_up_first(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    for at, batter in enumerate((11, 22, 11), start=1):
        padres_db.execute(
            "INSERT INTO statcast_all_pitches (game_pk, game_date, game_type, season, batter, "
            "at_bat_number, inning_topbot, home_team, away_team) "
            "VALUES (1, '2025-04-01', 'R', 2025, ?, ?, 'Bot', 'SD', 'LAD')",
            [batter, at],
        )
    rows = absence._spots(padres_db, 2025, date(2025, 12, 31))
    assert sorted((b, c, s) for b, c, _, s in rows) == [(11, "SD", 1), (22, "SD", 2)]
