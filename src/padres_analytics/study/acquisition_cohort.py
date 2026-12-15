"""Pure computation for the pitcher acquisition study: windows, matching, contrast.

Rows are supplied by the caller. Nothing here reads a database, imputes a rate
or declares a winner: an overlap alarm returns counts and limitations only.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass
from datetime import date
from statistics import fmean, stdev

HISTORY = (-90, -46)
BASELINE = (-45, -1)
FOLLOW_UP = (1, 45)
CONTROLS_PER_SET = 3
SD_LIMIT = 1.0
COVERAGE_FLOOR = 0.80
SMD_LIMIT = 0.10
COORDS = ("age", "log_bf", "il_days")


def offset(game_day: str, trade_day: str) -> int:
    """Calendar days from the trade to the game. Negative is before the trade."""
    return (date.fromisoformat(game_day) - date.fromisoformat(trade_day)).days


def window(days: int) -> str | None:
    """Window name for a day offset. Day 0 and anything outside the three windows is None."""
    for name, (lo, hi) in (("history", HISTORY), ("baseline", BASELINE), ("follow_up", FOLLOW_UP)):
        if lo <= days <= hi:
            return name
    return None


@dataclass(frozen=True)
class Trade:
    """One incoming trade leg for a pitcher."""

    pitcher: int
    season: int
    effective: str | None
    transaction: str
    to_club: int
    from_club: int
    ambiguous: bool = False
    pending: bool = False


def first_trades(rows: list[Trade]) -> dict[tuple[int, int], tuple[str, str]]:
    """First qualifying trade per (pitcher, season) as (day 0, date source).

    The day is the effective date when present, else the transaction date, and the
    source says which. Ambiguous identities and pending pieces never qualify.
    """
    best: dict[tuple[int, int], tuple[str, str, int, int]] = {}
    for t in rows:
        if t.ambiguous or t.pending:
            continue
        day, src = (t.effective, "effective") if t.effective else (t.transaction, "transaction")
        cand = (day, src, t.to_club, t.from_club)
        key = (t.pitcher, t.season)
        if key not in best or (cand[0], cand[2], cand[3]) < (
            best[key][0],
            best[key][2],
            best[key][3],
        ):
            best[key] = cand
    return {k: (v[0], v[1]) for k, v in sorted(best.items())}


@dataclass(frozen=True)
class Line:
    """Pooled pitching line with one walk definition throughout."""

    bf: int
    k: int
    bb: int


def pool(lines: list[Line]) -> Line:
    """Sum counts. Never average rates."""
    return Line(sum(x.bf for x in lines), sum(x.k for x in lines), sum(x.bb for x in lines))


def kbb_rate(line: Line) -> float | None:
    """100 * (K - BB) / BF in percentage points, or None when BF is zero."""
    return None if line.bf <= 0 else 100.0 * (line.k - line.bb) / line.bf


def rate_change(before: Line, after: Line) -> float | None:
    """Percentage-point change, only when both sides faced a batter."""
    a, b = kbb_rate(before), kbb_rate(after)
    return None if a is None or b is None else b - a


def count_change(before: Line, after: Line) -> int:
    """Change in K - BB counts. Zero workload counts as zero, so skill and usage mix."""
    return (after.k - after.bb) - (before.k - before.bb)


@dataclass(frozen=True)
class Pitcher:
    """Matching covariates and the outcome change (None when no follow-up)."""

    id: int
    hand: str
    role: str
    age: float
    bf: int
    il_days: float
    change: float | None = None


def _x(p: Pitcher) -> dict[str, float]:
    return {"age": p.age, "log_bf": math.log1p(p.bf), "il_days": p.il_days}


def _sds(pool_: list[Pitcher]) -> dict[str, float]:
    cols = [_x(c) for c in pool_]
    return {k: (stdev([c[k] for c in cols]) if len(cols) > 1 else 0.0) for k in COORDS}


@dataclass(frozen=True)
class MatchSet:
    """One treated pitcher and his controls, nearest first."""

    treated: int
    controls: tuple[int, ...]


def match(treated: list[Pitcher], controls: list[Pitcher]) -> tuple[list[MatchSet], Counter[int]]:
    """Three nearest controls per treated pitcher within one SD on every coordinate.

    Controls must share throwing hand and role. SDs are sample SDs of the whole
    control pool. A coordinate with zero SD requires equality and leaves the
    distance. A treated pitcher with fewer than three eligible controls gets no
    set. Controls may be reused. Ties break on ascending MLB ID.

    Returns:
        Complete sets in treated-ID order and how often each control was used.
    """
    sd = _sds(controls)
    live = [c for c in COORDS if sd[c] > 0]
    sets: list[MatchSet] = []
    used: Counter[int] = Counter()
    for t in sorted(treated, key=lambda p: p.id):
        tx = _x(t)
        scored = []
        for c in controls:
            if c.hand != t.hand or c.role != t.role:
                continue
            cx = _x(c)
            if any(cx[k] != tx[k] for k in COORDS if sd[k] == 0):
                continue
            if any(abs(cx[k] - tx[k]) > SD_LIMIT * sd[k] for k in live):
                continue
            dist = math.sqrt(sum(((cx[k] - tx[k]) / sd[k]) ** 2 for k in live))
            scored.append((dist, c.id))
        if len(scored) >= CONTROLS_PER_SET:
            ids = tuple(i for _, i in sorted(scored)[:CONTROLS_PER_SET])
            sets.append(MatchSet(t.id, ids))
            used.update(ids)
    return sets, used


def _chg(p: Pitcher) -> float:
    if p.change is None:
        raise ValueError(f"pitcher {p.id} has no observed change")
    return p.change


def contrast(treated: list[Pitcher], controls: list[Pitcher]) -> dict[str, object]:
    """Matched and unadjusted contrasts with the overlap alarm.

    Only pitchers with an observed follow-up change enter. Coverage is matched
    treated over eligible treated. Any alarm returns counts and limitations and
    no estimate.
    """
    t_obs = [t for t in treated if t.change is not None]
    c_obs = [c for c in controls if c.change is not None]
    sets, used = match(t_obs, c_obs)
    by_id = {c.id: c for c in c_obs}
    tmap = {t.id: t for t in t_obs}
    coverage = len(sets) / len(t_obs) if t_obs else 0.0
    sd = _sds(c_obs)
    smd: dict[str, float] = {}
    if sets:
        for k in COORDS:
            if sd[k] == 0:
                continue
            tm = fmean(_x(tmap[s.treated])[k] for s in sets)
            cm = fmean(_x(by_id[i])[k] for s in sets for i in s.controls)
            smd[k] = (tm - cm) / sd[k]
    alarms = []
    if coverage < COVERAGE_FLOOR:
        alarms.append(f"treated coverage {coverage:.2f} below {COVERAGE_FLOOR}")
    alarms += [
        f"|SMD| {v:.3f} on {k} above {SMD_LIMIT}" for k, v in smd.items() if abs(v) > SMD_LIMIT
    ]
    out: dict[str, object] = {
        "treated": len(t_obs),
        "controls": len(c_obs),
        "matched_sets": len(sets),
        "coverage": coverage,
        "smd": smd,
        "control_reuse": dict(used),
        "alarms": alarms,
    }
    if alarms or not sets:
        out["verdict"] = None
        out["limitations"] = "overlap alarm or no complete set: counts only, no comparative verdict"
        return out
    diffs = [_chg(tmap[s.treated]) - fmean(_chg(by_id[i]) for i in s.controls) for s in sets]
    out["matched_contrast"] = fmean(diffs)
    out["unadjusted_contrast"] = fmean(_chg(t) for t in t_obs) - fmean(_chg(c) for c in c_obs)
    out["verdict"] = "estimate"
    return out
