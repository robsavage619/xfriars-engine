"""Exploratory 30-day forecast rehearsal on completed seasons. Registers nothing."""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

import numpy as np

from padres_analytics.detect.angles import REGRESSION_PA_PRIOR
from padres_analytics.study import plate_appearances
from padres_analytics.study.plate_appearances import NON_BIP, WOBA_EVENTS

if TYPE_CHECKING:
    import duckdb

SEASONS = tuple(y for y in range(2016, 2026) if y != 2020)
WINDOW_DAYS = 30
MIN_PA_COHORT = 100
MIN_PA_LEAGUE = 50
MISSING_SHARE_LIMIT = 0.05
BOOT_REPS = 2000
SEED = 20261214
# raw sums Statcast's woba_value (the registered 2016-2025 rehearsal); six credits only the
# six wOBA events and drops zero-denominator rows, as plate_appearances.reconcile_expected does
CREDITS = ("raw", "six")


class RehearsalError(ValueError):
    """A season was refused. Nothing is scored for it."""


def plan(conn: duckdb.DuckDBPyConnection, season: int) -> list[date]:
    """Cutoff dates for a season, from game dates only: opening day plus 30k days."""
    if season == 2020:
        raise RehearsalError("2020 is excluded: a 60-game season")
    row = conn.execute(
        "SELECT min(game_date), max(game_date) FROM league_plate_appearances "
        "WHERE season = ? AND game_type = 'R'",
        [season],
    ).fetchone()
    if row is None or row[0] is None:
        raise RehearsalError(f"no regular-season plate appearances for {season}")
    first, last = row
    out, k = [], 1
    while first + timedelta(days=WINDOW_DAYS * k) + timedelta(days=WINDOW_DAYS) <= last:
        out.append(first + timedelta(days=WINDOW_DAYS * k))
        k += 1
    return out


def plan_hash(plans: dict[int, list[date]]) -> str:
    """SHA-256 of the cutoff plan, so a rerun can prove the windows did not move."""
    body = {str(s): [d.isoformat() for d in ds] for s, ds in sorted(plans.items())}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def _load(conn: duckdb.DuckDBPyConnection, season: int, credit: str = "raw") -> None:
    if credit not in CREDITS:
        raise RehearsalError(f"credit must be one of {CREDITS}, not {credit!r}")
    ev = ", ".join(f"'{e}'" for e in NON_BIP)
    if credit == "raw":
        w = "coalesce(woba_value, 0)"
        x = f"""CASE WHEN events IN ({ev}) THEN coalesce(woba_value, 0)
                    ELSE estimated_woba_using_speedangle END"""
    else:
        six = ", ".join(f"'{e}'" for e in WOBA_EVENTS)
        w = f"CASE WHEN woba_denom = 1 AND events IN ({six}) THEN woba_value ELSE 0 END"
        x = f"""CASE WHEN coalesce(woba_denom, 0) <> 1 THEN 0
                    WHEN events IN ({ev}) THEN {w}
                    ELSE estimated_woba_using_speedangle END"""
    conn.execute(
        f"""
        CREATE OR REPLACE TEMP TABLE _pa AS
        SELECT batter, game_date, is_pa,
               coalesce(woba_denom, 0) AS d, {w} AS w, {x} AS x,
               coalesce(woba_denom, 0) = 1 AND events NOT IN ({ev})
                   AND estimated_woba_using_speedangle IS NULL AS missing
        FROM league_plate_appearances WHERE season = {int(season)} AND game_type = 'R'
        """
    )


def _cutoff_frame(conn: duckdb.DuckDBPyConnection, cutoff: date) -> dict[str, Any]:
    """Cohort, league means and forecasts as of ``cutoff``, from rows on or before it."""
    rows = conn.execute(
        """
        SELECT batter, count(*) FILTER (WHERE is_pa) AS pas, sum(d) AS n, sum(w) AS wn,
               sum(CASE WHEN missing THEN 0 ELSE d END) AS xn,
               sum(CASE WHEN missing THEN 0 ELSE x END) AS xnum,
               count(*) FILTER (WHERE missing) AS miss
        FROM _pa WHERE game_date <= ? GROUP BY batter
        """,
        [cutoff],
    ).fetchall()
    league = [r for r in rows if r[1] >= MIN_PA_LEAGUE]
    ln, lw = sum(r[2] for r in league), sum(r[3] for r in league)
    lxn, lx = sum(r[4] for r in league), sum(r[5] for r in league)
    wmean, xmean = lw / ln, lx / lxn
    cohort, blocked = {}, 0
    for batter, pas, n, wn, xn, xnum, miss in rows:
        if pas < MIN_PA_COHORT or n <= 0:
            continue
        if xn <= 0 or miss / n > MISSING_SHARE_LIMIT:
            blocked += 1
            continue
        rw = n / (n + REGRESSION_PA_PRIOR)
        rx = xn / (xn + REGRESSION_PA_PRIOR)
        cohort[batter] = {
            "actual": rw * (wn / n) + (1 - rw) * wmean,
            "expected": rx * (xnum / xn) + (1 - rx) * xmean,
            "league": wmean,
        }
    return {"cohort": cohort, "blocked": blocked, "eligible": len(cohort) + blocked,
            "league_woba": wmean, "league_xwoba": xmean}  # fmt: skip


def _outcomes(conn: duckdb.DuckDBPyConnection, cutoff: date) -> dict[int, tuple[float, float]]:
    rows = conn.execute(
        "SELECT batter, sum(w), sum(d) FROM _pa WHERE game_date > ? AND game_date <= ? "
        "GROUP BY batter",
        [cutoff, cutoff + timedelta(days=WINDOW_DAYS)],
    ).fetchall()
    return {r[0]: (r[1], r[2]) for r in rows}


def window(conn: duckdb.DuckDBPyConnection, cutoff: date) -> dict[str, Any]:
    """One cutoff: forecasts frozen at the cutoff, outcomes on days 1 to 30 after it.

    Needs ``_pa`` loaded for the season by ``_load``.
    """
    frame = _cutoff_frame(conn, cutoff)
    out = _outcomes(conn, cutoff)
    scored, zero = [], 0
    for batter, f in frame["cohort"].items():
        num, den = out.get(batter, (0.0, 0.0))
        if den <= 0:
            zero += 1
            continue
        actual = num / den
        scored.append(
            {
                "batter": batter, "pa_out": den,
                "e_actual": abs(f["actual"] - actual),
                "e_expected": abs(f["expected"] - actual),
                "e_league": abs(f["league"] - actual),
            }
        )  # fmt: skip
    return {"cutoff": cutoff.isoformat(), "eligible": frame["eligible"],
            "blocked": frame["blocked"], "zero_opportunity": zero, "scored": scored}  # fmt: skip


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Paired differences with a hitter-clustered bootstrap. Positive means expected won."""
    if not rows:
        return {"n": 0}
    arr = {
        k: np.array([r[k] for r in rows], dtype=float)
        for k in ("e_actual", "e_expected", "e_league", "pa_out")
    }
    batters = np.array([r["batter"] for r in rows])
    uniq, inv = np.unique(batters, return_inverse=True)
    out: dict[str, Any] = {
        "n": len(rows), "hitters": len(uniq),
        "mean_abs_error_points": {
            "actual": round(float(arr["e_actual"].mean()) * 1000, 2),
            "expected": round(float(arr["e_expected"].mean()) * 1000, 2),
            "league": round(float(arr["e_league"].mean()) * 1000, 2),
        },
        "outcome_pa_quantiles": [float(q) for q in np.quantile(arr["pa_out"], [0.1, 0.5, 0.9])],
    }  # fmt: skip
    rng = np.random.default_rng(SEED)
    for name, key in (("vs_actual", "e_actual"), ("vs_league", "e_league")):
        diff = arr[key] - arr["e_expected"]
        sums = np.bincount(inv, weights=diff, minlength=len(uniq))
        cnts = np.bincount(inv, minlength=len(uniq)).astype(float)
        idx = rng.integers(0, len(uniq), size=(BOOT_REPS, len(uniq)))
        boots = sums[idx].sum(axis=1) / cnts[idx].sum(axis=1)
        lo, hi = np.quantile(boots, [0.025, 0.975])
        se = float(boots.std())
        # the same hitter resamples, so the unweighted figures do not move
        wsums = np.bincount(inv, weights=diff * arr["pa_out"], minlength=len(uniq))
        wtot = np.bincount(inv, weights=arr["pa_out"], minlength=len(uniq))
        wboots = wsums[idx].sum(axis=1) / wtot[idx].sum(axis=1)
        wlo, whi = np.quantile(wboots, [0.025, 0.975])
        out[name] = {
            "mean_diff_points": round(float(diff.mean()) * 1000, 3),
            "ci95_points": [round(float(lo) * 1000, 3), round(float(hi) * 1000, 3)],
            "pa_weighted_diff_points": round(
                float((diff * arr["pa_out"]).sum() / arr["pa_out"].sum()) * 1000, 3
            ),
            "pa_weighted_ci95_points": [round(float(wlo) * 1000, 3), round(float(whi) * 1000, 3)],
            "detectable_effect_points": round(2.8 * se * 1000, 3),
            "pa_weighted_detectable_effect_points": round(2.8 * float(wboots.std()) * 1000, 3),
        }
    return out


def rehearse(
    conn: duckdb.DuckDBPyConnection, seasons: tuple[int, ...] = SEASONS, credit: str = "raw"
) -> dict[str, Any]:
    """Run every planned window for the seasons. Exploratory: no winner is declared.

    Args:
        conn: Connection with ``league_plate_appearances``; only temp tables are written.
        seasons: Seasons to replay. The default is the registered 2016-2025 set.
        credit: ``raw`` (registered default) or ``six``; see ``CREDITS``.

    Returns:
        The report, naming the seasons requested and the crediting used.

    Raises:
        RehearsalError: ``credit`` is not one of ``CREDITS``.
    """
    if credit not in CREDITS:
        raise RehearsalError(f"credit must be one of {CREDITS}, not {credit!r}")
    plans: dict[int, list[date]] = {}
    refused: dict[int, str] = {}
    for s in seasons:
        try:
            gate = plate_appearances.check(conn, s)
            if gate["fail"]:
                raise RehearsalError("plate appearance check failed")
            plans[s] = plan(conn, s)
        except RehearsalError as exc:
            refused[s] = str(exc)
    all_rows: list[dict[str, Any]] = []
    by_season: dict[str, Any] = {}
    by_window: list[dict[str, Any]] = []
    attrition = {"eligible": 0, "blocked": 0, "zero_opportunity": 0, "scored": 0}
    for s, cutoffs in plans.items():
        _load(conn, s, credit)
        season_rows: list[dict[str, Any]] = []
        for c in cutoffs:
            w = window(conn, c)
            attrition["eligible"] += w["eligible"]
            attrition["blocked"] += w["blocked"]
            attrition["zero_opportunity"] += w["zero_opportunity"]
            attrition["scored"] += len(w["scored"])
            for r in w["scored"]:
                r["season"] = s
            season_rows.extend(w["scored"])
            if w["scored"]:
                d = np.array([r["e_actual"] - r["e_expected"] for r in w["scored"]])
                mean_pts = round(float(d.mean()) * 1000, 3)
                by_window.append(
                    {
                        "season": s,
                        "cutoff": w["cutoff"],
                        "n": len(d),
                        "mean_diff_vs_actual_points": mean_pts,
                    }
                )
        if season_rows:
            d = np.array([r["e_actual"] - r["e_expected"] for r in season_rows])
            mean_pts = round(float(d.mean()) * 1000, 3)
            by_season[str(s)] = {
                "n": len(d),
                "windows": len(cutoffs),
                "mean_diff_vs_actual_points": mean_pts,
            }
        all_rows.extend(season_rows)
    wins = sum(1 for v in by_season.values() if v["mean_diff_vs_actual_points"] > 0)
    return {
        "status": "exploratory: every window examined here is a rehearsal; no winner declared",
        "credit": credit,
        "seasons_requested": sorted(seasons),
        "plan_sha256": plan_hash(plans),
        "seasons_run": sorted(plans),
        "seasons_refused": {str(k): v for k, v in refused.items()},
        "attrition": attrition,
        "summary": summarize(all_rows),
        "seasons_where_expected_beat_actual": f"{wins} of {len(by_season)}",
        "by_season": by_season,
        "by_window": by_window,
    }


def record(
    conn: duckdb.DuckDBPyConnection,
    question_id: str,
    report: dict[str, Any],
    now: datetime | None = None,
) -> str:
    """Store a complete rehearsal's power figures against a question and return its ID.

    Args:
        conn: Write-mode connection.
        question_id: The lab question whose design this rehearsal covers.
        report: The dict ``rehearse`` returned; the ``vs_actual`` arm is the primary.
        now: Record time; defaults to the current time.

    Raises:
        RehearsalError: Some seasons were refused or no window was scored.
    """
    arm = report["summary"].get("vs_actual")
    if report["seasons_refused"] or arm is None:
        raise RehearsalError("an incomplete rehearsal cannot back a registration")
    params = json.dumps(
        {"credit": report["credit"], "seasons": report["seasons_requested"]}, sort_keys=True
    )
    now = now or datetime.now()
    rid = hashlib.sha256(f"{question_id}|{report['plan_sha256']}|{now.isoformat()}".encode())
    conn.execute(
        "INSERT INTO lab_power_rehearsals VALUES (?, ?, ?, ?, ?, ?, ?)",
        [rid.hexdigest()[:16], question_id, now, report["plan_sha256"], params,
         arm["detectable_effect_points"], arm["pa_weighted_detectable_effect_points"]],
    )  # fmt: skip
    return rid.hexdigest()[:16]
