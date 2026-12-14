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


def fit_rates(
    lines: list[Line], origin: int, appeared: dict[str, set[int]], prior: int = PRIOR_OUTS
) -> Fit:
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
    rates = {p: (run_by[p] + prior * league) / (out_by[p] + prior) for p in out_by}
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
        "slope": result.get("slope"),
    }
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(line, sort_keys=True) + "\n")


RESP_ARMS = {"resp_k600": ("resp", 600), "resp_k150": ("resp", 150), "mound_k600": ("mound", 600)}
PRIMARY = "resp_k600"
DECISION_THRESHOLD = 0.05
ELIGIBLE_OUTS = 150
REASSIGNED_OUTS = 3


def fit_responsible(
    lines: list[Line],
    origin: int,
    resp: dict[tuple[str, str], int],
    prior: int,
) -> tuple[Fit, dict[str, float]]:
    """Shrunk relative quality from responsible runs, scaled to the league mound rate.

    Returns the fit (rates in mound-run units, so the target stays comparable) and each
    pitcher's decayed outs.
    """
    seasons = set(_window(origin))
    pen = [x for x in lines if x.season in seasons and not x.starter]
    wo = wr = wm = 0.0
    out_by: dict[str, float] = defaultdict(float)
    run_by: dict[str, float] = defaultdict(float)
    for x in pen:
        w = 0.5 ** ((origin - x.season) / HALF_LIFE)
        r = resp.get((x.game_id, x.pit), 0)
        wo += w * x.outs
        wr += w * r
        wm += w * x.runs
        out_by[x.pit] += w * x.outs
        run_by[x.pit] += w * r
    if wo == 0 or wr == 0:
        raise ValueError(f"NO_FIT_DATA: no bullpen outs or responsible runs before {origin}")
    league_resp = wr / wo
    league = wm / wo
    rates = {
        p: league * ((run_by[p] + prior * league_resp) / (out_by[p] + prior)) / league_resp
        for p in out_by
    }
    return Fit(league, rates, dict.fromkeys("0123", 1.0)), dict(out_by)


def decision_gap(fit: Fit, weighted_outs: dict[str, float]) -> float:
    """Runs saved by moving three outs from a 10th to a 90th percentile reliever."""
    rates = sorted(r for p, r in fit.rates.items() if weighted_outs.get(p, 0.0) >= ELIGIBLE_OUTS)
    if len(rates) < 10:
        raise ValueError("NO_DECISION_GAP: fewer than 10 eligible relievers")
    lo, hi = rates[int(0.1 * (len(rates) - 1))], rates[int(0.9 * (len(rates) - 1))]
    return REASSIGNED_OUTS * (hi - lo)


def slope(x: list[float], y: list[float]) -> float:
    """Least squares slope of y on x with an intercept."""
    mx, my = fmean(x), fmean(y)
    var = sum((a - mx) ** 2 for a in x)
    return sum((a - mx) * (b - my) for a, b in zip(x, y, strict=True)) / var if var else 0.0


def slope_interval(x: list[float], y: list[float], seed: str) -> dict[str, float]:
    """Slope and a 95 percent bootstrap interval over series."""
    rng = _rng(f"{seed}/slope")
    idx = range(len(x))
    draws = []
    for _ in range(RESAMPLES):
        pick_ = rng.choices(idx, k=len(x))
        draws.append(slope([x[i] for i in pick_], [y[i] for i in pick_]))
    draws.sort()
    return {
        "b": slope(x, y),
        "low": draws[int(0.025 * (RESAMPLES - 1))],
        "high": draws[int(0.975 * (RESAMPLES - 1))],
    }


def responsible_label(
    b: dict[str, float], gap: float, vs_placebo: dict[str, float], threshold: float
) -> str:
    """Label from the slope interval, the decision gap and the placebo comparison."""
    if b["low"] > 0 and vs_placebo["high"] < 0:
        return "information_detected"
    if b["high"] * gap < threshold:
        return "no_decision_sized_information"
    return "inconclusive"


def reconcile(primary: dict[str, Any], looks: list[dict[str, Any]]) -> str:
    """The primary label stands only if every second look has the same slope direction."""
    sign = primary["slope"]["b"] > 0
    if any((r["slope"]["b"] > 0) != sign for r in looks):
        return "inconclusive"
    return primary["labels"][PRIMARY]


def run_responsible(
    lines: list[Line],
    resp: dict[tuple[str, str], int],
    test: tuple[int, ...],
    seed: str,
    per_season: int,
    draws: int,
    second_look: bool = False,
    name: str = "usage-responsible",
    threshold: float = DECISION_THRESHOLD,
) -> dict[str, Any]:
    """Score responsible-run arms on held-out series and decide the decision-sized label."""
    ctx = context(lines)
    arms = ("league", *RESP_ARMS, "placebo")
    scores: dict[str, list[float]] = {a: [] for a in arms}
    xs: list[float] = []
    ys: list[float] = []
    season_of: list[int] = []
    gaps: dict[str, float] = {}
    shocks: dict[str, dict[str, float]] = {}
    for t in test:
        units = pick(find_units([x for x in lines if x.season == t])[0], per_season, seed)
        prior_units, _ = find_units([x for x in lines if x.season == t - 1])
        fits: dict[str, Fit] = {}
        shock_fits: dict[str, Fit] = {}
        for arm, (kind, k) in RESP_ARMS.items():
            if kind == "resp":
                fits[arm], weights = fit_responsible(lines, t, resp, k)
                shock_fits[arm], _ = fit_responsible(lines, t - 1, resp, k)
                if arm == PRIMARY:
                    gaps[str(t)] = decision_gap(fits[arm], weights)
            else:
                fits[arm] = fit_rates(lines, t, ctx.appeared, k)
                shock_fits[arm] = fit_rates(lines, t - 1, ctx.appeared, k)
        fits["league"], shock_fits["league"] = fits[PRIMARY], shock_fits[PRIMARY]
        fits["placebo"], shock_fits["placebo"] = fits[PRIMARY], shock_fits[PRIMARY]
        kinds = {"league": "league", "placebo": "placebo"}
        sd = {
            a: fit_shock(prior_units, kinds.get(a, "pitcher"), shock_fits[a], ctx, f"{seed}/{a}")
            for a in arms
        }
        shocks[str(t)] = sd
        for u in units:
            means = {
                a: game_means(
                    u, kinds.get(a, "pitcher"), fits[a], ctx, _rng(f"{seed}/{u.uid}/placebo")
                )
                for a in arms
            }
            for a in arms:
                sample = draw(means[a], sd[a], _rng(f"{seed}/{u.uid}/{a}/draws"), draws)
                scores[a].append(crps(sample, u.runs))
            xs.append(sum(means[PRIMARY]) - sum(means["league"]))
            ys.append(u.runs - sum(means["league"]))
            season_of.append(t)
    if not season_of:
        raise ValueError("NO_SERIES: no held-out series in the test seasons")
    base = fmean(scores["league"])
    gap = fmean([gaps[str(t)] for t in season_of])
    b = slope_interval(xs, ys, seed)
    result: dict[str, Any] = {
        "manifest": manifest_responsible(
            test, seed, per_season, draws, second_look, name, threshold
        ),
        "series": len(season_of),
        "mean_crps": {a: fmean(scores[a]) for a in arms},
        "shock_sd": shocks,
        "comparisons": {},
        "slope": {**b, "gap": gap, "effect": b["b"] * gap, "effect_high": b["high"] * gap},
        "decision_gap_by_season": gaps,
        "labels": {},
        "second_look": second_look,
    }
    for arm in RESP_ARMS:
        d = [a - c for a, c in zip(scores[arm], scores["league"], strict=True)]
        dp = [a - c for a, c in zip(scores[arm], scores["placebo"], strict=True)]
        vs_league = bootstrap(d, f"{seed}/{arm}")
        result["comparisons"][arm] = {
            "vs_league": vs_league,
            "vs_placebo": bootstrap(dp, f"{seed}/{arm}/placebo"),
            "detectable": POWER_MULTIPLIER * vs_league["se"],
            "meaningful_gain": MEANINGFUL * base,
        }
    result["labels"][PRIMARY] = responsible_label(
        b, gap, result["comparisons"][PRIMARY]["vs_placebo"], threshold
    )
    return result


def manifest_responsible(
    test: tuple[int, ...],
    seed: str,
    per_season: int,
    draws: int,
    second_look: bool,
    name: str,
    threshold: float,
) -> dict[str, Any]:
    """The protocol, fixed before scoring."""
    base = manifest(test, seed, per_season, draws, second_look, name)
    base.update(
        {
            "arms": ["league", *RESP_ARMS, "placebo"],
            "primary": PRIMARY,
            "arm_priors": {a: k for a, (_, k) in RESP_ARMS.items()},
            "decision_threshold_runs": threshold,
            "reassigned_outs": REASSIGNED_OUTS,
            "eligible_outs": ELIGIBLE_OUTS,
            "prior_exposure": "2015-2019 and 2023-2025 were scored by usage-model v1",
        }
    )
    return base


SELECTION_NOTE = (
    "Relievers are chosen by game state, so the slope is an association under realized "
    "usage, not proof that assigning a better reliever would save runs."
)


class UnitSums(NamedTuple):
    """One series' weighted cross products after removing its own mean."""

    sxy: float
    sxx: float


def within_data(
    units: list[Unit], fit: Fit, ctx: Context
) -> tuple[list[UnitSums], list[tuple[float, float]], int]:
    """Per series fixed effect sums, pitcher deviations weighted by outs, and skipped series."""
    sums: list[UnitSums] = []
    devs: list[tuple[float, float]] = []
    skipped = 0
    for u in units:
        games = []
        for gid in u.games:
            rows = ctx.mine[(gid, u.team)]
            outs = sum(x.outs for x in rows)
            if outs > 0:
                games.append((rows, outs))
        if len(games) < 2:
            skipped += 1
            continue
        rate = {p: fit.rates.get(p, fit.league) for p in u.pitchers}
        total = sum(o for _, o in games)
        rbar = sum(rate.get(x.pit, fit.league) * x.outs for rows, _ in games for x in rows) / total
        obs = [
            (
                sum(x.outs * (rate.get(x.pit, fit.league) - rbar) for x in rows) / o,
                sum(x.runs for x in rows) / o - rbar,
                float(o),
            )
            for rows, o in games
        ]
        w = sum(o for _, _, o in obs)
        xm = sum(o * x for x, _, o in obs) / w
        ym = sum(o * y for _, y, o in obs) / w
        sums.append(
            UnitSums(
                sum(o * (x - xm) * (y - ym) for x, y, o in obs),
                sum(o * (x - xm) ** 2 for x, _, o in obs),
            )
        )
        by_pit: dict[str, int] = defaultdict(int)
        for rows, _ in games:
            for x in rows:
                by_pit[x.pit] += x.outs
        devs.extend((rate.get(p, fit.league) - rbar, float(o)) for p, o in by_pit.items())
    return sums, devs, skipped


def pooled_slope(sums: list[UnitSums]) -> float:
    """Weighted least squares slope from per series sums."""
    sxx = sum(s.sxx for s in sums)
    return sum(s.sxy for s in sums) / sxx if sxx else 0.0


def within_slope(sums: list[UnitSums], seed: str) -> dict[str, float]:
    """Slope and a 95 percent bootstrap interval over series."""
    rng = _rng(f"{seed}/within")
    n = len(sums)
    draws = sorted(
        pooled_slope([sums[i] for i in rng.choices(range(n), k=n)]) for _ in range(RESAMPLES)
    )
    return {
        "b": pooled_slope(sums),
        "low": draws[int(0.025 * (RESAMPLES - 1))],
        "high": draws[int(0.975 * (RESAMPLES - 1))],
    }


def weighted_quantile(pairs: list[tuple[float, float]], q: float) -> float:
    """Quantile of values with weights."""
    ordered = sorted(pairs)
    cut = q * sum(w for _, w in ordered)
    run = 0.0
    for v, w in ordered:
        run += w
        if run >= cut:
            return v
    return ordered[-1][0]


def within_gap(devs: list[tuple[float, float]]) -> float:
    """Runs saved by moving three outs between a 10th and a 90th percentile bullpen mate."""
    if not devs:
        raise ValueError("NO_DECISION_GAP: no pitcher deviations")
    return REASSIGNED_OUTS * (weighted_quantile(devs, 0.9) - weighted_quantile(devs, 0.1))


def within_label(b: dict[str, float], gap: float, threshold: float) -> str:
    """Label from the slope interval and the within-bullpen gap."""
    if b["low"] > 0:
        return "association_detected"
    if b["high"] * gap < threshold:
        return "none_detected_bounded"
    return "inconclusive"


def run_within(
    lines: list[Line],
    resp: dict[tuple[str, str], int],
    test: tuple[int, ...],
    seed: str,
    per_season: int,
    second_look: bool = False,
    name: str = "usage-within",
    threshold: float = DECISION_THRESHOLD,
) -> dict[str, Any]:
    """Within-series slope of actual on predicted run rate with a fixed effect per series."""
    ctx = context(lines)
    sums: list[UnitSums] = []
    devs: list[tuple[float, float]] = []
    gap_by_season: dict[str, float] = {}
    skipped = 0
    for t in test:
        units = pick(find_units([x for x in lines if x.season == t])[0], per_season, seed)
        fit, _ = fit_responsible(lines, t, resp, RESP_ARMS[PRIMARY][1])
        s, d, n = within_data(units, fit, ctx)
        sums.extend(s)
        devs.extend(d)
        skipped += n
        if d:
            gap_by_season[str(t)] = within_gap(d)
    if not sums:
        raise ValueError("NO_SERIES: no held-out series in the test seasons")
    gap = within_gap(devs)
    b = within_slope(sums, seed)
    ceiling = f"D_within {gap:.4f} runs per three-out swap" + (
        f" is below the threshold {threshold}: no calibration of these rates can reach it"
        if gap < threshold
        else f" is at or above the threshold {threshold}"
    )
    base = manifest_responsible(test, seed, per_season, 0, second_look, name, threshold)
    base.update({"measure": "within_series_slope", "arms": [PRIMARY], "draws": 0})
    return {
        "ceiling": ceiling,
        "manifest": base,
        "series": len(sums),
        "skipped_series": skipped,
        "slope": {**b, "gap": gap, "effect": b["b"] * gap, "effect_high": b["high"] * gap},
        "gap_by_season": gap_by_season,
        "labels": {PRIMARY: within_label(b, gap, threshold)},
        "comparisons": {},
        "second_look": second_look,
        "note": SELECTION_NOTE,
    }


Entry = tuple[int, int, int]
STATE_MIN_OUTS = 500


def state_key(entry: Entry) -> tuple[int, int, int]:
    """Lead bucket (0 to 4), inning bucket (0 to 3) and runners flag for an entry state."""
    lead, inning, runners = entry
    lb = 0 if lead <= -3 else 1 if lead <= -1 else 2 if lead == 0 else 3 if lead <= 2 else 4
    ib = 0 if inning <= 6 else inning - 6 if inning <= 8 else 3
    return lb, ib, runners


def state_benchmark(
    lines: list[Line], entries: dict[tuple[str, str], Entry], origin: int
) -> tuple[dict[tuple[int, int, int], float], dict[int, float], float]:
    """Decayed league reliever run rate per out by entry state, with lead and overall fallbacks."""
    seasons = set(_window(origin))
    cell_o: dict[tuple[int, int, int], float] = defaultdict(float)
    cell_r: dict[tuple[int, int, int], float] = defaultdict(float)
    for x in lines:
        if x.season not in seasons or x.starter or (x.game_id, x.pit) not in entries:
            continue
        w = 0.5 ** ((origin - x.season) / HALF_LIFE)
        key = state_key(entries[(x.game_id, x.pit)])
        cell_o[key] += w * x.outs
        cell_r[key] += w * x.runs
    lead_o: dict[int, float] = defaultdict(float)
    lead_r: dict[int, float] = defaultdict(float)
    for (lb, _, _), o in cell_o.items():
        lead_o[lb] += o
    for (lb, _, _), r in cell_r.items():
        lead_r[lb] += r
    total_o = sum(cell_o.values())
    if total_o == 0:
        raise ValueError(f"NO_FIT_DATA: no entry states before {origin}")
    overall = sum(cell_r.values()) / total_o
    lead = {lb: lead_r[lb] / lead_o[lb] if lead_o[lb] else overall for lb in range(5)}
    cells = {k: cell_r[k] / o for k, o in cell_o.items() if o >= STATE_MIN_OUTS}
    return cells, lead, overall


class StateSums(NamedTuple):
    """One series' weighted cross products, raw and state controlled."""

    sxx: float
    sxy_raw: float
    sxy_state: float


def state_data(
    units: list[Unit],
    fit: Fit,
    ctx: Context,
    bench: tuple[dict[tuple[int, int, int], float], dict[int, float], float],
    entries: dict[tuple[str, str], Entry],
) -> tuple[list[StateSums], list[tuple[float, float]], int, int]:
    """Appearance level sums with a fixed effect per series, plus gaps and counts."""
    cells, lead, overall = bench
    sums: list[StateSums] = []
    devs: list[tuple[float, float]] = []
    skipped = missing = 0
    for u in units:
        apps = [x for gid in u.games for x in ctx.mine[(gid, u.team)] if x.outs > 0]
        if len(apps) < 2:
            skipped += 1
            continue
        rate = {x.pit: fit.rates.get(x.pit, fit.league) for x in apps}
        total = sum(x.outs for x in apps)
        rbar = sum(rate[x.pit] * x.outs for x in apps) / total
        obs = []
        for x in apps:
            entry = entries.get((x.game_id, x.pit))
            if entry is None:
                missing += 1
                e = overall
            else:
                key = state_key(entry)
                e = cells.get(key, lead[key[0]])
            obs.append((rate[x.pit] - rbar, x.runs / x.outs, x.runs / x.outs - e, float(x.outs)))
        w = sum(o for *_, o in obs)
        xm = sum(o * x for x, _, _, o in obs) / w
        rm = sum(o * y for _, y, _, o in obs) / w
        sm = sum(o * y for _, _, y, o in obs) / w
        sums.append(
            StateSums(
                sum(o * (x - xm) ** 2 for x, _, _, o in obs),
                sum(o * (x - xm) * (y - rm) for x, y, _, o in obs),
                sum(o * (x - xm) * (y - sm) for x, _, y, o in obs),
            )
        )
        by_pit: dict[str, int] = defaultdict(int)
        for x in apps:
            by_pit[x.pit] += x.outs
        devs.extend((rate[p] - rbar, float(o)) for p, o in by_pit.items())
    return sums, devs, skipped, missing


def _state_slopes(sums: list[StateSums]) -> tuple[float, float]:
    sxx = sum(s.sxx for s in sums)
    if not sxx:
        return 0.0, 0.0
    return sum(s.sxy_raw for s in sums) / sxx, sum(s.sxy_state for s in sums) / sxx


def state_intervals(sums: list[StateSums], seed: str) -> dict[str, dict[str, float]]:
    """Raw slope, state controlled slope and attenuation with shared bootstrap resamples."""
    rng = _rng(f"{seed}/state")
    n = len(sums)
    raw: list[float] = []
    ctl: list[float] = []
    att: list[float] = []
    for _ in range(RESAMPLES):
        r, c = _state_slopes([sums[i] for i in rng.choices(range(n), k=n)])
        raw.append(r)
        ctl.append(c)
        att.append(1 - c / r if r else 0.0)
    b_raw, b_state = _state_slopes(sums)

    def band(point: float, draws: list[float]) -> dict[str, float]:
        d = sorted(draws)
        return {
            "b": point,
            "low": d[int(0.025 * (RESAMPLES - 1))],
            "high": d[int(0.975 * (RESAMPLES - 1))],
        }

    return {
        "raw": band(b_raw, raw),
        "state": band(b_state, ctl),
        "attenuation": band(1 - b_state / b_raw if b_raw else 0.0, att),
    }


def state_label(b: dict[str, float], gap: float, threshold: float) -> str:
    """Label from the state controlled slope interval and the within-bullpen gap."""
    if b["low"] > 0:
        return "association_survives_state"
    if b["high"] * gap < threshold:
        return "explained_by_state"
    return "inconclusive"


UNOBSERVED_NOTE = (
    "Observed game state is controlled. Fatigue, matchups, injuries and manager judgment are "
    "not, so a surviving slope is still an association."
)


def run_state(
    lines: list[Line],
    resp: dict[tuple[str, str], int],
    entries: dict[tuple[str, str], Entry],
    test: tuple[int, ...],
    seed: str,
    per_season: int,
    second_look: bool = False,
    name: str = "usage-state",
    threshold: float = DECISION_THRESHOLD,
) -> dict[str, Any]:
    """Within-series appearance slope, raw and controlled for the state each reliever entered."""
    ctx = context(lines)
    sums: list[StateSums] = []
    devs: list[tuple[float, float]] = []
    skipped = missing = 0
    for t in test:
        units = pick(find_units([x for x in lines if x.season == t])[0], per_season, seed)
        fit, _ = fit_responsible(lines, t, resp, RESP_ARMS[PRIMARY][1])
        bench = state_benchmark(lines, entries, t)
        s, d, k, m = state_data(units, fit, ctx, bench, entries)
        sums.extend(s)
        devs.extend(d)
        skipped += k
        missing += m
    if not sums:
        raise ValueError("NO_SERIES: no held-out series in the test seasons")
    gap = within_gap(devs)
    iv = state_intervals(sums, seed)
    base = manifest_responsible(test, seed, per_season, 0, second_look, name, threshold)
    base.update({"measure": "within_series_state_controlled", "arms": [PRIMARY], "draws": 0})
    b = iv["state"]
    return {
        "manifest": base,
        "series": len(sums),
        "skipped_series": skipped,
        "missing_entry_state": missing,
        "slope": {**b, "gap": gap, "effect": b["b"] * gap, "effect_high": b["high"] * gap},
        "raw_slope": iv["raw"],
        "attenuation": iv["attenuation"],
        "labels": {PRIMARY: state_label(b, gap, threshold)},
        "comparisons": {},
        "second_look": second_look,
        "note": UNOBSERVED_NOTE,
    }
