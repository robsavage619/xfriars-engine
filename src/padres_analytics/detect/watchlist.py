"""Private weekly watchlist: which hitters are most worth a second look, and at what odds.

This is not a detector. A name here has not cleared the season-wide bar in
:mod:`detect.season_change`, most names will not have changed, and nothing on this list may
be called a lead, an alert or a finding. Nothing here is wired to a card, the Board or an export.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import duckdb
import numpy as np

from padres_analytics.detect.season_change import known_before
from padres_analytics.detect.sql import available_roster_ids

LABEL = "watchlist, not a lead"
SIZE = 3
MIN_PA = 100
SIZE_SD = 0.08  # how far a changed hitter's on-base moves, up or down
SEASON_GAMES = 150  # a change is as likely at any of these


def change_chance(
    reached: np.ndarray, pa: np.ndarray, known: tuple[float, float] | None, prevalence: float
) -> tuple[float, float, float]:
    """Chance that a hitter's true on-base rate has already changed this season.

    Weighs every start date and size of change by how well it fits his games, against no
    change at all. Dates and sizes are averaged over, so the best-looking split earns nothing extra.

    Args:
        reached: Times on base per game, in date order.
        pa: Plate appearances per game, each over zero.
        known: What was known before the season, as in :func:`season_change.known_before`.
        prevalence: Share of hitters whose true rate changes at some point in a season.

    Returns:
        The chance, the expected shift if he changed, and that shift's standard error.
    """
    worth, rate = known or (0.0, 0.0)
    x, n = np.cumsum(reached)[:-1], np.cumsum(pa)[:-1]
    n1 = pa.sum() - n
    before = (x + worth * rate) / (n + worth)
    gap = (reached.sum() - x) / n1 - before
    p = (reached.sum() + worth * rate) / (pa.sum() + worth)
    noise = p * (1 - p) * (1 / (n + worth) + 1 / n1)
    if not p * (1 - p):
        return 0.0, 0.0, 0.0
    keep = SIZE_SD**2 / (SIZE_SD**2 + noise)
    fit = np.sqrt(1 - keep) * np.exp(gap**2 / noise * keep / 2)
    share = prevalence / max(SEASON_GAMES, len(pa))
    changed = share * fit.sum()
    chance = changed / (changed + 1 - share * len(fit))
    w = fit / fit.sum()
    shift = float((w * keep * gap).sum())
    var = float((w * (keep * noise + (keep * gap - shift) ** 2)).sum())
    return float(chance), shift, var**0.5


def watchlist(
    conn: duckdb.DuckDBPyConnection, season: int, as_of: date, *, prevalence: float
) -> dict[str, Any]:
    """The three hitters most likely to have changed, on games through ``as_of``.

    Args:
        conn: Read connection to the store.
        season: Season year.
        as_of: Last day of evidence allowed.
        prevalence: Assumed share of hitters who change in a season. It is a guess the reader
            has to make, and the chances move almost in step with it, so it has no default.

    Returns:
        ``label``, ``as_of``, ``prevalence``, up to three ``rows`` in evidence form with a
        ``chance``, and ``skipped`` with a reason for every hitter left out.
    """
    if not 0 < prevalence < 1:
        raise ValueError("prevalence must be between 0 and 1")
    rows, skipped = [], []
    for pid in available_roster_ids(conn, season):
        log = conn.execute(
            """
            SELECT hits + bb + hbp, ab + bb + hbp FROM player_game_batting
            WHERE player_id = ? AND season = ? AND game_date <= ? AND ab + bb + hbp > 0
            ORDER BY game_date, game_pk
            """,
            [pid, season, as_of],
        ).fetchall()
        reached, pa = (np.array([float(r[i]) for r in log]) for i in (0, 1))
        if len(log) < 2 or pa.sum() < MIN_PA:
            reason = f"{int(pa.sum())} plate appearances, {MIN_PA} needed"
            skipped.append({"player_id": pid, "missing_reason": reason})
            continue
        known = known_before(conn, pid, season).get("on_base")
        chance, shift, se = change_chance(reached, pa, known, prevalence)
        rows.append(
            {
                "source": "player_game_batting",
                "player_id": pid,
                "as_of": as_of,
                "n": int(pa.sum()),
                "unit": "on-base per AB+BB+HBP",
                "estimate": shift,
                "se": se,
                "coverage": "with last season" if known else "this season only",
                "missing_reason": None if known else "no league line for last season",
                "chance": chance,
            }
        )
    rows.sort(key=lambda r: (-r["chance"], r["player_id"]))
    return {
        "label": LABEL,
        "as_of": as_of,
        "prevalence": prevalence,
        "rows": rows[:SIZE],
        "skipped": skipped,
    }
