"""Why the Padres' runs per game changed at a named date: which accounts carry it.

Eight accounts in runs per game add up to the change. Each plate appearance's expected value
is read with one ruler on both sides of the date, then the league's movement, the opposing
pitching and the park come off; what is left is split into the same hitters' own rate and who
batted. Results over expected and runs over events are the last two parts. Opponents and parks
are measured on hitters who are not Padres, so the club never grades its own schedule.

A gain shared by the whole lineup is also what drawing the weaker pitchers on the same clubs
would leave. Without a pitcher id the record says so instead of choosing.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import NormalDist
from typing import TYPE_CHECKING, Literal

import numpy as np
from pydantic import BaseModel, ConfigDict

from padres_analytics.config import PADRES_TEAM_ID
from padres_analytics.detect.aggregates import _SWING
from padres_analytics.export.chase import _LAB

if TYPE_CHECKING:
    from datetime import date

    import duckdb

Mechanism = Literal[
    "hitter_rate",
    "who_batted",
    "opponent",
    "park",
    "results_over_expected",
    "sequencing",
    "definition",
    "league_wide",
]
Status = Literal["supported", "ruled_out", "cannot_tell"]
Verdict = Literal["explained", "mixed", "cannot_distinguish", "no_change_found"]

UNIT = "runs per game"
MATTERS = 0.25  # runs a game: about 20 runs over half a season, two wins
SMALL = 0.5
# Four accounts carry sampling noise, so each is held to 5% over four looks.
SUPPORT_Z = 2.5
# Once the change itself is beyond chance, "nothing happened" is already rejected.
CHANGED_Z = 2.24
Z95 = 1.96
Z90 = 1.645
MIN_HITTER_PA = 50
SCHEDULE_SHIFT = 0.03  # wOBA: the gap between an average hitter and a good one
REPS = 2000
SEED = 2026
EM_STEPS = 12
MIN_PITCHER_SHARE = 0.95
MIN_SWING_SHARE = 0.5
# A redefinition moves a value by a set amount; real 2026 balls of one speed and angle keep
# theirs within .0001 across the season.
VALUE_SHIFT = 0.01
RUNS_SHIFT = 0.15
SHIFT_Z = 4.0


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Interval(_Strict):
    """A change with its 95% interval."""

    value: float
    lo: float
    hi: float


class Account(_Strict):
    """One mechanism's share of the change, in runs per game."""

    mechanism: Mechanism
    estimate: float
    lo: float
    hi: float
    unit: str = UNIT
    allocation_lo: float
    allocation_hi: float
    status: Status
    rival: str
    overturned_by: str
    basis: str


class Group(_Strict):
    """Mechanisms this evidence cannot tell apart."""

    mechanisms: list[Mechanism]
    why: str


class Settles(_Strict):
    """A measurement that would tell them apart."""

    measurement: str
    table: str
    column: str
    settles: list[Mechanism]


class Mover(_Strict):
    """A hitter whose own expected wOBA moved, after schedule, park, league and teammates."""

    player_id: int
    name: str
    direction: Literal["up", "down"]
    change: float
    lo: float
    hi: float
    pa_before: int
    pa_after: int


class Explanation(_Strict):
    """What carried the change, what did not, and what this evidence cannot say."""

    headline: Interval
    verdict: Verdict
    accounts: list[Account]
    cannot_separate: list[Group]
    would_settle: list[Settles]
    players: list[Mover]
    sums_to: float
    notes: list[str]


@dataclass(frozen=True)
class _Plates:
    """One entry per plate appearance that counts in wOBA."""

    game: np.ndarray
    batter: np.ndarray
    late: np.ndarray
    padres: np.ndarray
    opponent: np.ndarray
    venue: np.ndarray
    platoon: np.ndarray
    pitcher: np.ndarray
    value: np.ndarray
    expected: np.ndarray
    kind: np.ndarray
    speed: np.ndarray
    angle: np.ndarray


def _load(
    conn: duckdb.DuckDBPyConnection, season: int, last_before: date, value_sql: str, pa_table: str
) -> _Plates:
    rows = conn.execute(
        f"""WITH side AS (
          SELECT p.game_pk, p.batter_id, g.home_team_id AS h, g.away_team_id AS a, g.venue_id,
            max(s.team_id) AS team, count(DISTINCT s.team_id) AS clubs
          FROM (SELECT DISTINCT game_pk, batter_id FROM {pa_table}) p
          JOIN game_schedule g USING (game_pk)
          LEFT JOIN player_season_batting s ON s.player_id = p.batter_id AND s.season = ?
            AND s.team_id IN (g.home_team_id, g.away_team_id)
          WHERE g.home_score IS NOT NULL GROUP BY ALL),
        last AS (SELECT game_pk, at_bat_number, arg_max(stand, pitch_number) AS stand,
            arg_max(p_throws, pitch_number) AS throws
          FROM statcast_batter_pitches WHERE season = ? AND game_type = 'R' GROUP BY 1, 2),
        ball AS (SELECT game_pk, at_bat_number, arg_max(launch_speed, pitch_number) AS launch_speed,
            arg_max(launch_angle, pitch_number) AS launch_angle
          FROM statcast_batted_balls WHERE season = ? AND game_type = 'R' GROUP BY 1, 2),
        arm AS (SELECT game_pk, at_bat_number, any_value(pitcher) AS pitcher
          FROM league_plate_appearances
          WHERE season = ? AND game_type = 'R' GROUP BY 1, 2)
        SELECT p.game_pk, p.batter_id, p.game_date > ?, coalesce(team, -1),
          CASE WHEN team = h THEN a WHEN team = a THEN h ELSE -1 END,
          coalesce(venue_id, -1),
          CASE WHEN stand IS NULL OR throws IS NULL THEN 'none' ELSE stand || throws END,
          coalesce(arm.pitcher, -1), {value_sql}, coalesce(p.x, {value_sql}), p.outcome,
          if(p.outcome = 'bip', launch_speed, NULL), if(p.outcome = 'bip', launch_angle, NULL)
        FROM {pa_table} p JOIN side USING (game_pk, batter_id)
        LEFT JOIN last USING (game_pk, at_bat_number)
        LEFT JOIN arm USING (game_pk, at_bat_number)
        LEFT JOIN ball USING (game_pk, at_bat_number)
        WHERE clubs <= 1 AND p.outcome IS NOT NULL
          AND NOT (p.outcome = 'bip' AND coalesce(p.events, 'sac_bunt') = 'sac_bunt')""",
        [season, season, season, season, last_before],
    ).fetchnumpy()
    c = [
        np.ma.filled(v, np.nan) if np.ma.isMaskedArray(v) else np.asarray(v) for v in rows.values()
    ]
    return _Plates(
        game=c[0], batter=c[1], late=c[2].astype(int), padres=c[3] == PADRES_TEAM_ID,
        opponent=c[4], venue=c[5], platoon=c[6].astype(str), pitcher=c[7],
        value=c[8].astype(float), expected=c[9].astype(float), kind=c[10].astype(str),
        speed=c[11].astype(float), angle=c[12].astype(float),
    )  # fmt: skip


def _codes(x: np.ndarray) -> tuple[np.ndarray, int]:
    u, i = np.unique(x, return_inverse=True)
    return i, len(u)


def _mean_shift(r: np.ndarray, late: np.ndarray) -> tuple[float, float]:
    """After minus before and its standard error."""
    a, b = r[late == 1], r[late == 0]
    if min(len(a), len(b)) < 2:
        return 0.0, math.inf
    return float(a.mean() - b.mean()), math.sqrt(a.var() / len(a) + b.var() / len(b))


def _reread(p: _Plates) -> tuple[np.ndarray, list[str], bool]:
    """Expected values read with the first period's ruler, and what was redefined.

    A ball of one speed and angle, a walk and a strikeout are worth the same all season. When
    they are not, for everyone, for one class of ball or for one group of hitters, the measure
    changed and not the hitting. Such a change is invisible in the league's average.

    Returns:
        Expected values to use, what changed (empty when nothing did), and whether balls in
        play could be checked at all.
    """
    x, found = p.expected.copy(), []
    for kind, word in (("bb", "a walk"), ("hbp", "a hit by pitch"), ("k", "a strikeout")):
        at = p.kind == kind
        shift, se = _mean_shift(p.expected[at], p.late[at])
        if abs(shift) >= VALUE_SHIFT and abs(shift) > SHIFT_Z * se:
            x[at & (p.late == 1)] -= shift
            found.append(f"{word} is worth {shift:+.3f} after the date")
    ball = (p.kind == "bip") & np.isfinite(p.speed) & np.isfinite(p.angle)
    if ball.sum() < 0.9 * (p.kind == "bip").sum():
        return x, found, False
    s, a, late, e = p.speed[ball], p.angle[ball], p.late[ball], p.expected[ball]
    cell, n = _codes(np.floor(s / 3) * 1000 + np.floor(a / 4))
    coarse, m = _codes(np.floor(s / 15) * 1000 + np.floor(a / 20))
    first = late == 0
    count = np.bincount(cell[first], minlength=n)
    ruler = np.bincount(cell[first], e[first], n) / np.maximum(count, 1)
    wide = np.bincount(coarse[first], e[first], m) / np.maximum(
        np.bincount(coarse[first], minlength=m), 1
    )
    read = np.where(count[cell] >= 5, ruler[cell], wide[coarse])
    r = e - read
    said = []
    ours = p.padres[ball]
    for who, at in (("league", ~ours), ("Padres", ours)):
        shift, se = _mean_shift(r[at], late[at])
        if abs(shift) >= VALUE_SHIFT and abs(shift) > SHIFT_Z * se:
            said.append(f"the same {who} batted ball is worth {shift:+.3f} after the date")
    spread = {
        "class of batted ball": coarse,
        "hitter": _codes(p.batter[ball])[0],
        "park": _codes(p.venue[ball])[0],
    }
    for word, by in spread.items():
        size, z = _uneven(r, late, by)
        if size >= VALUE_SHIFT and z > SHIFT_Z:
            said.append(f"values moved unevenly by {word} (spread {size:.3f}) after the date")
    if said:
        x[np.flatnonzero(ball)] = read
    return x, found + said, True


def _uneven(r: np.ndarray, late: np.ndarray, by: np.ndarray) -> tuple[float, float]:
    """Spread of true before-to-after shifts across groups, and its z against none."""
    n = int(by.max()) + 1
    n0, n1 = (np.bincount(by[late == h], minlength=n) for h in (0, 1))
    use = np.minimum(n0, n1) >= 20
    if use.sum() < 3:
        return 0.0, 0.0
    m0, m1 = (
        np.bincount(by[late == h], r[late == h], n)[use] / c[use] for h, c in ((0, n0), (1, n1))
    )
    v = (
        np.bincount(by, r * r, n)[use] / (n0 + n1)[use]
        - (np.bincount(by, r, n)[use] / (n0 + n1)[use]) ** 2
    )
    d, var = m1 - m0, np.maximum(v, 1e-8) * (1 / n0[use] + 1 / n1[use])
    excess = d**2 - var
    w = 1 / var**2
    tau2 = float((w * excess).sum() / w.sum())
    # Fourth moments of real batted balls are heavy, so the null spread is taken as twice the
    # normal one.
    return math.sqrt(max(tau2, 0.0)), tau2 / (2 * math.sqrt(2 / w.sum()))


@dataclass(frozen=True)
class _Effects:
    """Effects of schedule and place, shrunk toward zero, with their joint covariance."""

    per_plate: np.ndarray
    cov: np.ndarray
    start: np.ndarray
    period: float


Factor = tuple[np.ndarray, int]


def _effects(y: np.ndarray, fit: np.ndarray, factors: list[Factor], late: np.ndarray) -> _Effects:
    """Additive model on the ``fit`` rows: the period is fixed, every factor is shrunk.

    How far each factor varies is estimated from those rows. The first factor is the batter;
    ``per_plate`` holds one column per later factor, for every plate appearance.
    """
    cols = [(late, 2), *factors]
    start = np.cumsum([0, *(n for _, n in cols)])
    size = int(start[-1])
    z, b = np.zeros((size, size)), np.zeros(size)
    for i, (ci, ni) in enumerate(cols):
        b[start[i] : start[i + 1]] = np.bincount(ci[fit], y[fit], ni)
        for j in range(i, len(cols)):
            cj, nj = cols[j]
            block = np.bincount(ci[fit] * nj + cj[fit], minlength=ni * nj).reshape(ni, nj)
            z[start[i] : start[i + 1], start[j] : start[j + 1]] = block
            z[start[j] : start[j + 1], start[i] : start[i + 1]] = block.T
    yy, n = float(y[fit] @ y[fit]), int(fit.sum())
    tau2, s2 = np.full(len(factors), 1e-4), float(y[fit].var())
    inv, u = z, b
    for _ in range(EM_STEPS):
        lam = np.concatenate([[0.0, 0.0], *(np.full(n, s2 / t) for (_, n), t in
                              zip(factors, tau2, strict=True))])  # fmt: skip
        inv = np.linalg.inv(z + np.diag(lam))
        u = inv @ b
        for f, (_, m) in enumerate(factors):
            at = slice(start[f + 1], start[f + 2])
            tau2[f] = max((u[at] @ u[at] + s2 * np.trace(inv[at, at])) / m, 1e-8)
        s2 = (yy - float(u @ b)) / (n - 2)
    per = np.column_stack([u[start[f + 1] + c] for f, (c, _) in enumerate(factors) if f])
    return _Effects(per, s2 * inv, start, float(u[1] - u[0]))


def _contrast_se(e: _Effects, factors: list[Factor], use: range, rows: np.ndarray,
                 late: np.ndarray) -> float:  # fmt: skip
    """Standard error of the Padres' change in exposure to the factors in ``use``."""
    c = np.zeros(int(e.start[-1]))
    for f in use:
        code, m = factors[f][0][rows], factors[f][1]
        for h, sign in ((1, 1), (0, -1)):
            c[e.start[f + 1] : e.start[f + 2]] += (
                sign * np.bincount(code[late == h], minlength=m) / (late == h).sum()
            )
    return math.sqrt(max(float(c @ e.cov @ c), 0.0))


def _run_value(p: _Plates, sched: list[tuple]) -> tuple[float, float, float]:
    """Runs a game per point of wOBA, and how far runs moved beyond events elsewhere.

    Read from club-games without a Padres hitter.

    Returns:
        Slope, the league's shift in runs beyond events, and its standard error.
    """
    at = ~p.padres & (p.opponent >= 0)
    game = {r[0]: r for r in sched}
    code, n = _codes(p.game[at].astype(np.int64) * 1000 + p.opponent[at].astype(np.int64))
    pick = np.zeros(n, int)
    pick[code] = np.flatnonzero(at)
    woba = np.bincount(code, p.value[at], n) / np.bincount(code, minlength=n)
    rows = [game[int(k)] for k in p.game[pick]]
    # The batting club is the one that is not the opponent.
    runs = np.array(
        [r[5] if r[2] == o else r[4] for r, o in zip(rows, p.opponent[pick], strict=True)], float
    )
    slope, level = np.polyfit(woba, runs, 1)
    shift, se = _mean_shift(runs - slope * woba - level, p.late[pick])
    return float(slope), shift, se


def _split(
    n0: np.ndarray, d0: np.ndarray, n1: np.ndarray, d1: np.ndarray, share: float
) -> np.ndarray:
    """The returning hitters' own change, weighting shares ``share`` toward the later period."""
    s0, s1 = d0 / d0.sum(1, keepdims=True), d1 / d1.sum(1, keepdims=True)
    stay = (d0 > 0) & (d1 > 0)
    move = np.where(stay, n1 / np.where(d1 > 0, d1, 1) - n0 / np.where(d0 > 0, d0, 1), 0)
    return (((1 - share) * s0 + share * s1) * move).sum(1)


def _movers(
    own: np.ndarray, n: np.ndarray, late: np.ndarray, sd: float, ids: np.ndarray,
    names: dict[int, str], arms: bool,
) -> tuple[list[Mover], np.ndarray]:  # fmt: skip
    """Hitters whose own rate moved, net of teammates in the same games.

    Teammates face the same pitchers in the same park, so they are the control: a hitter is
    named only when he moved by himself and against them. With pitcher ids the pitching is
    already out and his own change is enough.
    """
    side = [(own[late == h], n[late == h]) for h in (False, True)]
    pa = np.array([x[1].sum(0) for x in side])
    test = np.flatnonzero(pa.min(0) >= MIN_HITTER_PA)
    listed = np.zeros(len(ids), bool)
    if not len(test):
        return [], listed
    bar = NormalDist().inv_cdf(1 - 0.025 / len(test))
    out = []
    for h in test:
        rate, mate, var, mate_var = [], [], [], []
        for y, m in side:
            w = m[:, h] / m[:, h].sum()
            rest = m.sum(1) - m[:, h]
            rate.append(y[:, h].sum() / m[:, h].sum())
            mate.append(w @ ((y.sum(1) - y[:, h]) / rest))
            var.append(sd**2 / m[:, h].sum())
            mate_var.append(sd**2 * (w**2 / rest).sum())
        d, se = rate[1] - rate[0], math.sqrt(sum(var))
        net, net_se = d - (mate[1] - mate[0]), math.sqrt(sum(var) + sum(mate_var))
        if abs(d) > bar * se and (arms or (abs(net) > bar * net_se and net * d > 0)):
            listed[h] = True
            pid = int(ids[h])
            out.append(
                Mover(
                    player_id=pid, name=names.get(pid, str(pid)),
                    direction="up" if d > 0 else "down", change=round(d, 3),
                    lo=round(d - Z95 * se, 3), hi=round(d + Z95 * se, 3),
                    pa_before=int(pa[0, h]), pa_after=int(pa[1, h]),
                )
            )  # fmt: skip
    return sorted(out, key=lambda m: -abs(m.change)), listed


def _met(
    y: np.ndarray, n: np.ndarray, late: np.ndarray, ids: np.ndarray, names: dict[int, str]
) -> list[str]:
    """Name hitters whose own schedule and parks changed enough to look like a new level."""
    n0, n1 = n[~late].sum(0), n[late].sum(0)
    use = np.flatnonzero(np.minimum(n0, n1) >= MIN_HITTER_PA)
    d = y[late].sum(0)[use] / n1[use] - y[~late].sum(0)[use] / n0[use]
    return [
        f"Opponents and parks were worth {v:+.3f} of wOBA to {names.get(int(ids[h]), ids[h])}"
        " after the date. That is not his own change."
        for h, v in zip(use, d, strict=True)
        if abs(v) >= SCHEDULE_SHIFT
    ]


def _bat_speed(
    conn: duckdb.DuckDBPyConnection, season: int, last_before: date
) -> tuple[np.ndarray, float, float] | None:
    """Padres swings by game and hitter, against the league at the same pitch, zone and count.

    Returns:
        Rows of (game, batter, swings, summed speed over the league), the smaller side's share
        of swings measured, and the league's expected wOBA per mph; None without the column.
    """
    rows = conn.execute(
        f"""WITH s AS (
          SELECT game_pk, batter_id, game_date > ? AS late, bat_speed, coalesce(pitch_type, '')
            AS kind, coalesce(zone, 0) AS zone, {_SWING} AS swing,
            least(2, count(*) FILTER (WHERE type = 'S') OVER (PARTITION BY game_pk, at_bat_number
              ORDER BY pitch_number ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING)) AS strikes
          FROM statcast_batter_pitches WHERE season = ? AND game_type = 'R'),
        t AS (SELECT s.*, l.side IS NOT DISTINCT FROM 'P' AS padres FROM s
          LEFT JOIN {_LAB} l USING (game_pk, batter_id) WHERE swing),
        cell AS (SELECT late, kind, zone, strikes, avg(bat_speed) AS par FROM t
          WHERE NOT padres AND bat_speed IS NOT NULL GROUP BY ALL HAVING count(*) >= 20)
        SELECT game_pk, batter_id, any_value(late), count(*), count(bat_speed - par),
          coalesce(sum(bat_speed - par), 0)
        FROM t LEFT JOIN cell USING (late, kind, zone, strikes) WHERE padres GROUP BY 1, 2""",
        [last_before, season],
    ).fetchall()
    a = np.array(rows, float).reshape(-1, 6)
    if not len(a) or not a[:, 4].sum():
        return None
    share = min(a[a[:, 2] == h, 4].sum() / max(a[a[:, 2] == h, 3].sum(), 1) for h in (0, 1))
    slope = conn.execute(
        """WITH v AS (SELECT batter_id, avg(bat_speed) AS mph, count(bat_speed) AS n
          FROM statcast_batter_pitches WHERE season = ? AND game_type = 'R' GROUP BY 1)
        SELECT regr_slope(e.est_woba, v.mph) FROM v JOIN statcast_batting_expected e
          ON e.player_id = v.batter_id AND e.year = ? WHERE n >= 150""",
        [season, season],
    ).fetchone()
    return a[:, [0, 1, 4, 5]], float(share), float((slope or (0.0,))[0] or 0.0)


_RIVAL: dict[Mechanism, tuple[str, str]] = {
    "hitter_rate": ("opponent", "pitcher ids showing they drew weaker pitchers by as much"),
    "who_batted": ("hitter_rate", "the returning hitters' own rates moving by as much"),
    "opponent": ("hitter_rate", "that pitching doing no worse than usual against other clubs"),
    "park": ("opponent", "visiting hitters in those parks hitting at their usual level"),
    "results_over_expected": (
        "definition",
        "the gap between results and contact lasting in games not yet played",
    ),
    "sequencing": (
        "definition",
        "runs staying above what the events are worth in games not yet played",
    ),
    "definition": ("league_wide", "old and new values agreeing on the same batted balls"),
    "league_wide": ("definition", "other clubs' scoring staying flat over the same dates"),
}
_BASIS: dict[Mechanism, str] = {
    "hitter_rate": "expected wOBA of hitters who batted on both sides, after schedule and park",
    "who_batted": "shares of plate appearances, arrivals and departures, at adjusted rates",
    "opponent": "what the same pitching allowed to every other club's hitters",
    "park": "what hitters who are not Padres did in the same parks",
    "results_over_expected": "wOBA minus expected wOBA, net of league, opponent and park",
    "sequencing": "runs scored minus what the events are worth, net of the league",
    "definition": "the value given to the same batted ball, walk or event before and after",
    "league_wide": "the same hitters' movement when they are not Padres",
}
_ARMS = Settles(
    measurement="who pitched each plate appearance",
    table="statcast_all_pitches",
    column="pitcher",
    settles=["hitter_rate", "opponent"],
)
_SWINGS = Settles(
    measurement="bat speed at the same pitch, zone and count (a rise only)",
    table="statcast_batter_pitches",
    column="bat_speed",
    settles=["hitter_rate"],
)


def explain(
    conn: duckdb.DuckDBPyConnection,
    season: int,
    last_before: date,
    value_sql: str,
    pa_table: str,
    names: dict[int, str],
) -> Explanation:
    """Split the change in Padres runs per game after ``last_before`` into its accounts.

    Args:
        conn: Connection holding the at-bat and Padres-hitter tables the export builds.
        season: Season.
        last_before: Last game day of the first period.
        value_sql: SQL for a plate appearance's wOBA value.
        pa_table: Name of the at-bat table.
        names: Padres hitters by player id.
    """
    p = _load(conn, season, last_before, value_sql, pa_table)
    sched = conn.execute(
        """SELECT game_pk, game_date > ?, home_team_id, away_team_id, home_score, away_score
        FROM game_schedule WHERE season = ? AND game_type = 'R' AND home_score IS NOT NULL
        ORDER BY game_date, game_pk""",
        [last_before, season],
    ).fetchall()
    expected, redefined, checked = _reread(p)

    arms = float((p.pitcher >= 0).mean()) >= MIN_PITCHER_SHARE
    others = ~p.padres & (p.opponent >= 0)
    clubs_known = others.sum() >= 0.9 * (~p.padres).sum()
    parks_known = clubs_known and bool((p.venue >= 0).all())
    pitching = [p.opponent, p.opponent * 2 + p.late, p.platoon, *([p.pitcher] if arms else [])]
    factors = [_codes(x) for x in (p.batter, *pitching, p.venue, p.venue * 2 + p.late)]
    faced, placed = range(1, len(pitching) + 1), range(len(pitching) + 1, len(factors))
    models = [_effects(y, others, factors, p.late) for y in (expected, p.value - expected)]
    slope, beyond, beyond_se = _run_value(p, sched)

    pads = [r for r in sched if PADRES_TEAM_ID in (r[2], r[3])]
    gid = {r[0]: i for i, r in enumerate(pads)}
    runs = np.array([r[4] if r[2] == PADRES_TEAM_ID else r[5] for r in pads], float)
    glate = np.array([bool(r[1]) for r in pads])
    series = np.cumsum([i == 0 or r[2:4] != pads[i - 1][2:4] for i, r in enumerate(pads)]) - 1
    ours = np.flatnonzero(p.padres)
    late = p.late[ours]
    game = np.array([gid[k] for k in p.game[ours]])
    ids = np.unique(p.batter[ours])
    who, nb = np.searchsorted(ids, p.batter[ours]), len(ids)

    def grid(y: np.ndarray) -> np.ndarray:
        return np.bincount(game * nb + who, y, len(pads) * nb).reshape(len(pads), nb)

    rest = [
        y[ours] - m.per_plate[ours].sum(1) - m.period * late
        for y, m in zip((expected, p.value - expected), models, strict=True)
    ]
    n, own, luck = grid(np.ones(len(ours))), grid(rest[0]), grid(rest[1])
    opp, park = (
        grid(np.sum([m.per_plate[ours][:, [f - 1 for f in use]].sum(1) for m in models], axis=0))
        for use in (faced, placed)
    )
    rng = np.random.default_rng(SEED)
    w0, w1 = (_series_weights(series, glate == h, rng) for h in (False, True))
    d0, d1, a0, a1 = w0 @ n, w1 @ n, w0 @ own, w1 @ own

    def moved(y: np.ndarray) -> np.ndarray:
        return (w1 @ y).sum(1) / d1.sum(1) - (w0 @ y).sum(1) / d0.sum(1)

    period = slope * (models[0].period + models[1].period)
    per_game = (w1 @ runs) / w1.sum(1) - (w0 @ runs) / w0.sum(1)
    events = slope * moved(own + luck + opp + park) + period
    same = [_split(a0, d0, a1, d1, s) for s in (0.5, 0.0, 1.0)]
    club = moved(own)

    def within(y: np.ndarray) -> float:
        """The part of a schedule effect each returning hitter met himself."""
        return float(_split((w0 @ y)[:1], d0[:1], (w1 @ y)[:1], d1[:1], 0.5)[0])

    def model_se(which: list[_Effects], use: range) -> float:
        return slope * math.hypot(*(_contrast_se(m, factors, use, ours, late) for m in which))

    every = range(1, len(factors))
    period_se = slope * math.sqrt(sum(m.cov[0, 0] + m.cov[1, 1] - 2 * m.cov[0, 1] for m in models))
    rescored = abs(beyond) >= RUNS_SHIFT and abs(beyond) > SHIFT_Z * beyond_se
    if rescored:
        redefined.append(f"every club scores {beyond:+.2f} runs a game beyond its events")
    parts: dict[Mechanism, tuple[float, float, list[float]]] = {
        "hitter_rate": (
            slope * same[0][0],
            math.hypot(slope * same[0][1:].std(), model_se(models[:1], every)),
            [slope * s[0] for s in same],
        ),
        "who_batted": (
            slope * (club - same[0])[0],
            slope * (club - same[0])[1:].std(),
            [slope * (club - s)[0] for s in same],
        ),
        "opponent": (slope * moved(opp)[0], model_se(models, faced), [slope * within(opp)]),
        "park": (slope * moved(park)[0], model_se(models, placed), [slope * within(park)]),
        "results_over_expected": (
            slope * moved(luck)[0],
            math.hypot(slope * moved(luck)[1:].std(), model_se(models[1:], every)),
            [],
        ),
        "sequencing": (
            (per_game - events)[0] - beyond,
            math.hypot((per_game - events)[1:].std(), beyond_se),
            [],
        ),
        "definition": (beyond if rescored else 0.0, beyond_se, []),
        "league_wide": (period + (0 if rescored else beyond), math.hypot(period_se, beyond_se), []),
    }  # fmt: skip
    lo, hi = np.percentile(per_game[1:], [2.5, 97.5])
    head = Interval(value=round(float(per_game[0]), 3), lo=round(lo, 3), hi=round(hi, 3))

    sd = float(np.std(rest[0] - (own.sum(0) / n.sum(0))[who]))
    movers, listed = _movers(own, n, glate, sd, ids, names, arms)
    gain = parts["hitter_rate"][0]
    # What the hitters not named share: weaker pitching would show here too.
    keep = ~listed
    shared = slope * _split(a0[:, keep], d0[:, keep], a1[:, keep], d1[:, keep], 0.5)[0]
    alone = bool(movers) and abs(shared) < abs(gain) / 2
    notes = [f"The same measure was redefined: {r}." for r in redefined]
    notes += _met(opp + park, n, glate, ids, names)
    faster = False
    if (bats := _bat_speed(conn, season, last_before)) and not arms:
        faster, said = _swing_reading(bats, gid, ids, w0, w1, slope, gain)
        notes.append(said)
    blind: set[Mechanism] = set()
    if not clubs_known:
        blind.add("opponent")
    if not parks_known:
        blind.add("park")
    return _conclude(
        parts, head, movers, notes,
        blind=blind,
        redefined=bool(redefined), checked=checked, arms=arms, alone=alone, faster=faster,
    )  # fmt: skip


def _series_weights(series: np.ndarray, use: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Game weights from resampling whole series on one side; row 0 is the season as played."""
    s = np.unique(series[use])
    draw = rng.multinomial(len(s), np.full(len(s), 1 / len(s)), size=REPS)
    w = np.zeros((REPS + 1, len(series)))
    w[0, use] = 1
    w[1:, use] = draw[:, np.searchsorted(s, series[use])]
    return w


def _swing_reading(
    bats: tuple[np.ndarray, float, float], gid: dict[int, int], ids: np.ndarray,
    w0: np.ndarray, w1: np.ndarray, slope: float, gain: float,
) -> tuple[bool, str]:  # fmt: skip
    """Whether returning hitters swing harder, and what a flat reading could have missed."""
    rows, share, per_mph = bats
    if share < MIN_SWING_SHARE:
        return False, f"Bat speed is on {100 * share:.0f}% of swings, too few to read."
    at = np.array([gid[int(g)] for g in rows[:, 0]]) * len(ids) + np.searchsorted(ids, rows[:, 1])
    shape = (len(gid), len(ids))
    n, y = (np.bincount(at, rows[:, c], shape[0] * shape[1]).reshape(shape) for c in (2, 3))
    d = _split(w0 @ y, w0 @ n, w1 @ y, w1 @ n, 0.5)
    se = float(d[1:].std())
    faster = bool(d[0] > SUPPORT_Z * se and gain > 0)
    need = f", and this gain would need about {gain / slope / per_mph:+.1f}" if per_mph > 0 else ""
    said = (
        f"At the same pitch, zone and count the returning hitters' bat speed moved {d[0]:+.2f} mph"
        f" net of the league (95% {d[0] - Z95 * se:+.2f} to {d[0] + Z95 * se:+.2f}). The smallest"
        f" move this could reliably see is {2.8 * se:.2f} mph{need}. A flat reading rules out only"
        " a gain from swinging harder; it is not evidence of weaker pitching."
    )
    return faster, said


def _conclude(
    parts: dict[Mechanism, tuple[float, float, list[float]]], head: Interval, movers: list[Mover],
    notes: list[str], *, blind: set[Mechanism], redefined: bool, checked: bool, arms: bool,
    alone: bool, faster: bool,
) -> Explanation:  # fmt: skip
    """Turn sizes and errors into statuses and one verdict."""
    small = max(SMALL, abs(head.value) / 2)
    changed = head.lo > 0 or head.hi < 0
    bar = CHANGED_Z if changed else SUPPORT_Z
    status: dict[Mechanism, Status] = {}
    for name, (value, se, _) in parts.items():
        lo, hi = value - Z95 * se, value + Z95 * se
        if name in blind:
            status[name] = "cannot_tell"
        elif abs(value) >= MATTERS and abs(value) > se * (
            Z95 if faster and name == "hitter_rate" else bar
        ):
            status[name] = "supported"
        elif max(abs(lo), abs(hi)) < small:
            status[name] = "ruled_out"
        else:
            status[name] = "cannot_tell"
    status["definition"] = (
        "supported" if redefined else "ruled_out" if checked else "cannot_tell"
    )  # fmt: skip
    groups: list[Group] = []
    own, own_se, _ = parts["hitter_rate"]
    # Withholding an answer takes less proof than giving one.
    seen = abs(own) > Z95 * own_se or (
        own * head.value >= SMALL * abs(own) and abs(own) > Z90 * own_se
    )
    if not (arms or alone or faster) and abs(own) >= MATTERS and seen:
        status["hitter_rate"] = status["opponent"] = "cannot_tell"
        groups.append(
            Group(
                mechanisms=["hitter_rate", "opponent"],
                why=(
                    "The lineup moved together. Better hitting and drawing the weaker pitchers on"
                    " the same clubs leave the same evidence when nobody recorded who pitched."
                ),
            )
        )
    held: list[Mechanism] = [m for m, s in status.items() if s == "supported"]
    lead = max((abs(parts[m][0]) for m in held), default=0.0)
    if groups and abs(own) >= lead:
        verdict: Verdict = "cannot_distinguish"
    elif held:
        one = len(held) == 1 and not groups and lead >= abs(head.value) / 2
        # A named hitter is part of the answer unless the answer is the hitters.
        verdict = "explained" if one and (not movers or held == ["hitter_rate"]) else "mixed"
    elif movers:
        verdict = "mixed"
    elif changed:
        verdict = "cannot_distinguish"
        left: list[Mechanism] = [m for m, s in status.items() if s == "cannot_tell"]
        if len(left) > 1:
            groups.append(Group(mechanisms=left, why="None is large enough to stand out alone."))
    else:
        verdict = "no_change_found"
    accounts = []
    for name, (value, se, other) in parts.items():
        rival, overturned = _RIVAL[name]
        basis = _BASIS[name]
        if name in blind:
            basis += "; not measured here, because clubs or parks are missing from the store"
        elif name == "opponent" and not arms:
            basis += " (by club: no pitcher ids are on file)"
        elif name == "definition" and not checked:
            basis += "; batted balls have no speed and angle, so their values were not checked"
        accounts.append(
            Account(
                mechanism=name, estimate=round(value, 3), lo=round(value - Z95 * se, 3),
                hi=round(value + Z95 * se, 3), allocation_lo=round(min([value, *other]), 3),
                allocation_hi=round(max([value, *other]), 3), status=status[name], rival=rival,
                overturned_by=overturned, basis=basis,
            )
        )  # fmt: skip
    pair = any("hitter_rate" in g.mechanisms for g in groups) and not arms
    if pair and movers:
        moved = ", ".join(m.name for m in movers)
        notes = [*notes, f"Moved more than their teammates, by better hitting or by the pitchers"
                 f" they drew: {moved}."]  # fmt: skip
        movers = []
    return Explanation(
        headline=head,
        verdict=verdict,
        accounts=accounts,
        cannot_separate=groups,
        would_settle=[_ARMS, _SWINGS] if pair else [],
        players=movers,
        sums_to=round(sum(v[0] for v in parts.values()), 3),
        notes=notes,
    )
