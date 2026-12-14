"""Held-out check that the series model beats a no-pitcher-information benchmark.

The benchmark is the league rate times realized outs with the model's own game shock, so
the model must earn its score from pitcher information, not from dispersion.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
from pathlib import Path
from statistics import fmean
from typing import Any

from padres_analytics.study.series import Assignment, Model, _lognormal, _poisson, run


def crps(sample: list[int], actual: int) -> float:
    """Continuous ranked probability score of an equally weighted sample."""
    n = len(sample)
    ordered = sorted(sample)
    spread = sum(x * (2 * i - n + 1) for i, x in enumerate(ordered))
    return sum(abs(x - actual) for x in ordered) / n - spread / (n * n)


def _rng(text: str) -> random.Random:
    return random.Random(int(hashlib.sha256(text.encode()).hexdigest(), 16))


def append_ledger(path: Path, verdict: dict[str, Any], model_raw: str, table_raw: str) -> None:
    """Append one line per scoring attempt. Earlier lines are never rewritten."""
    from datetime import UTC, datetime

    line = {
        "at": datetime.now(UTC).isoformat(),
        "model_sha256": hashlib.sha256(model_raw.encode()).hexdigest(),
        "table_sha256": hashlib.sha256(table_raw.encode()).hexdigest(),
        "status": verdict["status"],
        "interval": verdict["interval"],
        "series": verdict["series"],
        "excluded": verdict["excluded"],
    }
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(line, sort_keys=True) + "\n")


def calibrate(model: Model, table: dict[str, Any], base: Path) -> dict[str, Any]:
    """Score every held-out series, model against benchmark, and decide the label.

    Args:
        model: Frozen model.
        table: Held-out table: minimum_series, league_rate, draws, seed, bootstrap and
            series sorted by date. Each series has date, packet path, assignment, outs_by_game
            and actual_runs.
        base: Directory the packet paths are relative to.

    Returns:
        status (passed, failed or insufficient), mean_diff (model minus benchmark, negative is
        better), a 95 percent interval, the series count and the share improved.
    """
    rows = table["series"]
    if [r["date"] for r in rows] != sorted(r["date"] for r in rows):
        raise ValueError("series must be sorted by date")
    draws = table["draws"]
    diffs = []
    excluded: dict[str, int] = {}
    for i, row in enumerate(rows):
        packet = json.loads((base / row["packet"]).read_text(encoding="utf-8"))
        mapping = {k: Assignment.model_validate(v) for k, v in row["assignment"].items()}
        outs = row["outs_by_game"]
        used = {str(p) for a in mapping.values() for p in (a.pitcher, *a.fallback)}
        try:
            simulated = run(
                packet,
                model,
                {"actual": mapping},
                "base",
                draws,
                f"{table['seed']}/{i}",
                demand_override=outs,
                only=used,
            )["actual"]
        except ValueError as exc:
            if not str(exc).startswith("UNALLOCATED"):
                raise
            excluded["UNALLOCATED"] = excluded.get("UNALLOCATED", 0) + 1
            continue
        rng = _rng(f"{table['seed']}/bench/{i}")
        bench = [
            sum(
                _poisson(
                    table["league_rate"] * o * _lognormal(rng, model.game_shock_sd), rng.random()
                )
                for o in outs
            )
            for _ in range(draws)
        ]
        diffs.append(crps(simulated, row["actual_runs"]) - crps(bench, row["actual_runs"]))
    spec = table["bootstrap"]
    rng = _rng(f"{spec['seed']}/bootstrap")
    means = sorted(
        fmean(rng.choices(diffs, k=len(diffs))) if diffs else math.nan
        for _ in range(spec["resamples"])
    )
    low = means[int(0.025 * (len(means) - 1))] if means else None
    high = means[int(0.975 * (len(means) - 1))] if means else None
    skipped = sum(excluded.values())
    enough = len(diffs) >= table["minimum_series"] and skipped <= 0.05 * len(rows)
    if not enough:
        status = "insufficient"
    else:
        status = "passed" if high is not None and high < 0 else "failed"
    return {
        "status": status,
        "series": len(diffs),
        "excluded": excluded,
        "mean_diff": fmean(diffs) if diffs else None,
        "interval": [low, high],
        "improved_fraction": (sum(d < 0 for d in diffs) / len(diffs)) if diffs else None,
    }
