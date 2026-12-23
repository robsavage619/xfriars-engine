"""Second-half offense case: was the Padres' scoring jump after a split date real?

Runs come from the MLB schedule. Plate-appearance rates come from
``statcast_batter_pitches``: the last pitch of each at-bat decides the result (ball four,
strike three, hit by pitch, ball in play), and batted-ball events come from
``statcast_batted_balls``. Padres hitters are found per game with the chase export's proven
filter. The league is every game without the Padres in it.

Savant stores its walk and hit-by-pitch values on the deciding pitch; the hit values are fit
to Savant's stored season wOBA, and the fit error ships with the record. Intervals resample
whole games with a fixed seed, and hold only for a split date named in advance. A date found
by looking is tested by ``search_test``, which repeats the whole search on shuffled seasons. Run
``python -m padres_analytics.export.turnaround <dir> <season> <last_before> [db_path]``.
"""

from __future__ import annotations

import math
import sys
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Literal

import numpy as np
from pydantic import BaseModel, ConfigDict

from padres_analytics.config import PADRES_TEAM_ID
from padres_analytics.export import ExportError
from padres_analytics.export.chase import _LAB, FilterProof, prove_padres_filter
from padres_analytics.export.explanation import Explanation, explain

if TYPE_CHECKING:
    import duckdb

SEED = 2026
REPS = 2000
BREAK_REPS = 1000
SEARCH_REPS = 19_999
MIN_SIDE_PA = 50
# The 2026 season as published has 99.4% of official plate appearances, and its thinnest month
# lacks a result or an expected value on 0.6% of batted balls. A ball in play with no result is
# counted as a sacrifice bunt and leaves every rate, so a missing month raises no other error.
MIN_PA_SHARE = 0.98
MAX_BIP_SHORT = 0.02
MIN_SIDE_GAMES = 20
NEAR_DAYS = 7
_PA = "_turn_pa"
_HITS = ("single", "double", "triple", "home_run")

_OUTCOMES = f"""CREATE OR REPLACE TEMP TABLE {_PA} AS
WITH p AS (
  SELECT game_pk, game_date, at_bat_number, pitch_number, batter_id, description, type,
    estimated_woba AS x,
    count(*) FILTER (WHERE type = 'S') OVER (PARTITION BY game_pk, at_bat_number
      ORDER BY pitch_number ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) AS s_prior,
    count(*) FILTER (WHERE type = 'B' AND description <> 'hit_by_pitch') OVER (
      PARTITION BY game_pk, at_bat_number ORDER BY pitch_number) AS b_thru,
    row_number() OVER (PARTITION BY game_pk, at_bat_number ORDER BY pitch_number DESC) AS rk
  FROM statcast_batter_pitches WHERE season = ? AND game_type = 'R')
SELECT p.game_pk, p.game_date, p.at_bat_number, p.batter_id, p.x, b.events,
  CASE WHEN p.description = 'hit_into_play' THEN 'bip'
       WHEN p.description = 'hit_by_pitch' THEN 'hbp'
       WHEN p.type = 'B' AND p.b_thru = 4 THEN 'bb'
       WHEN p.type = 'S' AND p.description <> 'foul' AND p.s_prior >= 2 THEN 'k'
       WHEN p.type = 'B' AND p.x IS NOT NULL THEN 'bb'
       WHEN p.type = 'S' AND p.x = 0 THEN 'k' END AS outcome
FROM p LEFT JOIN statcast_batted_balls b ON b.game_type = 'R' AND b.game_pk = p.game_pk
  AND b.at_bat_number = p.at_bat_number AND b.pitch_number = p.pitch_number
WHERE p.rk = 1"""

# Summed per game; every rate below is a ratio of these sums.
_COLS = (
    "pa", "k", "bb", "hbp", "den", "num", "xden", "xnum", "xk", "xbb", "xhbp", "xbip",
    "xnum_bb", "xnum_hbp", "xnum_bip", "hits", "babip_den",
)  # fmt: skip
_IN_W = (
    "outcome IS NOT NULL AND NOT (outcome = 'bip' AND coalesce(events, 'sac_bunt') = 'sac_bunt')"
)


def _value(weights: dict[str, float]) -> str:
    """SQL for the wOBA value of one plate appearance."""
    val = " ".join(f"WHEN '{e}' THEN {weights[e]!r}" for e in _HITS)
    return (
        f"CASE outcome WHEN 'bb' THEN {weights['bb']!r} WHEN 'hbp' THEN {weights['hbp']!r}"
        f" WHEN 'bip' THEN CASE events {val} ELSE 0 END ELSE 0 END"
    )


def _agg(weights: dict[str, float]) -> str:
    """SQL select list for ``_COLS``; ``_IN_W`` marks a plate appearance in wOBA's denominator."""
    v = _value(weights)
    w = _IN_W
    xw = f"({w}) AND x IS NOT NULL"
    return f"""count(*) FILTER (WHERE outcome IS NOT NULL),
      count(*) FILTER (WHERE outcome = 'k'), count(*) FILTER (WHERE outcome = 'bb'),
      count(*) FILTER (WHERE outcome = 'hbp'),
      count(*) FILTER (WHERE {w}), coalesce(sum({v}) FILTER (WHERE {w}), 0),
      count(*) FILTER (WHERE {xw}), coalesce(sum(x) FILTER (WHERE {xw}), 0),
      count(*) FILTER (WHERE {xw} AND outcome = 'k'),
      count(*) FILTER (WHERE {xw} AND outcome = 'bb'),
      count(*) FILTER (WHERE {xw} AND outcome = 'hbp'),
      count(*) FILTER (WHERE {xw} AND outcome = 'bip'),
      coalesce(sum(x) FILTER (WHERE {xw} AND outcome = 'bb'), 0),
      coalesce(sum(x) FILTER (WHERE {xw} AND outcome = 'hbp'), 0),
      coalesce(sum(x) FILTER (WHERE {xw} AND outcome = 'bip'), 0),
      count(*) FILTER (WHERE events IN ('single', 'double', 'triple')),
      count(*) FILTER (WHERE outcome = 'bip' AND events NOT IN ('home_run', 'sac_bunt'))"""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Band(_Strict):
    """A value with its 95% interval from resampling games."""

    value: float
    lo: float
    hi: float


class Record(_Strict):
    """Won-lost and runs over one period."""

    games: int
    home_games: int
    wins: int
    losses: int
    runs_for: int
    runs_against: int
    runs_for_per_game: Band
    runs_against_per_game: Band


class Rates(_Strict):
    """Plate-appearance rates for one side over one period, with denominators."""

    games: int
    pa: int
    woba_pa: int
    xwoba_pa: int
    bip_with_xwoba: int
    babip_balls: int
    strikeouts: int
    walks: int
    hit_by_pitch: int
    runs_per_game: Band
    woba: Band
    xwoba: Band
    k_pct: Band
    bb_pct: Band
    babip: Band
    xwoba_contact: Band
    woba_minus_xwoba: Band


class Change(_Strict):
    """After minus before, for the Padres, the league, and the Padres net of the league."""

    padres: Band
    league: Band
    padres_net_of_league: Band


class Side(_Strict):
    """Before and after for one side."""

    before: Rates
    after: Rates


class Decomposition(_Strict):
    """The wOBA change split into process and results over expected; parts sum to ``total``."""

    total: Band
    strikeouts: Band
    walks_and_hbp: Band
    contact_quality: Band
    results_over_expected: Band
    method: str


class Line(_Strict):
    """One hitter's Padres plate appearances in one period."""

    pa: int
    woba: float | None
    xwoba: float | None
    k_pct: float | None
    bb_pct: float | None


class Composition(_Strict):
    """The wOBA change split by who batted; the four parts sum to ``total``."""

    total: Band
    same_hitters: Band
    playing_time: Band
    arrivals: Band
    departures: Band
    method: str


class Hitter(_Strict):
    """A Padres hitter, before and after."""

    player_id: int
    name: str
    before: Line
    after: Line


class Week(_Strict):
    """One seven-day block from opening day."""

    week_start: date
    games: int
    runs_for: int
    runs_against: int
    pa: int
    woba: float
    xwoba: float
    league_runs_per_game: float
    league_woba: float
    league_xwoba: float


class Game(_Strict):
    """One Padres game."""

    game_pk: int
    date: date
    opponent: str
    home: bool
    runs_for: int
    runs_against: int
    woba_pa: int
    woba: float | None
    xwoba: float | None


class Split(_Strict):
    """One candidate split date: ``last_before`` is the last game day in the first period."""

    last_before: date
    games_before: int
    before: float
    after: float
    diff: float
    fit: float


class Profile(_Strict):
    """Every candidate split for one measure, the best one, and how far it wanders."""

    measure: str
    candidates: list[Split]
    best: date
    chosen_rank: int
    break_low: date
    break_high: date
    share_near_chosen: float
    best_change: Band
    """Change at the split that stands out most for its position, its interval widened for the
    dates and measures searched. ``best`` is the split explaining most variation, often another."""
    best_change_last_before: date
    """Last game day before the split ``best_change`` is measured at."""
    p_best_date: float
    """Share of shuffled seasons whose best split on this measure is at least as strong."""
    p_any_measure: float
    """The same, against the best split on any measure in ``profiles``."""
    p_error: float
    """Standard error of ``p_any_measure`` from using a finite number of shuffles."""
    supports: list[Literal["change", "cannot_tell"]]
    method: str


class Weights(_Strict):
    """wOBA values per event and how well they reproduce Savant's stored season wOBA."""

    walk: float
    hit_by_pitch: float
    single: float
    double: float
    triple: float
    home_run: float
    hitters_fit: int
    median_abs_error: float
    max_abs_error: float
    method: str


class Coverage(_Strict):
    """How much of the season the pitch table holds."""

    league_hitters_in_table: int
    league_hitters_in_savant: int
    league_hitters_100_pa: int
    league_pa_share_pct: float
    league_pa_missing: int
    padres_pa_found: int
    padres_pa_official: int
    unresolved_at_bats: int
    sac_bunts: int
    bip_without_xwoba: int
    bip_without_event: int


class Missing(_Strict):
    """Something the record does not measure, and why."""

    item: str
    reason: str


class TurnaroundCase(_Strict):
    """The record behind ``turnaround-<season>.json``."""

    kind: Literal["turnaround_case"] = "turnaround_case"
    season: int
    through: date
    sources: list[str]
    coverage_window: str
    last_before: date
    first_after: date
    seed: int
    reps: int
    record: dict[str, Record]
    padres: Side
    league: Side
    change: dict[str, Change]
    decomposition: Decomposition
    composition: Composition
    explanation: Explanation
    hitters: list[Hitter]
    arrivals: list[Hitter]
    departures: list[Hitter]
    limited: list[Hitter]
    min_side_pa: int
    weeks: list[Week]
    games: list[Game]
    profiles: list[Profile]
    weights: Weights
    coverage: Coverage
    padres_filter: FilterProof
    not_measured: list[Missing]


def build_outcomes(conn: duckdb.DuckDBPyConnection, season: int) -> None:
    """Create the temp table of at-bat results (``outcome`` NULL when the at-bat had none)."""
    conn.execute(_OUTCOMES, [season])


def _fit_weights(conn: duckdb.DuckDBPyConnection, season: int) -> Weights:
    """Walk and HBP values as Savant stores them; hit values fit to Savant's season wOBA."""
    stored = conn.execute(
        f"SELECT avg(x) FILTER (WHERE outcome = 'bb'), avg(x) FILTER (WHERE outcome = 'hbp')"
        f" FROM {_PA}"
    ).fetchone()
    if stored is None or stored[0] is None or stored[1] is None:
        raise ExportError("no stored walk or hit-by-pitch values")
    wbb, whbp = float(stored[0]), float(stored[1])
    w = _IN_W
    rows = conn.execute(
        f"""SELECT any_value(e.woba), count(*) FILTER (WHERE {w}),
          count(*) FILTER (WHERE outcome = 'bb'), count(*) FILTER (WHERE outcome = 'hbp'),
          {", ".join(f"count(*) FILTER (WHERE events = '{h}')" for h in _HITS)}
        FROM {_PA} p JOIN statcast_batting_expected e ON e.player_id = p.batter_id
          AND e.year = ? GROUP BY p.batter_id HAVING count(*) FILTER (WHERE {w}) >= 100""",
        [season],
    ).fetchall()
    if len(rows) < 50:
        raise ExportError(f"only {len(rows)} hitters to fit wOBA values against")
    a = np.array(rows, dtype=float)
    y = a[:, 0] * a[:, 1] - wbb * a[:, 2] - whbp * a[:, 3]
    hit = np.round(np.linalg.lstsq(a[:, 4:], y, rcond=None)[0], 3)
    err = np.abs((wbb * a[:, 2] + whbp * a[:, 3] + a[:, 4:] @ hit) / a[:, 1] - a[:, 0])
    if not np.all(np.diff(hit) > 0) or float(np.median(err)) > 0.001:
        raise ExportError(f"wOBA value fit failed: {hit}, median error {np.median(err):.4f}")
    return Weights(
        walk=round(wbb, 6),
        hit_by_pitch=round(whbp, 6),
        single=float(hit[0]),
        double=float(hit[1]),
        triple=float(hit[2]),
        home_run=float(hit[3]),
        hitters_fit=len(rows),
        median_abs_error=round(float(np.median(err)), 4),
        max_abs_error=round(float(err.max()), 4),
        method=(
            "Walk and hit-by-pitch values are Savant's, stored on the deciding pitch. Hit values"
            " are a least-squares fit to Savant's stored season wOBA for hitters with 100 or"
            " more plate appearances found in the pitch table, rounded to three places."
        ),
    )


def _metrics(s: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    with np.errstate(divide="ignore", invalid="ignore"):
        woba, xwoba = s["num"] / s["den"], s["xnum"] / s["xden"]
        return {
            "runs_per_game": s["rf"] / s["tg"],
            "runs_against_per_game": s["ra"] / s["tg"],
            "woba": woba,
            "xwoba": xwoba,
            "k_pct": 100 * s["k"] / s["pa"],
            "bb_pct": 100 * s["bb"] / s["pa"],
            "babip": s["hits"] / s["babip_den"],
            "xwoba_contact": s["xnum_bip"] / s["xbip"],
            "woba_minus_xwoba": woba - xwoba,
        }


def decompose(b: dict[str, np.ndarray], a: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    """Split the wOBA change; the four parts sum exactly to ``total``.

    Expected wOBA is the walk, HBP and ball-in-play shares of plate appearances times their
    values (a strikeout is worth zero). Strikeouts and walks are priced at the earlier
    period's contact value; contact quality at the later period's ball-in-play share.
    """
    vbb = (b["xnum_bb"] + a["xnum_bb"]) / (b["xbb"] + a["xbb"])
    vhbp = (b["xnum_hbp"] + a["xnum_hbp"]) / (b["xhbp"] + a["xhbp"])

    def share(s: dict[str, np.ndarray], k: str) -> np.ndarray:
        return s[k] / s["xden"]

    cx0, cx1 = b["xnum_bip"] / b["xbip"], a["xnum_bip"] / a["xbip"]
    parts = {
        "strikeouts": -cx0 * (share(a, "xk") - share(b, "xk")),
        "walks_and_hbp": (vbb - cx0) * (share(a, "xbb") - share(b, "xbb"))
        + (vhbp - cx0) * (share(a, "xhbp") - share(b, "xhbp")),
        "contact_quality": share(a, "xbip") * (cx1 - cx0),
    }
    mb, ma = _metrics(b), _metrics(a)
    parts["results_over_expected"] = ma["woba_minus_xwoba"] - mb["woba_minus_xwoba"]
    parts["total"] = ma["woba"] - mb["woba"]
    named = ("strikeouts", "walks_and_hbp", "contact_quality", "results_over_expected")
    gap = parts["total"] - sum(parts[k] for k in named)
    if np.nanmax(np.abs(gap)) > 1e-3:
        raise ExportError(f"decomposition does not sum: {np.nanmax(np.abs(gap)):.5f}")
    return parts


def compose(
    num0: np.ndarray, den0: np.ndarray, num1: np.ndarray, den1: np.ndarray, both: np.ndarray
) -> dict[str, np.ndarray]:
    """Split a team rate change into the same hitters' own change and who got the at-bats.

    Arrays are samples by hitters; ``both`` marks hitters who batted on each side. Shares and
    rates are averaged over the two periods, so the parts sum exactly to ``total``.
    """
    t0, t1 = den0.sum(1, keepdims=True), den1.sum(1, keepdims=True)
    s0, s1 = den0 / t0, den1 / t1
    r0 = np.divide(num0, den0, out=np.zeros_like(num0), where=den0 > 0)
    r1 = np.divide(num1, den1, out=np.zeros_like(num1), where=den1 > 0)
    team0, team1 = num0.sum(1, keepdims=True) / t0, num1.sum(1, keepdims=True) / t1
    mid = (team0 + team1) / 2
    # A resample can leave a hitter no at-bats on one side; there he counts as an arrival.
    stay = both & (den0 > 0) & (den1 > 0)
    return {
        "same_hitters": np.where(stay, (s0 + s1) / 2 * (r1 - r0), 0).sum(1),
        "playing_time": np.where(stay, (s1 - s0) * ((r0 + r1) / 2 - mid), 0).sum(1),
        "arrivals": np.where(stay, 0, s1 * (r1 - mid)).sum(1),
        "departures": np.where(stay, 0, s0 * (mid - r0)).sum(1),
        "total": (team1 - team0)[:, 0],
    }


def _search_measures(m: np.ndarray) -> list[tuple[str, np.ndarray, np.ndarray, int]]:
    """Name, per-game value, weight and places of each measure in the date search.

    These are all the measures ``change`` compares: leaving one out would report the best of
    eight looks as the best of fewer.
    """
    g = {c: m[:, i] for i, c in enumerate((*_COLS, "rf", "ra", "tg"))}

    def per_game(num: str, den: str, k: float = 1.0) -> np.ndarray:
        return k * np.divide(g[num], g[den], out=np.zeros(len(m)), where=g[den] > 0)

    woba, xwoba = per_game("num", "den"), per_game("xnum", "xden")
    return [
        ("runs_per_game", g["rf"], g["tg"], 2),
        ("woba", woba, g["den"], 3),
        ("xwoba", xwoba, g["xden"], 3),
        ("k_pct", per_game("k", "pa", 100), g["pa"], 1),
        ("bb_pct", per_game("bb", "pa", 100), g["pa"], 1),
        ("babip", per_game("hits", "babip_den"), g["babip_den"], 3),
        ("xwoba_contact", per_game("xnum_bip", "xbip"), g["xbip"], 3),
        ("woba_minus_xwoba", woba - xwoba, g["den"], 3),
    ]


def search_test(
    y: np.ndarray,
    w: np.ndarray,
    cuts: np.ndarray,
    block: np.ndarray,
    rng: np.random.Generator,
    reps: int = SEARCH_REPS,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Test each measure's best split against the best split of shuffled seasons.

    Looking at every date and quoting the best one makes a jump out of a level season, so the
    search itself is repeated under no change: whole blocks (series against one opponent) are
    put in random order and every date is tried again.

    Args:
        y: Per-game values, measures by games in date order.
        w: Per-game weights, same shape.
        cuts: Games before each candidate split.
        block: Series label per game.
        rng: Seeded generator.
        reps: Shuffled seasons.

    Returns:
        Change at every cut and its half-width after the search (measures by cuts), then per
        measure the index of the best cut, its p over dates, and its p over dates and measures.
    """
    n = y.shape[1]
    series = [np.flatnonzero(block == b) for b in np.unique(block)]
    diffs = np.empty((reps + 1, y.shape[0], len(cuts)))
    for i in range(reps + 1):
        o = np.concatenate([series[j] for j in rng.permutation(len(series))]) if i else np.arange(n)
        cw, cs = np.cumsum(w[:, o], 1), np.cumsum((w * y)[:, o], 1)
        w1, s1 = cw[:, cuts - 1], cs[:, cuts - 1]
        diffs[i] = (cs[:, -1:] - s1) / (cw[:, -1:] - w1) - s1 / w1
    se = diffs[1:].std(0)
    t = np.abs(diffs) / se
    peak = t.max(2)
    family = peak[1:].max(1)
    p_date = (1 + (peak[1:] >= peak[0] - 1e-12).sum(0)) / (reps + 1)
    p_any = (1 + (family[:, None] >= peak[0] - 1e-12).sum(0)) / (reps + 1)
    return diffs[0], np.quantile(family, 0.95) * se, t[0].argmax(1), p_date, p_any


def _boot(m: np.ndarray, rng: np.random.Generator, reps: int) -> dict[str, np.ndarray]:
    """Column sums under game resampling; row 0 is the observed sample."""
    n = m.shape[0]
    w = np.vstack([np.ones(n), rng.multinomial(n, np.full(n, 1 / n), size=reps)])
    sums = w @ m
    return {c: sums[:, i] for i, c in enumerate((*_COLS, "rf", "ra", "tg"))}


def _band(x: np.ndarray, places: int) -> Band:
    lo, hi = np.nanpercentile(x[1:], [2.5, 97.5])
    return Band(
        value=round(float(x[0]), places), lo=round(float(lo), places), hi=round(float(hi), places)
    )


_PLACES = {"woba": 3, "xwoba": 3, "babip": 3, "xwoba_contact": 3, "woba_minus_xwoba": 3}


def best_break(
    y: np.ndarray, w: np.ndarray, cuts: np.ndarray
) -> tuple[int, np.ndarray, np.ndarray, np.ndarray]:
    """Two-mean split of a weighted series at each cut (games before = cut).

    Returns:
        The best cut, then the before mean, after mean and share of weighted variance
        explained at every cut.
    """
    cw, cs = np.cumsum(w), np.cumsum(w * y)
    tw, ts = cw[-1], cs[-1]
    w1, s1 = cw[cuts - 1], cs[cuts - 1]
    m1, m2 = s1 / w1, (ts - s1) / (tw - w1)
    between = w1 * (tw - w1) / tw * (m1 - m2) ** 2
    total = float(np.sum(w * (y - ts / tw) ** 2))
    fit = between / total if total > 0 else np.zeros_like(between)
    return int(cuts[int(np.argmax(between))]), m1, m2, fit


def date_warning(runs: Profile) -> list[str]:
    """What a reader of the explanation must know when the date search finds nothing in runs."""
    if runs.supports == ["change"]:
        return []
    return [
        "The date was given, not tested. Seasons in which nothing changes often show a rise in"
        " scoring this large at some date, so if this date was picked because scoring rose, the"
        " rise itself may be chance."
    ]


def _profile(
    measure: str,
    y: np.ndarray,
    w: np.ndarray,
    days: list[date],
    chosen: date,
    rng: np.random.Generator,
    places: int,
    cuts: np.ndarray,
    searched: tuple[int, float, float, float, float],
) -> Profile:
    n = len(days)
    at, change, half, p_date, p_any = searched
    error = math.sqrt(p_any * (1 - p_any) / SEARCH_REPS)
    best, m1, m2, fit = best_break(y, w, cuts)
    rank = int(np.sum(fit > fit[[days[c - 1] for c in cuts].index(chosen)])) + 1
    picks = []
    for _ in range(BREAK_REPS):
        idx = np.concatenate([rng.integers(0, best, best), rng.integers(best, n, n - best)])
        picks.append(best_break(y[idx], w[idx], cuts)[0])
    p = np.array(picks)
    lo, hi = np.percentile(p, [2.5, 97.5], method="nearest")
    near = np.mean([abs((days[k - 1] - chosen).days) <= NEAR_DAYS for k in p])
    return Profile(
        measure=measure,
        candidates=[
            Split(
                last_before=days[c - 1],
                games_before=int(c),
                before=round(float(b), places),
                after=round(float(a), places),
                diff=round(float(a - b), places),
                fit=round(float(f), 4),
            )
            for c, b, a, f in zip(cuts, m1, m2, fit, strict=True)
        ],
        best=days[best - 1],
        chosen_rank=rank,
        break_low=days[int(lo) - 1],
        break_high=days[int(hi) - 1],
        share_near_chosen=round(float(near), 3),
        best_change=Band(
            value=round(change, places),
            lo=round(change - half, places),
            hi=round(change + half, places),
        ),
        best_change_last_before=days[at - 1],
        p_best_date=round(p_date, 4),
        p_any_measure=round(p_any, 4),
        p_error=round(error, 4),
        # A p this close to the line could land on either side of it with another seed.
        supports=["change"] if p_any + 3 * error <= 0.05 else ["cannot_tell"],
        method=(
            f"Every game day with {MIN_SIDE_GAMES} or more games on each side is a candidate;"
            " fit is the share of game-to-game variation two means explain. The break range is"
            f" the middle 95% of best splits over {BREAK_REPS} resamples of games within each"
            f" side of the best split; share_near_chosen counts those within {NEAR_DAYS} days"
            " of the chosen date. best_change is the change at the split that stands out most"
            f" for its position; its p-values repeat the whole date search on {SEARCH_REPS}"
            " seasons with the order of series shuffled, and its interval covers every date and"
            " all of the measures the record compares. Series stay whole because games against"
            " one opponent share its pitchers and park; shuffling single games would treat them"
            " as unrelated and make chance look rarer than it is. The p-values treat series as"
            " unrelated to the next one. That holds for runs. Walks, strikeouts and on-base carry"
            " over a little, so a best date read from a rate can be false up to about 14% of the"
            " time."
        ),
    )


def _line(r: dict[str, float]) -> Line:
    def q(n: str, d: str, k: float = 1.0, p: int = 3) -> float | None:
        return round(k * r[n] / r[d], p) if r[d] else None

    return Line(
        pa=int(r["pa"]),
        woba=q("num", "den"),
        xwoba=q("xnum", "xden"),
        k_pct=q("k", "pa", 100, 1),
        bb_pct=q("bb", "pa", 100, 1),
    )


def export_turnaround(
    conn: duckdb.DuckDBPyConnection, season: int, last_before: date, out_dir: Path
) -> TurnaroundCase:
    """Write ``turnaround-<season>.json``: the Padres offense before and after a split date.

    Raises:
        ExportError: If the Padres filter cannot be proven, Padres hitting is missing from the
            store, the wOBA fit fails, or the split leaves too few games on a side.
    """
    try:
        proof = prove_padres_filter(conn, season)
        build_outcomes(conn, season)
        refuse_missing(conn, season)
        rec = _build(conn, season, last_before, proof)
    finally:
        conn.execute(f"DROP TABLE IF EXISTS {_LAB}")
        conn.execute(f"DROP TABLE IF EXISTS {_PA}")
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"turnaround-{season}.json").write_text(rec.model_dump_json(indent=1), "utf-8")
    return rec


def _build(
    conn: duckdb.DuckDBPyConnection, season: int, last_before: date, proof: FilterProof
) -> TurnaroundCase:
    wts = _fit_weights(conn, season)
    values = {
        "bb": wts.walk,
        "hbp": wts.hit_by_pitch,
        "single": wts.single,
        "double": wts.double,
        "triple": wts.triple,
        "home_run": wts.home_run,
    }
    agg = _agg(values)
    pad = conn.execute(
        f"""WITH g AS (
          SELECT game_pk, game_date, home_team_id = ? AS home,
            CASE WHEN home_team_id = ? THEN away_team_abbr ELSE home_team_abbr END AS opp,
            CASE WHEN home_team_id = ? THEN home_score ELSE away_score END AS rf,
            CASE WHEN home_team_id = ? THEN away_score ELSE home_score END AS ra
          FROM game_schedule WHERE season = ? AND game_type = 'R' AND home_score IS NOT NULL
            AND ? IN (home_team_id, away_team_id)),
        h AS (SELECT game_pk, {agg} FROM {_PA} JOIN {_LAB} l USING (game_pk, batter_id)
              WHERE l.side = 'P' GROUP BY 1)
        SELECT g.game_pk, g.game_date, g.home, g.opp, h.*, g.rf, g.ra, 1
        FROM g JOIN h USING (game_pk) ORDER BY g.game_date, g.game_pk""",
        [PADRES_TEAM_ID] * 4 + [season, PADRES_TEAM_ID],
    ).fetchall()
    lg = conn.execute(
        f"""WITH g AS (SELECT game_pk, game_date, home_score + away_score AS runs
          FROM game_schedule WHERE season = ? AND game_type = 'R' AND home_score IS NOT NULL
            AND ? NOT IN (home_team_id, away_team_id)),
        h AS (SELECT game_pk, {agg} FROM {_PA} GROUP BY 1)
        SELECT g.game_pk, g.game_date, h.*, g.runs, 0, 2
        FROM g JOIN h USING (game_pk) ORDER BY g.game_date, g.game_pk""",
        [season, PADRES_TEAM_ID],
    ).fetchall()
    n_sched = conn.execute(
        "SELECT count(*) FILTER (WHERE ? IN (home_team_id, away_team_id)),"
        " count(*) FILTER (WHERE ? NOT IN (home_team_id, away_team_id))"
        " FROM game_schedule WHERE season = ? AND game_type = 'R' AND home_score IS NOT NULL",
        [PADRES_TEAM_ID, PADRES_TEAM_ID, season],
    ).fetchone()
    assert n_sched
    if (len(pad), len(lg)) != tuple(n_sched):
        raise ExportError(
            f"pitch data covers {len(pad)} of {n_sched[0]} Padres games and {len(lg)} of"
            f" {n_sched[1]} league games"
        )
    pdays = [r[1] for r in pad]
    pm = np.array([r[5:] for r in pad], dtype=float)
    lm = np.array([r[3:] for r in lg], dtype=float)
    pb, lb = (
        np.array([d <= last_before for d in pdays]),
        np.array([r[1] <= last_before for r in lg]),
    )
    if min(pb.sum(), (~pb).sum()) < MIN_SIDE_GAMES:
        raise ExportError(f"split {last_before} leaves fewer than {MIN_SIDE_GAMES} games a side")
    rng = np.random.default_rng(SEED)
    boots = {
        ("padres", "before"): _boot(pm[pb], rng, REPS),
        ("padres", "after"): _boot(pm[~pb], rng, REPS),
        ("league", "before"): _boot(lm[lb], rng, REPS),
        ("league", "after"): _boot(lm[~lb], rng, REPS),
    }
    mets = {k: _metrics(v) for k, v in boots.items()}

    def rates(side: str, period: str) -> Rates:
        s, m = boots[(side, period)], mets[(side, period)]
        o = {
            c: round(s[c][0]) for c in ("pa", "k", "bb", "hbp", "den", "xden", "xbip", "babip_den")
        }
        return Rates(
            games=round(s["tg"][0] / (1 if side == "padres" else 2)),
            pa=o["pa"],
            woba_pa=o["den"],
            xwoba_pa=o["xden"],
            bip_with_xwoba=o["xbip"],
            babip_balls=o["babip_den"],
            strikeouts=o["k"],
            walks=o["bb"],
            hit_by_pitch=o["hbp"],
            runs_per_game=_band(m["runs_per_game"], 2),
            **{k: _band(m[k], _PLACES.get(k, 1)) for k in (
                "woba", "xwoba", "k_pct", "bb_pct", "babip", "xwoba_contact", "woba_minus_xwoba")},
        )  # fmt: skip

    change = {}
    for k in ("runs_per_game", *(k for k in mets[("padres", "before")] if k not in (
            "runs_per_game", "runs_against_per_game"))):  # fmt: skip
        dp = mets[("padres", "after")][k] - mets[("padres", "before")][k]
        dl = mets[("league", "after")][k] - mets[("league", "before")][k]
        p = _PLACES.get(k, 2 if k == "runs_per_game" else 1)
        change[k] = Change(
            padres=_band(dp, p), league=_band(dl, p), padres_net_of_league=_band(dp - dl, p)
        )
    parts = decompose(boots[("padres", "before")], boots[("padres", "after")])

    record = {}
    for period, mask in (("before", pb), ("after", ~pb)):
        rows = [r for r, m in zip(pad, mask, strict=True) if m]
        rf, ra = sum(r[-3] for r in rows), sum(r[-2] for r in rows)
        record[period] = Record(
            games=len(rows),
            home_games=sum(bool(r[2]) for r in rows),
            wins=sum(r[-3] > r[-2] for r in rows),
            losses=sum(r[-3] < r[-2] for r in rows),
            runs_for=rf,
            runs_against=ra,
            runs_for_per_game=_band(mets[("padres", period)]["runs_per_game"], 2),
            runs_against_per_game=_band(mets[("padres", period)]["runs_against_per_game"], 2),
        )

    ci = {c: i for i, c in enumerate(_COLS)}
    hitters, arrivals, departures, limited = _hitters(conn, season, last_before, agg)

    def wk(rows: np.ndarray, days: list[date], opener: date) -> dict[int, np.ndarray]:
        out: dict[int, np.ndarray] = {}
        for r, d in zip(rows, days, strict=True):
            i = (d - opener).days // 7
            out[i] = out.get(i, 0) + r
        return out

    opener = min(pdays[0], lg[0][1])
    pw, lw = wk(pm, pdays, opener), wk(lm, [r[1] for r in lg], opener)
    weeks = [
        Week(
            week_start=opener + timedelta(days=7 * i),
            games=int(s[-1]),
            runs_for=int(s[-3]),
            runs_against=int(s[-2]),
            pa=int(s[ci["den"]]),
            woba=round(s[ci["num"]] / s[ci["den"]], 3),
            xwoba=round(s[ci["xnum"]] / s[ci["xden"]], 3),
            league_runs_per_game=round(lw[i][-3] / lw[i][-1], 2),
            league_woba=round(lw[i][ci["num"]] / lw[i][ci["den"]], 3),
            league_xwoba=round(lw[i][ci["xnum"]] / lw[i][ci["xden"]], 3),
        )
        for i, s in sorted(pw.items())
    ]
    games = [
        Game(
            game_pk=r[0],
            date=r[1],
            home=bool(r[2]),
            opponent=r[3],
            runs_for=r[-3],
            runs_against=r[-2],
            woba_pa=int(m[ci["den"]]),
            woba=round(m[ci["num"]] / m[ci["den"]], 3) if m[ci["den"]] else None,
            xwoba=round(m[ci["xnum"]] / m[ci["xden"]], 3) if m[ci["xden"]] else None,
        )
        for r, m in zip(pad, pm, strict=True)
    ]
    measures = _search_measures(pm)
    n = len(pdays)
    cuts = np.array(
        [k for k in range(MIN_SIDE_GAMES, n - MIN_SIDE_GAMES + 1) if pdays[k - 1] != pdays[k]]
    )
    new_series = [i == 0 or pad[i][2:4] != pad[i - 1][2:4] for i in range(n)]
    diff, half, top, p_date, p_any = search_test(
        np.array([m[1] for m in measures]),
        np.array([m[2] for m in measures]),
        cuts,
        np.cumsum(new_series),
        rng,
    )
    profiles = [
        _profile(
            name, y, w, pdays, last_before, rng, places, cuts,
            (int(cuts[k]), float(diff[i, k]), float(half[i, k]), float(p_date[i]), float(p_any[i])),
        )
        for i, ((name, y, w, places), k) in enumerate(zip(measures, top, strict=True))
    ]  # fmt: skip
    first_after = next(d for d in pdays if d > last_before)
    story = explain(
        conn,
        season,
        last_before,
        _value(values),
        _PA,
        {h.player_id: h.name for h in (*hitters, *arrivals, *departures, *limited)},
    )
    story.notes.extend(date_warning(next(p for p in profiles if p.measure == "runs_per_game")))
    return TurnaroundCase(
        season=season,
        through=pdays[-1],
        sources=[
            "MLB Stats API schedule and final scores",
            "Baseball Savant (Statcast) pitch-level and batted-ball data",
            "Baseball Savant expected statistics",
        ],
        coverage_window=f"Statcast, 2015 onward; regular season {season} only",
        last_before=last_before,
        first_after=first_after,
        seed=SEED,
        reps=REPS,
        record=record,
        padres=Side(before=rates("padres", "before"), after=rates("padres", "after")),
        league=Side(before=rates("league", "before"), after=rates("league", "after")),
        change=change,
        decomposition=Decomposition(
            **{k: _band(v, 3) for k, v in parts.items()},
            method=(
                "Expected wOBA is the share of plate appearances ending in a walk, hit by pitch"
                " or ball in play times its value; a strikeout is worth zero. Strikeout and walk"
                " changes are priced at the first period's expected value per ball in play;"
                " contact quality is the change in that value at the second period's"
                " ball-in-play share. Results over expected is the change in wOBA minus"
                " expected wOBA. Intervals resample games; the parts' intervals do not add."
            ),
        ),
        composition=_composition(conn, [r[0] for r in pad], pb, agg, rng),
        explanation=story,
        hitters=hitters,
        arrivals=arrivals,
        departures=departures,
        limited=limited,
        min_side_pa=MIN_SIDE_PA,
        weeks=weeks,
        games=games,
        profiles=profiles,
        weights=wts,
        coverage=_coverage(conn, season, proof),
        padres_filter=proof,
        not_measured=_NOT_MEASURED,
    )


_COMPOSITION_METHOD = (
    "same_hitters is the change in each hitter's own wOBA, weighted by his average share"
    " of plate appearances, for hitters who batted in both periods; playing_time is the"
    " shift of plate appearances among them; arrivals and departures are hitters seen in"
    " one period only, valued against the average of the team's two rates. Intervals"
    " resample games. Results, not talent: a hitter dropped after a bad month leaves with"
    " a rate lower than his true one. The intervals treat the split date as given."
    " It says who batted, not why: an easier park or schedule, or a rise across the league,"
    " lifts every hitter and lands mostly in same_hitters, so it is not proof they improved."
)


def _composition(
    conn: duckdb.DuckDBPyConnection,
    game_pks: list[int],
    before: np.ndarray,
    agg: str,
    rng: np.random.Generator,
) -> Composition:
    """The wOBA change by hitter group, with intervals from resampling games."""
    rows = conn.execute(
        f"""SELECT game_pk, batter_id, {agg} FROM {_PA}
        JOIN {_LAB} l USING (game_pk, batter_id) WHERE l.side = 'P' GROUP BY 1, 2""",
    ).fetchall()
    gi = {g: i for i, g in enumerate(game_pks)}
    bats = {b: i for i, b in enumerate(sorted({r[1] for r in rows}))}
    num, den = np.zeros((len(gi), len(bats))), np.zeros((len(gi), len(bats)))
    for r in rows:
        num[gi[r[0]], bats[r[1]]] = r[2 + _COLS.index("num")]
        den[gi[r[0]], bats[r[1]]] = r[2 + _COLS.index("den")]

    def side(mask: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        n = int(mask.sum())
        w = np.vstack([np.ones(n), rng.multinomial(n, np.full(n, 1 / n), size=REPS)])
        return w @ num[mask], w @ den[mask]

    (n0, d0), (n1, d1) = side(before), side(~before)
    both = (den[before].sum(0) > 0) & (den[~before].sum(0) > 0)
    return Composition(
        **{k: _band(v, 3) for k, v in compose(n0, d0, n1, d1, both).items()},
        method=_COMPOSITION_METHOD,
    )


def _hitters(
    conn: duckdb.DuckDBPyConnection, season: int, last_before: date, agg: str
) -> tuple[list[Hitter], list[Hitter], list[Hitter], list[Hitter]]:
    rows = conn.execute(
        f"""SELECT batter_id, game_date <= ? AS bef, {agg} FROM {_PA}
        JOIN {_LAB} l USING (game_pk, batter_id) WHERE l.side = 'P' GROUP BY 1, 2""",
        [last_before],
    ).fetchall()
    names = dict(
        conn.execute(
            "SELECT player_id, any_value(player_name) FROM player_season_batting"
            " WHERE season = ? AND team_id = ? GROUP BY 1",
            [season, PADRES_TEAM_ID],
        ).fetchall()
    )
    lines: dict[int, dict[bool, dict[str, float]]] = {}
    for r in rows:
        lines.setdefault(r[0], {})[bool(r[1])] = {
            c: float(v) for c, v in zip(_COLS, r[2:], strict=True)
        }
    empty: dict[str, float] = dict.fromkeys(_COLS, 0.0)
    out: tuple[list[Hitter], ...] = ([], [], [], [])
    for pid, by in lines.items():
        if pid not in names:
            raise ExportError(f"Padres hitter {pid} has no Padres season row")
        b, a = by.get(True, empty), by.get(False, empty)
        h = Hitter(player_id=pid, name=names[pid], before=_line(b), after=_line(a))
        if b["pa"] >= MIN_SIDE_PA and a["pa"] >= MIN_SIDE_PA:
            out[0].append(h)
        elif not b["pa"]:
            out[1].append(h)
        elif not a["pa"]:
            out[2].append(h)
        else:
            out[3].append(h)
    key: Callable[[Hitter], int] = lambda h: -(h.before.pa + h.after.pa)  # noqa: E731
    return tuple(sorted(lst, key=key) for lst in out)  # type: ignore[return-value]


def refuse_missing(conn: duckdb.DuckDBPyConnection, season: int) -> None:
    """Stop when Padres plate appearances or batted-ball values are missing from the store.

    Every game can have pitches while one hitter, or one month's batted balls, is absent; the
    before and after then compare different hitters. Needs :func:`build_outcomes` to have run.

    Raises:
        ExportError: Naming the hitters or the months that are short.
    """
    rows = conn.execute(
        f"""WITH f AS (SELECT batter_id, count(*) FILTER (WHERE outcome IS NOT NULL) AS n
          FROM {_PA} JOIN {_LAB} l USING (game_pk, batter_id) WHERE l.side = 'P' GROUP BY 1)
        SELECT any_value(s.player_name), sum(s.pa), coalesce(any_value(f.n), 0)
        FROM player_season_batting s LEFT JOIN f ON f.batter_id = s.player_id
        WHERE s.season = ? AND s.team_id = ? GROUP BY s.player_id
        ORDER BY sum(s.pa) - coalesce(any_value(f.n), 0) DESC""",
        [season, PADRES_TEAM_ID],
    ).fetchall()
    official, found = sum(r[1] for r in rows), sum(r[2] for r in rows)
    if not official:
        raise ExportError(f"no official Padres plate appearances for {season}")
    if found < MIN_PA_SHARE * official:
        worst = ", ".join(f"{n} {int(f)} of {int(o)}" for n, o, f in rows[:3] if f < o)
        raise ExportError(
            f"pitch data holds {int(found)} of {int(official)} official Padres plate appearances;"
            f" shortest: {worst}"
        )
    months = conn.execute(
        f"""SELECT month(p.game_date), count(*),
          count(*) FILTER (WHERE events IS NULL OR x IS NULL) AS short
        FROM {_PA} p JOIN {_LAB} l USING (game_pk, batter_id)
        WHERE l.side = 'P' AND outcome = 'bip' AND events IS DISTINCT FROM 'sac_bunt'
        GROUP BY 1 HAVING short > ? * count(*) ORDER BY 1""",
        [MAX_BIP_SHORT],
    ).fetchall()
    if months:
        said = ", ".join(f"month {m}: {miss} of {n}" for m, n, miss in months)
        raise ExportError(f"Padres batted balls without a result or expected value: {said}")


def _coverage(conn: duckdb.DuckDBPyConnection, season: int, proof: FilterProof) -> Coverage:
    lg = conn.execute(
        """WITH t AS (SELECT DISTINCT batter_id FROM statcast_batter_pitches
                      WHERE season = ? AND game_type = 'R')
        SELECT (SELECT count(*) FROM t), count(*), count(*) FILTER (WHERE pa >= 100),
          sum(pa) FILTER (WHERE player_id IN (SELECT batter_id FROM t)), sum(pa)
        FROM statcast_batting_expected WHERE year = ?""",
        [season, season],
    ).fetchone()
    pad = conn.execute(
        f"""SELECT count(*) FILTER (WHERE outcome IS NOT NULL),
          (SELECT sum(pa) FROM player_season_batting WHERE season = ? AND team_id = ?)
        FROM {_PA} JOIN {_LAB} l USING (game_pk, batter_id) WHERE l.side = 'P'""",
        [season, PADRES_TEAM_ID],
    ).fetchone()
    q = conn.execute(
        f"""SELECT count(*) FILTER (WHERE outcome IS NULL),
          count(*) FILTER (WHERE events = 'sac_bunt'),
          count(*) FILTER (WHERE outcome = 'bip' AND x IS NULL AND events <> 'sac_bunt'),
          count(*) FILTER (WHERE outcome = 'bip' AND events IS NULL) FROM {_PA}"""
    ).fetchone()
    assert lg and pad and q
    return Coverage(
        league_hitters_in_table=lg[0],
        league_hitters_in_savant=lg[1],
        league_hitters_100_pa=lg[2],
        league_pa_share_pct=round(100 * lg[3] / lg[4], 1),
        league_pa_missing=int(lg[4] - lg[3]),
        padres_pa_found=pad[0],
        padres_pa_official=int(pad[1]),
        unresolved_at_bats=q[0],
        sac_bunts=q[1],
        bip_without_xwoba=q[2],
        bip_without_event=q[3],
    )


_NOT_MEASURED = [
    Missing(
        item="Hitting with runners in scoring position",
        reason="The pitch table stores no base or out state, so situational splits are absent.",
    ),
    Missing(
        item="Intentional walks",
        reason=(
            "Automatic intentional walks throw no pitch, so they never reach the pitch table;"
            " they are left out of every rate, as wOBA leaves them out."
        ),
    ),
    Missing(
        item="League hitters with fewer than 100 plate appearances",
        reason=(
            "League pitch data is loaded only for hitters with 100 or more plate appearances"
            " in Savant's expected-stats table, plus Padres tracked one by one. The share is"
            " of plate appearances, not pitches; the missing hitters skew toward bench and"
            " call-up bats, so league rates lean slightly high."
        ),
    ),
    Missing(
        item="Strength of opposing pitching and parks, in the rates and their changes",
        reason=(
            "Only the explanation block adjusts for them. Every other rate and change here is as"
            " played."
        ),
    ),
    Missing(
        item="Baserunning, stolen bases and sequencing",
        reason=(
            "Runs per game include them, plate-appearance rates do not, so the two can move apart."
        ),
    ),
]


if __name__ == "__main__":
    from padres_analytics.storage.db import connect

    if len(sys.argv) not in (4, 5):
        sys.exit(
            "usage: python -m padres_analytics.export.turnaround <dir> <season> <last_before> [db]"
        )
    with connect(Path(sys.argv[4]) if len(sys.argv) == 5 else None, read_only=True) as c:
        r = export_turnaround(
            c, int(sys.argv[2]), date.fromisoformat(sys.argv[3]), Path(sys.argv[1])
        )
    print(f"{r.season}: {r.record['before'].games} + {r.record['after'].games} games written")
