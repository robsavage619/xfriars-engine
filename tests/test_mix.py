"""The mix search: an improvement that is all mix, and a change the total hides."""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np

from padres_analytics.detect import mix
from padres_analytics.detect.overlooked import Panel


def _panel(before: dict[str, tuple[int, float]], after: dict[str, tuple[int, float]]) -> Panel:
    """Forty identical-in-kind hitters plus one (the last) whose two halves differ."""
    cells = [("whiff", "all", "all"), ("whiff", "hand", "left"), ("whiff", "hand", "right")]
    players, games = 41, 120
    rng = np.random.default_rng(1)
    days = np.zeros((players, games), np.int64)
    days[:] = [(date(2025, 4, 1) + timedelta(days=g)).toordinal() for g in range(games)]
    num = np.zeros((players, games, 3), np.float32)
    den = np.zeros_like(num)
    split = date(2025, 7, 1).toordinal()
    for p in range(players):
        for g in range(games):
            spec = after if p == players - 1 and days[p, g] >= split else before
            for i, side in ((1, "left"), (2, "right")):
                n, rate = spec[side]
                den[p, g, i] = n
                num[p, g, i] = rng.binomial(n, rate)
    num[:, :, 0] = num[:, :, 1] + num[:, :, 2]
    den[:, :, 0] = den[:, :, 1] + den[:, :, 2]
    clubs = np.full((players, games), "SD", "U3")
    return Panel(
        "b", 2025, np.arange(players), [f"p{p}" for p in range(players)],
        clubs, days, cells, num, den,
    )  # fmt: skip


def _leads(panel: Panel) -> list[dict]:
    found, _ = mix.search(panel, date(2025, 7, 1), date(2025, 7, 30), shuffles=30)
    return found


def test_a_total_moved_only_by_who_he_faced_is_a_mirage() -> None:
    before = {"left": (60, 0.40), "right": (20, 0.15)}
    after = {"left": (20, 0.40), "right": (60, 0.15)}
    (lead,) = [x for x in _leads(_panel(before, after)) if x["subject"] == "p40"]
    assert lead["kind"] == "mirage" and lead["total"] < -0.10 and abs(lead["within"]) < 0.03


def test_parts_that_both_moved_under_a_flat_total_are_masked() -> None:
    before = {"left": (6, 0.15), "right": (2, 0.25)}
    after = {"left": (2, 0.30), "right": (6, 0.40)}
    panel = _panel(before, after)
    # total: before .175, after .375 is not flat, so this must not read as masked
    assert not [x for x in _leads(panel) if x["subject"] == "p40" and x["kind"] == "masked"]
    masked = _panel(
        {"left": (6, 0.45), "right": (2, 0.10)}, {"left": (2, 0.62), "right": (6, 0.27)}
    )
    kinds = {x["kind"] for x in _leads(masked) if x["subject"] == "p40"}
    assert kinds == {"masked"}


def test_no_change_finds_nothing() -> None:
    same = {"left": (5, 0.30), "right": (5, 0.20)}
    assert _leads(_panel(same, same)) == []
