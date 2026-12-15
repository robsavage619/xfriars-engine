"""Stress generator for the paired scorer: shared season shocks around a known true gain.

A draft for review. It estimates how often the scorer's interval clears a boundary
when the true gain is below it (false clearance) or above it (power), across the
scenarios a reviewer asked for. No statistician has signed it, so every report says
`design_pending` and `signed_by` is None.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Any

import numpy as np

from padres_analytics.study import paired_score as ps

BASE_ERROR = 0.05
OUTCOME = 0.30
SEED = 20261214


@dataclass(frozen=True)
class Scenario:
    """One generator setting. Gains are in wOBA points."""

    seasons: int = 4
    hitters: int = 10
    cutoffs: int = 3
    shock_sd: float = 1.0
    noise_sd: float = 4.0
    hitter_sd: float = 0.0
    hitter_season_sd: float = 0.0
    cutoff_corr: float = 0.0
    df: float | None = None
    pa_shock_corr: float = 0.0
    dropout: float = 0.0
    floor: float = -BASE_ERROR * 1000


def _draw(rng: np.random.Generator, sd: float, df: float | None, size: int | None = None) -> Any:
    """Normal, or Student t scaled to the same standard deviation (df > 2)."""
    if df is None:
        return rng.normal(0.0, sd, size)
    return rng.standard_t(df, size) * sd * math.sqrt((df - 2.0) / df)


def panel(true_gain: float, sc: Scenario, rng: np.random.Generator) -> list[ps.Row]:
    """One panel whose row gains follow the scenario.

    Each row is built so |actual - y| - |expected - y| equals the drawn gain / 1000
    exactly (above the floor), so the generator's truth is the scorer's target.
    """
    shocks = _draw(rng, sc.shock_sd, sc.df, sc.seasons)
    hit = _draw(rng, sc.hitter_sd, sc.df, sc.hitters) if sc.hitter_sd else np.zeros(sc.hitters)
    rows: list[ps.Row] = []
    for s in range(sc.seasons):
        for h in range(sc.hitters):
            if sc.dropout and rng.random() < sc.dropout:
                continue
            hs = float(_draw(rng, sc.hitter_season_sd, sc.df)) if sc.hitter_season_sd else 0.0
            shared = float(_draw(rng, sc.noise_sd, sc.df))
            for c in range(sc.cutoffs):
                own = float(_draw(rng, sc.noise_sd, sc.df))
                noise = math.sqrt(sc.cutoff_corr) * shared + math.sqrt(1 - sc.cutoff_corr) * own
                gain = true_gain + shocks[s] + hit[h] + hs + noise
                gain = float(np.clip(gain, sc.floor, 1000))
                weight = float(rng.integers(20, 120)) * max(0.2, 1 + sc.pa_shock_corr * shocks[s])
                act_dev = BASE_ERROR + gain / 1000
                rows.append(
                    ps.Row(
                        h, f"{2020 + s}-{c}", 2020 + s,
                        OUTCOME + act_dev, OUTCOME + BASE_ERROR, OUTCOME, weight, 100.0,
                    )
                )  # fmt: skip
    return rows


def centered_gain(sc: Scenario, target: float, panels: int = 400, seed: int = SEED + 7) -> float:
    """The generator gain whose scorer-level expectation is `target`.

    PA weights tied to shocks and a binding floor both move the weighted mean away
    from the drawn gain, so a "boundary" panel would otherwise sit above or below
    the boundary. Two rounds of Monte Carlo correction.
    """
    gain = target
    for r in range(2):
        rng = np.random.Generator(np.random.PCG64(seed + r))
        vals = []
        for _ in range(panels):
            g = ps.score(panel(gain, sc, rng))["pa_weighted"]
            if g is not None:
                vals.append(g)
        gain -= float(np.mean(vals)) - target
    return gain


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Wilson score interval for a binomial rate."""
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return c - h, c + h


def clearance_rate(
    true_gain: float,
    boundary: float,
    panels: int,
    sc: Scenario | None = None,
    draws: int = 200,
    seed: int = SEED,
    method: str = "bootstrap",
    centered: bool = False,
) -> dict[str, Any]:
    """Share of panels whose season-level lower bound exceeds `boundary`.

    `method` is `bootstrap` (crossed bootstrap by season), `jackknife_t` or `jackknife_t2`
    (two-way). `centered` shifts the drawn gain so the scorer's expected gain is the boundary.

    Each panel gets its own bootstrap seed. A panel whose interval is withheld is
    counted separately and is not counted as cleared.
    """
    sc = sc or Scenario()
    if centered:
        true_gain = centered_gain(sc, true_gain)
    rng = np.random.Generator(np.random.PCG64(seed))
    cleared = withheld = 0
    for k in range(panels):
        rows = panel(true_gain, sc, rng)
        if len({r.season for r in rows}) < 2:
            withheld += 1
            continue
        if method in ("jackknife_t", "jackknife_t2"):
            iv = ps.jackknife_t_interval(rows, "season", method == "jackknife_t2")["interval"]
        else:
            boot = ps.crossed_bootstrap(rows, by="season", draws=draws, seed=seed + 1 + k)
            iv = boot["interval"]
        if iv is None:
            withheld += 1
        elif iv[0] > boundary:
            cleared += 1
    lo, hi = wilson(cleared, panels)
    return {
        "true_gain": true_gain, "boundary": boundary, "panels": panels, "draws": draws,
        "cleared": cleared, "withheld": withheld, "rate": cleared / panels,
        "wilson95": [lo, hi], "design_status": "design_pending", "signed_by": None,
    }  # fmt: skip


SCENARIOS: dict[str, Scenario] = {
    "base": Scenario(),
    "hitter_effects": Scenario(hitter_sd=3.0, hitter_season_sd=2.0),
    "shock_dominant": Scenario(shock_sd=2.0, noise_sd=1.0),
    "heavy_tails": Scenario(df=3.0),
    "two_seasons": Scenario(seasons=2),
    "three_seasons": Scenario(seasons=3),
    "six_seasons": Scenario(seasons=6),
    "unbalanced": Scenario(dropout=0.3),
    "pa_tied_to_shock": Scenario(pa_shock_corr=0.8),
    "correlated_cutoffs": Scenario(cutoff_corr=0.7),
    "binding_floor": Scenario(noise_sd=30.0, floor=-20.0),
}


def suite(
    boundary: float = 1.0,
    panels: int = 200,
    draws: int = 200,
    seed: int = SEED,
    method: str = "bootstrap",
    centered: bool = False,
) -> dict[str, dict[str, Any]]:
    """Boundary-row clearance for every scenario."""
    return {
        name: clearance_rate(boundary, boundary, panels, sc, draws, seed, method, centered)
        for name, sc in SCENARIOS.items()
    }


def with_gain(sc: Scenario, **kw: Any) -> Scenario:
    """A copy of a scenario with some fields changed."""
    return replace(sc, **kw)


def swap_arms(rows: list[ps.Row]) -> list[ps.Row]:
    """The same panel with the two arms exchanged, so every row gain changes sign."""
    return [replace(r, a=r.x, x=r.a) for r in rows]


def identical_arms(rows: list[ps.Row]) -> list[ps.Row]:
    """The same panel with arm A copied from arm X, so every row gain is exactly zero."""
    return [replace(r, a=r.x) for r in rows]


def two_period_clearance(
    true_gain: float,
    boundary: float,
    panels: int,
    sc: Scenario | None = None,
    seed: int = SEED,
) -> dict[str, Any]:
    """Share of panel pairs where both disjoint periods clear the boundary (jackknife t).

    Periods are independent panels of the same scenario; the decision needs both.
    """
    sc = sc or Scenario()
    rng = np.random.Generator(np.random.PCG64(seed))
    cleared = 0
    for _ in range(panels):
        ok = True
        for _period in range(2):
            iv = ps.jackknife_t_interval(panel(true_gain, sc, rng), "season", True)["interval"]
            ok = ok and iv is not None and iv[0] > boundary
        cleared += ok
    lo, hi = wilson(cleared, panels)
    return {
        "panels": panels, "cleared": cleared, "rate": cleared / panels, "wilson95": [lo, hi],
        "design_status": "design_pending", "signed_by": None,
    }  # fmt: skip


def risk_report(
    results: dict[str, dict[str, Any]], tolerance: float = 0.05, alpha: float = 0.05
) -> dict[str, Any]:
    """Plan 5.2 item 7 on false-clearance rows: Bonferroni-adjusted upper Wilson bound per row.

    The z value is the two-sided normal quantile at alpha / (2 * rows), so all rows hold
    together at level `1 - alpha`. A row passes when its adjusted upper bound is at or
    below `tolerance`. Overall `ok` needs every row to pass; any failure keeps the method
    exploratory. Power rows (lower bound >= .80 at twice the boundary) are not scored here.
    """
    from statistics import NormalDist

    m = len(results)
    if m == 0:
        raise ValueError("no scenarios to report")
    z = NormalDist().inv_cdf(1 - alpha / (2 * m))
    rows = {}
    for name, r in results.items():
        lo, hi = wilson(r["cleared"], r["panels"], z)
        rows[name] = {"rate": r["rate"], "upper": hi, "passes": hi <= tolerance, "lower": lo}
    return {
        "z": z, "tolerance": tolerance, "scenarios": m, "rows": rows,
        "ok": all(v["passes"] for v in rows.values()),
        "design_status": "design_pending", "signed_by": None,
    }  # fmt: skip


def power_report(
    boundary: float = 1.0,
    panels: int = 1000,
    seed: int = SEED,
    floor: float = 0.80,
    alpha: float = 0.05,
) -> dict[str, Any]:
    """Plan 5.2 item 7 power rows: lower Wilson bound of clearance at twice the boundary.

    Uses the centered two-way jackknife-t interval. A scenario passes when its
    Bonferroni-adjusted lower bound is at least `floor`. Joint power over two periods is
    not computed here; it needs `two_period_clearance`.
    """
    from statistics import NormalDist

    z = NormalDist().inv_cdf(1 - alpha / (2 * len(SCENARIOS)))
    rows = {}
    for name, sc in SCENARIOS.items():
        r = clearance_rate(
            2 * boundary, boundary, panels, sc, seed=seed, method="jackknife_t2", centered=True
        )
        lo, _ = wilson(r["cleared"], panels, z)
        rows[name] = {"power": r["rate"], "lower": lo, "passes": lo >= floor}
    return {
        "z": z, "floor": floor, "rows": rows, "ok": all(v["passes"] for v in rows.values()),
        "design_status": "design_pending", "signed_by": None,
    }  # fmt: skip


def real_hitting(seasons: int, shock_sd: float = 1.9) -> Scenario:
    """Variance components measured on the laptop xwOBA-versus-wOBA panel, scaled to 40 hitters.

    Measured: row noise SD 17.9, season shock SD 1.9 (0.6 inside 2021 to 2024), hitter effect SD
    about 1.6 (not distinguishable from zero). 300 hitters are stood in for by 40 with hitter
    and row noise divided by sqrt(300 / 40), so the variance of the hitter average (SD squared
    over hitters) matches 300 hitters and a panel is cheap to score. Stand-in arms, not the
    lab's forecast arms.
    """
    k = math.sqrt(300 / 40)
    return Scenario(
        seasons=seasons, hitters=40, cutoffs=1, shock_sd=shock_sd,
        noise_sd=17.9 / k, hitter_sd=1.6 / k,
    )  # fmt: skip


def feasibility(
    seasons: tuple[int, ...] = (3, 4, 6, 8),
    gains: tuple[float, ...] = (1.0, 2.0, 3.0),
    boundary: float = 1.0,
    shock_sds: tuple[float, ...] = (1.9, 0.6),
    panels: int = 400,
    seed: int = SEED,
) -> list[dict[str, Any]]:
    """Share of panels that clear `boundary` at each seasons, true gain and season shock SD.

    Uses the centered two-way jackknife-t interval. Reports what the design can detect under
    measured variance components; it sets no threshold and passes or fails nothing.
    """
    out = []
    for sd in shock_sds:
        for n in seasons:
            for g in gains:
                r = clearance_rate(
                    g, boundary, panels, real_hitting(n, sd), seed=seed,
                    method="jackknife_t2", centered=True,
                )  # fmt: skip
                out.append(
                    {"seasons": n, "true_gain": g, "shock_sd": sd, "power": r["rate"],
                     "wilson95": r["wilson95"], "design_status": "design_pending"}
                )  # fmt: skip
    return out
