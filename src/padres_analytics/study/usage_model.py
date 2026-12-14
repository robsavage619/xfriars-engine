"""Do per-pitcher run rates predict series bullpen runs, given who actually pitched?

Rolling origin over Retrosheet history. Every arm fits its own game shock on a held-out
season, so no arm inherits dispersion another arm already explains. The protocol and the
meaningful-gain threshold are fixed in the manifest before anything is scored.
"""

from __future__ import annotations

import json
import math
import random
from collections import defaultdict
from pathlib import Path
from statistics import fmean, pstdev
from typing import TYPE_CHECKING, Any, NamedTuple

from padres_analytics.study.calibrate import _rng, crps
from padres_analytics.study.calibration_table import (
    MIN_CELL_OUTS,
    SOURCE_WINDOW,
    Line,
    Unit,
    _consecutive,
    canonical,
    find_units,
    load_lines,
    sha,
)
from padres_analytics.study.series import _lognormal, _poisson

if TYPE_CHECKING:
    import duckdb

ARMS = ("league", "pitcher", "pitcher_fatigue", "placebo")
HALF_LIFE = 2.0
PRIOR_OUTS = 150
WINDOW = 8
SKIP_SEASONS = (2020,)
MEANINGFUL = 0.02
POWER_MULTIPLIER = 2.8
RESAMPLES = 2000
PRIOR_EXPOSURE = "2018-2019 were validation seasons in the diagnosis of the slot model"


class Fit(NamedTuple):
    """Rates and fatigue multipliers fit from seasons before an origin season."""

    league: float
    rates: dict[str, float]
    fatigue: dict[str, float]


def _window(origin: int) -> tuple[int, ...]:
    return tuple(s for s in range(origin - WINDOW, origin) if s not in SKIP_SEASONS)


def fit_rates(lines: list[Line], origin: int, appeared: dict[str, set[int]]) -> Fit:
    """Decayed, shrunk pitcher rates and pooled fatigue multipliers from seasons before origin."""
    seasons = set(_window(origin))
    pen = [x for x in lines if x.season in seasons and not x.starter]
    wo = wr = 0.0
    out_by: dict[str, float] = defaultdict(float)
    run_by: dict[str, float] = defaultdict(float)
    cell_o = [0] * 4
    cell_r = [0] * 4
    for x in pen:
        w = 0.5 ** ((origin - x.season) / HALF_LIFE)
        wo += w * x.outs
        wr += w * x.runs
        out_by[x.pit] += w * x.outs
        run_by[x.pit] += w * x.runs
        b = min(3, _consecutive(appeared[x.pit], x.day))
        cell_o[b] += x.outs
        cell_r[b] += x.runs
    if wo == 0:
        raise ValueError(f"NO_FIT_DATA: no bullpen outs before {origin}")
    league = wr / wo
    rates = {p: (run_by[p] + PRIOR_OUTS * league) / (out_by[p] + PRIOR_OUTS) for p in out_by}
    base = cell_r[0] / cell_o[0] if cell_o[0] else league
    fatigue = {"0": 1.0}
    for b in (1, 2, 3):
        thin = cell_o[b] < MIN_CELL_OUTS or base == 0
        fatigue[str(b)] = 1.0 if thin else max(0.05, (cell_r[b] / cell_o[b]) / base)
    return Fit(league, rates, fatigue)


class Context(NamedTuple):
    """Lookups shared by every arm."""

    mine: dict[tuple[str, str], list[Line]]
    appeared: dict[str, set[int]]


def context(lines: list[Line]) -> Context:
    """Bullpen lines by game and team, and the days each pitcher appeared."""
    mine: dict[tuple[str, str], list[Line]] = defaultdict(list)
    appeared: dict[str, set[int]] = defaultdict(set)
    for x in lines:
        appeared[x.pit].add(x.day)
        if not x.starter:
            mine[(x.game_id, x.team)].append(x)
    return Context(mine, appeared)


def game_means(unit: Unit, arm: str, fit: Fit, ctx: Context, rng: random.Random) -> list[float]:
    """Expected bullpen runs per game before shock, given the outs each pitcher threw."""
    rate = {p: fit.rates.get(p, fit.league) for p in unit.pitchers}
    if arm == "league":
        rate = dict.fromkeys(unit.pitchers, fit.league)
    elif arm == "placebo":
        values = list(rate.values())
        rng.shuffle(values)
        rate = dict(zip(unit.pitchers, values, strict=True))
    out = []
    for gid in unit.games:
        total = 0.0
        for x in ctx.mine[(gid, unit.team)]:
            f = fit.fatigue[str(min(3, _consecutive(ctx.appeared[x.pit], x.day)))]
            total += rate.get(x.pit, fit.league) * x.outs * (f if arm == "pitcher_fatigue" else 1.0)
        out.append(total)
    return out


def fit_shock(units: list[Unit], arm: str, fit: Fit, ctx: Context, seed: str) -> float:
    """Method of moments sd of the game shock from this arm's own residuals."""
    excess = []
    for u in units:
        rng = _rng(f"{seed}/shock/{u.uid}/{arm}")
        means = game_means(u, arm, fit, ctx, rng)
        for gid, mu in zip(u.games, means, strict=True):
            if mu > 0:
                y = sum(x.runs for x in ctx.mine[(gid, u.team)])
                excess.append(((y - mu) ** 2 - mu) / (mu * mu))
    return math.sqrt(max(0.0, fmean(excess))) if excess else 0.0


def draw(means: list[float], sd: float, rng: random.Random, draws: int) -> list[int]:
    """Series run draws: per game lognormal shock, then Poisson."""
    return [
        sum(_poisson(m * _lognormal(rng, sd), rng.random()) for m in means) for _ in range(draws)
    ]


def pick(units: list[Unit], count: int, seed: str) -> list[Unit]:
    """The `count` units with the lowest SHA-256 of seed and unit id."""
    return sorted(units, key=lambda u: sha(f"{seed}/{u.uid}".encode()))[:count]


def bootstrap(diffs: list[float], seed: str) -> dict[str, float]:
    """Mean, 95 percent interval and standard error of a paired difference."""
    rng = _rng(f"{seed}/bootstrap")
    means = sorted(fmean(rng.choices(diffs, k=len(diffs))) for _ in range(RESAMPLES))
    return {
        "mean": fmean(diffs),
        "low": means[int(0.025 * (RESAMPLES - 1))],
        "high": means[int(0.975 * (RESAMPLES - 1))],
        "se": pstdev(means),
    }


def label(vs_league: dict[str, float], vs_placebo: dict[str, float], base_crps: float) -> str:
    """Verdict label from the pre-registered rules."""
    if vs_league["low"] > 0:
        return "worse"
    if vs_league["high"] >= 0:
        detectable = POWER_MULTIPLIER * vs_league["se"]
        return "no_detectable_effect" if detectable <= MEANINGFUL * base_crps else "inconclusive"
    return "improved" if vs_placebo["high"] < 0 else "placebo_not_beaten"


def manifest(
    test: tuple[int, ...], seed: str, per_season: int, draws: int, second_look: bool, name: str
) -> dict[str, Any]:
    """The protocol, fixed before scoring."""
    return {
        "name": name,
        "test_seasons": list(test),
        "seed": seed,
        "per_season": per_season,
        "draws": draws,
        "half_life_seasons": HALF_LIFE,
        "prior_outs": PRIOR_OUTS,
        "window_seasons": WINDOW,
        "skipped_seasons": list(SKIP_SEASONS),
        "meaningful_gain_share_of_league_crps": MEANINGFUL,
        "power_multiplier": POWER_MULTIPLIER,
        "resamples": RESAMPLES,
        "arms": list(ARMS),
        "source": SOURCE_WINDOW,
        "prior_exposure": PRIOR_EXPOSURE,
        "second_look": second_look,
    }


def run(
    lines: list[Line],
    test: tuple[int, ...],
    seed: str,
    per_season: int,
    draws: int,
    second_look: bool = False,
    name: str = "usage-model",
) -> dict[str, Any]:
    """Score every arm on held-out series of each test season and decide the labels."""
    ctx = context(lines)
    scores: dict[str, list[float]] = {a: [] for a in ARMS}
    season_of: list[int] = []
    shocks: dict[str, dict[str, float]] = {}
    for t in test:
        season_lines = [x for x in lines if x.season == t]
        units = pick(find_units(season_lines)[0], per_season, seed)
        prior_units, _ = find_units([x for x in lines if x.season == t - 1])
        origin_fit = fit_rates(lines, t, ctx.appeared)
        shock_fit = fit_rates(lines, t - 1, ctx.appeared)
        sd = {a: fit_shock(prior_units, a, shock_fit, ctx, seed) for a in ARMS}
        shocks[str(t)] = sd
        for u in units:
            outcome = u.runs
            for arm in ARMS:
                means = game_means(u, arm, origin_fit, ctx, _rng(f"{seed}/{u.uid}/placebo"))
                sample = draw(means, sd[arm], _rng(f"{seed}/{u.uid}/{arm}/draws"), draws)
                scores[arm].append(crps(sample, outcome))
            season_of.append(t)
    if not season_of:
        raise ValueError("NO_SERIES: no held-out series in the test seasons")
    base = fmean(scores["league"])
    result: dict[str, Any] = {
        "manifest": manifest(test, seed, per_season, draws, second_look, name),
        "series": len(season_of),
        "mean_crps": {a: fmean(scores[a]) for a in ARMS},
        "shock_sd": shocks,
        "labels": {},
        "comparisons": {},
        "per_season": {},
    }
    for arm in ("pitcher", "pitcher_fatigue"):
        d = [a - b for a, b in zip(scores[arm], scores["league"], strict=True)]
        dp = [a - b for a, b in zip(scores[arm], scores["placebo"], strict=True)]
        vs_league = bootstrap(d, f"{seed}/{arm}")
        vs_placebo = bootstrap(dp, f"{seed}/{arm}/placebo")
        result["comparisons"][arm] = {
            "vs_league": vs_league,
            "vs_placebo": vs_placebo,
            "detectable": POWER_MULTIPLIER * vs_league["se"],
            "meaningful_gain": MEANINGFUL * base,
        }
        result["labels"][arm] = label(vs_league, vs_placebo, base)
        result["per_season"][arm] = {
            str(t): fmean([x for x, s in zip(d, season_of, strict=True) if s == t])
            for t in test
            if t in season_of
        }
    result["second_look"] = second_look
    return result


def load(conn: duckdb.DuckDBPyConnection, test: tuple[int, ...]) -> list[Line]:
    """Every season any arm may read, from the earliest shock window through the last test."""
    first = min(test) - 1 - WINDOW
    return load_lines(conn, tuple(range(first, max(test) + 1)))


def append_ledger(path: Path, result: dict[str, Any]) -> None:
    """Append one line per scoring run. A changed manifest under an existing name is refused."""
    from datetime import UTC, datetime

    m = result["manifest"]
    digest = sha(canonical(m))
    if path.exists():
        for raw in path.read_text(encoding="utf-8").splitlines():
            old = json.loads(raw)
            same = old.get("kind") == "usage_model" and old["name"] == m["name"]
            if same and old["manifest_sha256"] != digest:
                raise ValueError(f"MANIFEST_CHANGED: {m['name']} already has a ledger line")
    line = {
        "kind": "usage_model",
        "at": datetime.now(UTC).isoformat(),
        "name": m["name"],
        "manifest_sha256": digest,
        "labels": result["labels"],
        "intervals": {a: c["vs_league"] for a, c in result["comparisons"].items()},
        "detectable": {a: c["detectable"] for a, c in result["comparisons"].items()},
        "series": result["series"],
        "second_look": result["second_look"],
    }
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(line, sort_keys=True) + "\n")
