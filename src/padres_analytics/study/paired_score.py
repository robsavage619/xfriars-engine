"""Opportunity-weighted paired scorer for two forecasts of the same player-windows.

G = sum(p*g) / sum(p), g = 1000 * (|a-y| - |x-y|). Positive favors the candidate x.
Diagnostics only: no verdict, threshold or approval lives here.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import product
from typing import Any

import numpy as np

SEED = 20261214
DRAWS = 10_000


@dataclass(frozen=True)
class Row:
    """One hitter-window. `p` is true future PA, `d` the wOBA denominator."""

    hitter: int
    cutoff: str
    season: int
    a: float
    x: float
    y: float
    p: float
    d: float
    pre_pa: float = 0.0


class PanelError(ValueError):
    """The panel cannot be scored: a duplicate, bad number, missing label or empty input."""


def _gain(rows: list[Row]) -> np.ndarray:
    """Per-row gain. Every estimator comes through here, so an invalid panel never scores."""
    if problems := row_problems(rows):
        raise PanelError("; ".join(problems[:5]))
    return np.array([1000.0 * (abs(r.a - r.y) - abs(r.x - r.y)) for r in rows])


def _wmean(g: np.ndarray, w: np.ndarray) -> float | None:
    total = float(w.sum())
    return None if total <= 0 else float((g * w).sum() / total)


def score(rows: list[Row], expected: set[tuple[int, str]] | None = None) -> dict[str, Any]:
    """Primary and companion estimates from unrounded predictions.

    Returns:
        Estimates (None when a weight total is zero), weighted MSE and RMSE for
        each arm, and the covariance identity terms.

    Args:
        rows: One row per hitter-cutoff cell.
        expected: When given, every (season, cutoff) cell in it must have a row.

    Raises:
        PanelError: On an empty panel, duplicate cell, missing label, nonfinite or
            nonpositive weight, or a missing expected cell. Zero-opportunity rows are not
            rate observations and belong in the eligibility ledger, not here.
    """
    g = _gain(rows)
    if expected is not None and (gone := missing_cells(rows, expected)):
        raise PanelError(f"expected cells have no rows: {gone[:5]}")
    p = np.array([r.p for r in rows])
    d = np.array([r.d for r in rows])
    hitters = np.array([r.hitter for r in rows])
    seasons = np.array([r.season for r in rows])
    per_hitter = [float(g[hitters == h].mean()) for h in np.unique(hitters)]
    per_season = [float(g[seasons == s].mean()) for s in np.unique(seasons)]
    out: dict[str, Any] = {
        "n": len(rows),
        "pa_weighted": _wmean(g, p),
        "equal_row": float(g.mean()),
        "equal_hitter": float(np.mean(per_hitter)),
        "denominator_weighted": _wmean(g, d),
        "equal_season": float(np.mean(per_season)),
    }
    if p.sum() > 0:
        out["covariance_gap"] = float(np.mean(p * g) - np.mean(p) * np.mean(g)) / float(np.mean(p))
        for arm in ("a", "x"):
            f = np.array([getattr(r, arm) for r in rows])
            y = np.array([r.y for r in rows])
            mse = float((p * (f - y) ** 2).sum() / p.sum())
            out[f"wmse_{arm}"] = mse
            out[f"wrmse_{arm}"] = mse**0.5
    return out


def crossed_bootstrap(
    rows: list[Row], by: str = "cutoff", draws: int = DRAWS, seed: int = SEED
) -> dict[str, Any]:
    """Owen crossed bootstrap over hitters and cutoffs (or seasons).

    Distinct hitter labels are resampled H times, distinct `by` labels T times,
    and each row's PA weight is multiplied by both multiplicities. Linear 2.5%
    and 97.5% quantiles of the recomputed ratio. A zero-total draw withholds
    the interval. A diagnostic: nominal coverage is not guaranteed.
    """
    if by not in ("cutoff", "season"):
        raise ValueError("by must be cutoff or season")
    g = _gain(rows)
    p = np.array([r.p for r in rows])
    hl = sorted({r.hitter for r in rows})
    tl = sorted({getattr(r, by) for r in rows})
    hi = np.array([hl.index(r.hitter) for r in rows])
    ti = np.array([tl.index(getattr(r, by)) for r in rows])
    rng = np.random.Generator(np.random.PCG64(seed))
    est = np.empty(draws)
    zero = 0
    for k in range(draws):
        hm = np.bincount(rng.integers(0, len(hl), len(hl)), minlength=len(hl))
        tm = np.bincount(rng.integers(0, len(tl), len(tl)), minlength=len(tl))
        w = p * hm[hi] * tm[ti]
        if w.sum() <= 0:
            zero += 1
            est[k] = np.nan
        else:
            est[k] = float((g * w).sum() / w.sum())
    if zero:
        return {"interval": None, "zero_total_draws": zero, "draws": draws}
    lo, hi_q = np.quantile(est, [0.025, 0.975])
    return {"interval": [float(lo), float(hi_q)], "zero_total_draws": 0, "draws": draws}


def effective_weight(rows: list[Row]) -> float:
    """Concentration (sum p)^2 / sum p^2 of the PA weights."""
    p = np.array([r.p for r in rows])
    return float(p.sum() ** 2 / (p**2).sum()) if (p**2).sum() > 0 else 0.0


FUTURE_BANDS = ((1, 29), (30, 59), (60, 89), (90, None))
PRE_BANDS = ((100, 199), (200, 399), (400, None))


def _band(value: float, bands: tuple[tuple[int, int | None], ...]) -> str | None:
    for lo, hi in bands:
        if value >= lo and (hi is None or value <= hi):
            return f"{lo}-{hi}" if hi is not None else f"{lo}+"
    return None


def band_contributions(rows: list[Row], future: bool = True) -> dict[str, float]:
    """Each band's share of G: sum over the band of p*g, divided by total p.

    Future-PA bands are diagnostics only: future opportunity is never a feature
    and never defines an actionable subgroup. Rows outside every band are left out,
    so the bands add up to G only when they cover all rows.
    """
    g = _gain(rows)
    total = sum(r.p for r in rows)
    out: dict[str, float] = {}
    if total <= 0:
        return out
    for r, gi in zip(rows, g, strict=True):
        key = _band(r.p if future else r.pre_pa, FUTURE_BANDS if future else PRE_BANDS)
        if key is not None:
            out[key] = out.get(key, 0.0) + r.p * float(gi) / total
    return out


def by_season(rows: list[Row]) -> dict[int, float | None]:
    """Signed PA-weighted effect for each season."""
    out: dict[int, float | None] = {}
    for s in sorted({r.season for r in rows}):
        part = [r for r in rows if r.season == s]
        out[s] = _wmean(_gain(part), np.array([r.p for r in part]))
    return out


def leave_one_season_out(rows: list[Row]) -> dict[int, float | None]:
    """G with each season removed in turn."""
    out: dict[int, float | None] = {}
    for s in sorted({r.season for r in rows}):
        part = [r for r in rows if r.season != s]
        out[s] = _wmean(_gain(part), np.array([r.p for r in part])) if part else None
    return out


def interval_score(lower: float, upper: float, y: float, penalty: float = 10.0) -> float:
    """U - L plus penalty times the distance outside the interval."""
    if lower > upper:
        raise ValueError("interval is not ordered")
    return upper - lower + penalty * max(lower - y, 0.0) + penalty * max(y - upper, 0.0)


def opportunity_mae(predicted: list[float], actual: list[float]) -> float:
    """Mean absolute PA error over every player, actual zeros included."""
    if not predicted or len(predicted) != len(actual):
        raise ValueError("need equal, nonempty lists")
    return float(np.mean(np.abs(np.array(predicted) - np.array(actual))))


def group_check(
    rows: list[Row],
    groups: dict[int, str],
    max_degradation: float = 1.0,
    min_rows: int = 30,
    min_dates: int = 5,
) -> dict[str, dict[str, Any]]:
    """Per registered group: rows, dates, G and whether support or degradation fails.

    Proposed diagnostics, not a safety proof. `groups` maps hitter to group.
    """
    out: dict[str, dict[str, Any]] = {}
    for name in sorted(set(groups.values())):
        part = [r for r in rows if groups.get(r.hitter) == name]
        g = _wmean(_gain(part), np.array([r.p for r in part])) if part else None
        dates = len({r.cutoff for r in part})
        out[name] = {
            "rows": len(part),
            "dates": dates,
            "g": g,
            "thin": len(part) < min_rows or dates < min_dates,
            "degraded": g is not None and g < -max_degradation,
        }
    return out


def shared_shock_clearance(
    season_values: tuple[float, float] = (0.5, 1.5),
    seasons_per_period: int = 2,
    boundary: float = 1.0,
) -> float:
    """Exact probability that a season-bootstrap lower bound clears the boundary in both periods.

    True gain is the mean of `season_values`. Each season is one of the two values
    with equal probability, independent across the two periods. The bootstrap lower
    bound of a period is the smallest mean any resample can give, which is its
    smallest season value. A period clears when that exceeds the boundary.
    """
    one = [min(combo) > boundary for combo in product(season_values, repeat=seasons_per_period)]
    p = sum(one) / len(one)
    return p * p


THRESHOLD_POINTS = (0.0, 0.5, 1.0, 2.0)


def effect_curve(g: float | None, interval: tuple[float, float] | None) -> dict[str, Any]:
    """Where the effect and its interval sit against 0, .5, 1 and 2 wOBA points.

    Used when no practical threshold is approved. It names no winner, leaves the
    approval field empty, and never treats an unapproved threshold as zero.
    """
    rows = [
        {
            "points": t,
            "estimate_above": None if g is None else g > t,
            "interval_above": None if interval is None else interval[0] > t,
        }
        for t in THRESHOLD_POINTS
    ]
    return {"approved_threshold": None, "curve": rows, "winner": None}


T975 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306,
        9: 2.262, 10: 2.228, 11: 2.201, 12: 2.179, 15: 2.131, 20: 2.086, 30: 2.042}  # fmt: skip


def t_quantile_975(df: int) -> float:
    """Two-sided 95% Student t critical value; between table rows, the larger (safer) one.

    The value falls as df rises, so an untabulated df takes the nearest tabulated df
    below it, and anything above 30 takes the df-30 value.
    """
    if df < 1:
        raise ValueError("df must be at least 1")
    return T975[max(k for k in T975 if k <= df)]


def _jack_var(rows: list[Row], key: Any) -> tuple[float, int, float] | None:
    """Delete-one-cluster jackknife variance of G, cluster count and G, or None."""
    labels = sorted({key(r) for r in rows})
    n = len(labels)
    full = _wmean(_gain(rows), np.array([r.p for r in rows]))
    if n < 2 or full is None:
        return None
    loo = []
    for lab in labels:
        part = [r for r in rows if key(r) != lab]
        v = _wmean(_gain(part), np.array([r.p for r in part])) if part else None
        if v is None:
            return None
        loo.append(v)
    arr = np.array(loo)
    return float((n - 1) / n * np.sum((arr - arr.mean()) ** 2)), n, full


def jackknife_t_interval(
    rows: list[Row], by: str = "season", two_way: bool = False
) -> dict[str, Any]:
    """Cluster-jackknife standard error with a t interval on (clusters - 1) degrees of freedom.

    Few-cluster practice (MacKinnon, Nielsen and Webb; Pustejovsky and Tipton): a
    delete-one-cluster variance with a t reference, not the normal, because cluster
    variance estimates are biased down and heavy-tailed when clusters are few.
    With `two_way`, hitters and `by` clusters combine as V_by + V_hitter - V_cell
    (Cameron, Gelbach and Miller); a nonpositive combination falls back to the larger
    one-way variance, and degrees of freedom use the smaller cluster count.
    A diagnostic, not a guarantee: check it against the stress suite.
    """
    if by not in ("cutoff", "season"):
        raise ValueError("by must be cutoff or season")
    main = _jack_var(rows, lambda r: getattr(r, by))
    if main is None:
        return {"interval": None, "reason": "fewer than two usable clusters"}
    var, n, full = main
    if two_way:
        hit = _jack_var(rows, lambda r: r.hitter)
        cell = _jack_var(rows, lambda r: (r.hitter, getattr(r, by)))
        if hit is None or cell is None:
            return {"interval": None, "reason": "fewer than two usable hitter clusters"}
        combined = var + hit[0] - cell[0]
        var = combined if combined > 0 else max(var, hit[0])
        n = min(n, hit[1])
    se = float(np.sqrt(var))
    t = t_quantile_975(n - 1)
    return {
        "g": full, "se": se, "df": n - 1, "clusters": n,
        "interval": [full - t * se, full + t * se], "t": t,
    }  # fmt: skip


def row_problems(rows: list[Row]) -> list[str]:
    """Reasons a panel cannot be scored: missing labels, bad numbers, repeated cells.

    A panel with any reason must hold, never be scored on what remains. Checks that each
    (hitter, cutoff) cell appears once, labels are present, and numbers are finite with
    positive PA weight.
    """
    why: list[str] = []
    seen: set[tuple[int, int, str]] = set()
    for i, r in enumerate(rows):
        if r.hitter is None or not r.cutoff or r.season is None:
            why.append(f"row {i}: missing hitter, cutoff or season label")
        nums = (r.a, r.x, r.y, r.p, r.d)
        if not all(isinstance(v, (int, float)) and np.isfinite(v) for v in nums):
            why.append(f"row {i}: nonfinite value")
        elif r.p <= 0:
            why.append(f"row {i}: nonpositive PA weight")
        elif r.d < 0:
            why.append(f"row {i}: negative denominator")
        cell = (r.hitter, r.season, r.cutoff)
        if cell in seen:
            why.append(f"row {i}: repeated cell {cell}")
        seen.add(cell)
    if not rows:
        why.append("no rows")
    return why


def missing_cells(rows: list[Row], expected: set[tuple[int, str]]) -> list[tuple[int, str]]:
    """Expected (season, cutoff) cells that have no row at all, i.e. a missed date."""
    present = {(r.season, r.cutoff) for r in rows}
    return sorted(expected - present)
