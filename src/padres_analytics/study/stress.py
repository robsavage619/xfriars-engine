"""Stress generator for the paired scorer: shared season shocks around a known true gain.

A draft for review. It estimates how often the scorer's interval clears a boundary
when the true gain is below it (false clearance) or above it (power). No statistician
has signed it, so the report always says `design_pending` and `signed_by` is None.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from padres_analytics.study import paired_score as ps

BASE_ERROR = 0.05
OUTCOME = 0.30


def panel(
    true_gain: float,
    seasons: int,
    hitters: int,
    cutoffs: int,
    shock_sd: float,
    noise_sd: float,
    rng: np.random.Generator,
) -> list[ps.Row]:
    """One panel whose row gains are `true_gain` plus a season shock plus noise (wOBA points).

    Each row is built so |actual - y| - |expected - y| equals the drawn gain / 1000
    exactly, so the generator's truth is the scorer's target.
    """
    shocks = rng.normal(0.0, shock_sd, seasons)
    rows: list[ps.Row] = []
    for s in range(seasons):
        for h in range(hitters):
            for c in range(cutoffs):
                gain = true_gain + shocks[s] + rng.normal(0.0, noise_sd)
                gain = float(np.clip(gain, -BASE_ERROR * 1000, 1000))
                exp_dev = BASE_ERROR
                act_dev = BASE_ERROR + gain / 1000
                rows.append(
                    ps.Row(
                        h, f"{2020 + s}-{c}", 2020 + s,
                        OUTCOME + act_dev, OUTCOME + exp_dev, OUTCOME,
                        float(rng.integers(20, 120)), 100.0,
                    )
                )  # fmt: skip
    return rows


def clearance_rate(
    true_gain: float,
    boundary: float,
    panels: int,
    seasons: int = 4,
    hitters: int = 10,
    cutoffs: int = 3,
    shock_sd: float = 1.0,
    noise_sd: float = 4.0,
    draws: int = 200,
    seed: int = 20261214,
) -> dict[str, Any]:
    """Share of panels whose season-bootstrap lower bound exceeds `boundary`."""
    rng = np.random.Generator(np.random.PCG64(seed))
    cleared = withheld = 0
    for _ in range(panels):
        rows = panel(true_gain, seasons, hitters, cutoffs, shock_sd, noise_sd, rng)
        iv = ps.crossed_bootstrap(rows, by="season", draws=draws)["interval"]
        if iv is None:
            withheld += 1
        elif iv[0] > boundary:
            cleared += 1
    return {
        "true_gain": true_gain, "boundary": boundary, "panels": panels,
        "cleared": cleared, "withheld": withheld, "rate": cleared / panels,
        "design_status": "design_pending", "signed_by": None,
    }  # fmt: skip
