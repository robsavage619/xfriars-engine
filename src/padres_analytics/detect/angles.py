"""Story-discovery engine: scan the data for the strongest *defensible* angle.

The unit of work is a :class:`StoryAngle` — a candidate narrative with an effect
size, a reliability (how much the sample can be trusted), and direction-aware
copy. Detectors return ``None`` when the signal does not clear a significance
gate, so the engine never manufactures a story out of noise.

Defensibility rests on three things baked in here:

1. **Reliability before assertion.** Every talent claim carries a reliability
   ``r = n / (n + k)`` (Tango/Lichtman/Dolphin, *The Book*: ``k = 220`` PA for
   wOBA). Small samples are surfaced as low confidence and softened, or not at
   all. We never state a claim more confident than the sample supports.
2. **Significance gates.** A divergence must exceed a threshold *and* a minimum
   sample to become a story. A 5-point wOBA wobble over 80 PA is not a story.
3. **A traceable corpus.** Each angle carries every number it asserts as a
   :class:`Stat`; the renderer/verifier checks that nothing reaches the card
   that is not in this corpus (parity with the repo's digit-audit discipline).
"""

from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, field, replace
from datetime import date

import duckdb

from padres_analytics.config import PADRES_TEAM_ID
from padres_analytics.detect.interest import score_signal
from padres_analytics.detect.park import (
    ParkFactor,
    compute_park_factors,
    neutralize,
    park_share_caveat,
)
from padres_analytics.detect.season_change import (
    MEASURED_TO,
    Shift,
    contact_shift,
    plate_shifts,
)

# Re-exported: canonical definition lives in detect.sql; leads/reconcile import it here.
from padres_analytics.detect.sql import available_roster_ids as available_roster_ids

logger = logging.getLogger(__name__)

# Regression-to-the-mean break-even for wOBA (The Book, 2007).
REGRESSION_PA_PRIOR = 220

# Reliability prior for swing-decision rates (chase%, whiff%) — approach_outlier
# used the wOBA prior above by omission, which understates confidence in every
# approach card: a decision metric stabilizes far faster than a results metric
# like wOBA, because it has one fewer source of noise (whether contact turns
# into a hit) baked in. FanGraphs' cached sample-size primer
# (fangraphs-library--sample-size) doesn't extract an exact chase-rate cutoff —
# it lives behind an interactive tool the page links rather than states — but
# it does give BB% at 120 PA, the closest *sourced* stat in the same
# swing-decision family (a walk is the outcome of a string of swing/take
# decisions, same as chase%). Used here as a documented proxy, not a claim that
# chase rate stabilizes at exactly 120 PA — replace it if a direct number
# surfaces.
_APPROACH_PA_PRIOR = 120

# Reliability prior for barrel/hard-hit rate, weighted by batted-ball events
# (attempts), not PA — a batted-ball-event is a fraction of a plate appearance,
# so weighting it by PA overstates the sample every metric here actually has.
# Pre-existing engine constant (detect_power_outlier used the literal inline);
# promoted to a name so leads.py's scout() — which mirrors this detector at a
# lower bar — can share it instead of drifting from it, which it had been.
_POWER_ATTEMPTS_PRIOR = 120

# Significance gates.
_TEAM_GATE_PTS = 8  # min |regressed shift| in points of wOBA for a team story
_PLAYER_GATE_PTS = 22  # min |regressed shift| for an individual luck story
_PLAYER_MIN_PA = 150  # min PA before an individual talent claim is allowed
_APPROACH_EXTREME = 12  # percentile distance from the tails (<=12 or >=88)
_POWER_EXTREME = 88  # percentile at/above which a power signal is "elite"

# Manager-case gates. This is a *synthesis* angle, not a signal detector: it fires
# only when the data actively exonerates the manager — the club is at or above the
# Pythagorean record its run margin implies (in-game results aren't being thrown
# away) AND the offense is underperforming its own expected wOBA (the drag is the
# least coachable thing on the field). Needs the game_box run ledger populated.
_MGR_MIN_GAMES = 20  # below this the Pythagorean is too noisy to lean on
_MGR_PYTH_FLOOR = -1.0  # club must be within ~1 win of (or above) its Pythagorean
_MGR_CLOSE_MARGIN = 2  # a "close game" is decided by this many runs or fewer
_STALE_DAYS = 14  # a change lead ends within this many days of the date asked
_PYTH_EXP = 1.83  # exponent for expected win% (rs^e / (rs^e + ra^e))


@dataclass(frozen=True)
class Stat:
    """One asserted number with its provenance — the audit unit.

    Attributes:
        key: Stable identifier (used to bind panels and to audit the SVG).
        value: The number as rendered.
        unit: "woba" | "pts" | "pct" | "mph" | "count" | "record".
        label: Human label.
        n: Sample size behind the number (PA, BBE, games). 0 if not applicable.
        source: Where it came from.
    """

    key: str
    value: float
    unit: str
    label: str
    n: int = 0
    source: str = "Baseball Savant"
    shown: bool = True  # whether this number is rendered on the card (audited if so)


@dataclass(frozen=True)
class PanelSpec:
    """A declarative request for one visual module; the renderer switches on kind."""

    kind: str  # "dumbbell" | "gauge" | "sparkline" | "contact" | "ladder" | "pctbars"
    data: dict[str, object]


@dataclass(frozen=True)
class StoryAngle:
    """A ranked, defensible candidate story."""

    key: str
    subject: str
    title: str  # short display title, e.g. "HIT INTO HARD LUCK"
    headline: str
    thesis: str
    direction: str  # "up" | "down" | "flat"
    effect: float  # raw effect size, detector-native units
    reliability: float  # 0..1, sample sufficiency
    interest: float  # 0..1 from detect.interest; discover() sets it from the evidence below
    confidence: str  # "high" | "moderate" | "low"
    as_of: date
    panels: list[PanelSpec] = field(default_factory=list)
    stats: list[Stat] = field(default_factory=list)
    caveats: list[str] = field(default_factory=list)
    source: str = "Baseball Savant · MLB Stats API"
    headshot: str | None = None  # optional player headshot as a data: URI
    subject_id: int | None = None  # MLBAM id of the subject player, for reconciliation
    rank_note: str = ""  # why it ranked where it did (surprise / novelty basis)
    # What the detector observed, for detect.interest to judge. Detectors report
    # these and never a score: ten hand weights in ten native units is how the
    # angle ranking became impossible to compare with the candidate board.
    tail: float | None = None  # P(result at least this extreme); None = a framing, no rarity
    searched: int = 1  # subjects examined to find this one
    shape: dict[str, float] = field(default_factory=dict)  # tension/stakes keys
    # Claim kinds this angle's own test licenses (tweets.claims.LICENSES). Empty means none.
    supports: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def reliability(n: int, k: int = REGRESSION_PA_PRIOR) -> float:
    """Weight on the observation vs. the league prior: ``n / (n + k)``."""
    return n / (n + k) if n > 0 else 0.0


def confidence_tier(r: float) -> str:
    """Map a reliability to a confidence label."""
    if r >= 0.70:
        return "high"
    if r >= 0.45:
        return "moderate"
    return "low"


def regress(observed: float, n: int, prior: float, k: int = REGRESSION_PA_PRIOR) -> float:
    """Regress an observed rate toward a prior using the 220-PA break-even."""
    return (n * observed + k * prior) / (n + k)


def _short(name: str | None, fallback: str = "") -> str:
    if not name:
        return fallback
    return name.split(",", 1)[0].strip()


def _full(name: str | None, fallback: str = "") -> str:
    if not name:
        return fallback
    if ", " in name:
        last, first = name.split(", ", 1)
        return f"{first} {last}"
    return name


def _pts(woba_delta: float) -> int:
    return round(woba_delta * 1000)


# Maps an angle's lead Stat key to a glossary slug, so the card can spell out its
# headline jargon for a casual fan (accessibility, enforced for every angle).
#
# This is not decorative metadata: lead_gloss() returning None doesn't just omit
# a caption line. caption.first_reply() is gated entirely on it — no match means
# no first-reply tweet at all, which is where the account's methodology link and
# accessibility gloss live (see project_xfriars_engagement_captions memory: post
# = hook, first reply = gloss + link). Half the detector families had no entry
# here and were silently posting with no first reply.
#
# approach_outlier/power_outlier/league_control are covered below, reusing
# existing GLOSSARY terms — chase_pct and the barrel and hard-hit keys are percentile ranks,
# but explain() is always called value=None (definition only, see lead_gloss),
# so there is no unit mismatch in passing a percentile-sourced key through a
# rate-scaled term: only the plain-language sentence is used, never a numeric
# tier comparison against it. lc_residual reuses "obp" the same way
# chg_recent/chg_prior already do — the stat is a delta *of* OBP, and the jargon
# needing translation is what OBP means, which holds regardless of whether the
# number shown is a level or a swing.
#
# manager_case/manager_history remain uncovered — Pythagorean win expectation
# has no GLOSSARY term yet, and inventing one is new VOICE-governed prose, not
# a wiring fix. Left explicitly open rather than forced.
_STAT_GLOSS_SLUG = {
    "p_woba": "woba",
    "p_xwoba": "xwoba",
    "p_true": "xwoba",
    "team_woba": "woba",
    "team_xwoba": "xwoba",
    "true_talent": "xwoba",
    "pit_era": "era",
    "pit_fip": "fip",
    "cc_recent": "xwobacon",
    "cc_prior": "xwobacon",
    "chg_recent": "obp",
    "chg_prior": "obp",
    "chase_pct": "chase_pct",
    "barrel_percentile": "barrel_pct",
    "hard_hit_percentile": "hard_hit_pct",
    "lc_residual": "obp",
}


def lead_gloss(angle: StoryAngle) -> str | None:
    """A plain-language definition of the card's lead jargon stat, for a casual fan.

    Returns the glossary gloss for the first stat the card asserts that has one, or
    ``None`` when nothing on the card needs translating.
    """
    from padres_analytics.glossary import explain

    for st in angle.stats:
        slug = _STAT_GLOSS_SLUG.get(st.key)
        if slug:
            return explain(slug)
    return None


@dataclass(frozen=True)
class _Ctx:
    """Shared inputs handed to every detector (computed once)."""

    conn: duckdb.DuckDBPyConnection
    season: int
    as_of: date
    ids: list[int]
    league_woba: float
    league_xwoba: float
    league_ev: float
    park: ParkFactor | None
    """The Padres' own home-park factor, or None when ``game_schedule`` holds no
    scored games for the season. Every subject in this file is a Padre, so one
    factor covers every detector — unlike the scan path, which ranks players
    across the whole league and needs a factor per team.

    Used only to *disclose* how much of a raw luck gap is park, not to silently
    recompute the gap — see ``park_share_caveat`` for why."""
    gap_sd_pts: float = 0.0
    """League spread of wOBA minus xwOBA, in points, among 100+ PA hitters. The
    yardstick a luck gap is measured against; 0.0 when it cannot be computed."""


def _context(conn: duckdb.DuckDBPyConnection, season: int, as_of: date) -> _Ctx | None:
    ids = available_roster_ids(conn, season)
    if not ids:
        return None
    lg = conn.execute(
        """
        SELECT SUM(woba * pa) / SUM(pa), SUM(est_woba * pa) / SUM(pa)
        FROM statcast_batting_expected WHERE pa >= 50 AND year = ?
        """,
        [season],
    ).fetchone()
    if lg is None or lg[0] is None:
        return None
    ev_row = conn.execute(
        "SELECT AVG(avg_hit_speed) FROM statcast_batter_exitvelo_barrels "
        "WHERE attempts >= 50 AND year = ?",
        [season],
    ).fetchone()
    league_ev = float(ev_row[0]) if ev_row and ev_row[0] else 88.5
    park = compute_park_factors(conn, season).get(PADRES_TEAM_ID)
    sd_row = conn.execute(
        "SELECT STDDEV_POP(woba - est_woba) * 1000 FROM statcast_batting_expected "
        "WHERE pa >= 100 AND year = ?",
        [season],
    ).fetchone()
    gap_sd = float(sd_row[0]) if sd_row and sd_row[0] else 0.0
    return _Ctx(conn, season, as_of, ids, float(lg[0]), float(lg[1]), league_ev, park, gap_sd)


def _newest_game(ctx: _Ctx) -> date | None:
    """The last regular-season game day on file for the season, across the game-level tables."""
    days = []
    for table in ("player_game_batting", "statcast_batter_pitches", "statcast_batted_balls"):
        where = "" if table == "player_game_batting" else " AND game_type = 'R'"
        try:
            row = ctx.conn.execute(
                f"SELECT max(game_date) FROM {table} WHERE season = ?{where}", [ctx.season]
            ).fetchone()
        except duckdb.CatalogException:
            continue
        if row and row[0]:
            days.append(row[0])
    return max(days, default=None)


def _z_tail(effect: float, sd: float) -> float | None:
    """One-sided normal tail for an effect against a reference spread.

    Returns None when there is no spread to measure against, so the claim is
    reported as unmeasured instead of as maximally rare.
    """
    if sd <= 0:
        return None
    return 0.5 * math.erfc(abs(effect) / sd / math.sqrt(2))


# --------------------------------------------------------------------------- #
# detectors  (each: _Ctx -> StoryAngle | None)
# --------------------------------------------------------------------------- #
def detect_team_luck(ctx: _Ctx) -> StoryAngle | None:
    """Team offense out- or under-performing its expected wOBA (direction-aware)."""
    ph = ",".join("?" * len(ctx.ids))
    team = ctx.conn.execute(
        f"""
        SELECT SUM(woba * pa) / SUM(pa), SUM(est_woba * pa) / SUM(pa), SUM(pa)
        FROM statcast_batting_expected
        WHERE player_id IN ({ph}) AND pa >= 50 AND year = ?
        """,
        [*ctx.ids, ctx.season],
    ).fetchone()
    if team is None or team[0] is None:
        return None
    woba, xwoba, pa = float(team[0]), float(team[1]), int(team[2])

    rows = ctx.conn.execute(
        f"""
        SELECT player_name, pa, woba, est_woba FROM statcast_batting_expected
        WHERE player_id IN ({ph}) AND pa >= 100 AND year = ? ORDER BY est_woba DESC
        """,
        [*ctx.ids, ctx.season],
    ).fetchall()
    if not rows:
        return None
    dumb = [(_short(n), float(w), float(x)) for n, p, w, x in rows]
    owed_num = sum(regress(float(x), int(p), ctx.league_xwoba) * int(p) for _, p, _, x in rows)
    owed_den = sum(int(p) for _, p, _, _ in rows)
    true_talent = owed_num / owed_den
    owed = _pts(true_talent - woba)
    if abs(owed) < _TEAM_GATE_PTS:
        return None

    # xwOBA is a batted-ball-quality estimate (exit velo/launch angle scored
    # against a league-wide outcome model) that has no notion of which park the
    # ball landed in, so true_talent is already close to park-neutral. The
    # observed woba is not — Petco suppresses it — so the gap this owed number
    # reports is partly a permanent park tax, not partly luck. Quantified and
    # disclosed rather than silently subtracted out of `owed` itself: see
    # `park_share_caveat`'s docstring for why the headline number stays raw.
    park_share = owed - _pts(true_talent - neutralize(woba, ctx.park)) if ctx.park else 0

    r = reliability(pa)
    up = owed > 0  # owed a bounce up
    headline = (
        f"The Padres bats have been {abs(owed)} points of wOBA unlucky, not bad."
        if up
        else f"The Padres are {abs(owed)} points of wOBA ahead of their expected output."
    )
    thesis = (
        f"A .{round(woba * 1000):03d} wOBA against a .{round(xwoba * 1000):03d} "
        "expected mark — the batted-ball quality says better days are coming."
        if up
        else "Results have outrun the contact quality. Some cooling is the honest forecast."
    )
    daily = _daily_avg(ctx)
    stats = [
        Stat("team_woba", round(woba, 3), "woba", "team wOBA", pa, "Baseball Savant"),
        Stat("team_xwoba", round(xwoba, 3), "woba", "team xwOBA", pa, "Baseball Savant"),
        Stat("true_talent", round(true_talent, 3), "woba", "regressed true talent", pa),
        Stat("league_xwoba", round(ctx.league_xwoba, 3), "woba", "league xwOBA", 0),
        Stat("owed", owed, "pts", "points of wOBA owed", pa),
    ]
    park_caveat = park_share_caveat(owed, park_share, "pts", ctx.park) if ctx.park else None
    if park_caveat is not None:
        stats.append(
            Stat(
                "park_share",
                round(park_share),
                "pts",
                "of owed attributable to park",
                0,
                shown=False,
            )
        )
    panels = [
        PanelSpec("dumbbell", {"rows": dumb, "league_xwoba": ctx.league_xwoba}),
        PanelSpec("gauge", {"woba": woba, "xwoba": xwoba, "pa": pa, "owed": owed}),
        PanelSpec("sparkline", {"values": daily[0], "span": daily[1]}),
        PanelSpec("contact", {"rows": _team_contact(ctx), "league_ev": ctx.league_ev}),
        PanelSpec(
            "ladder",
            {"actual": woba, "true_talent": true_talent, "league": ctx.league_xwoba, "owed": owed},
        ),
    ]
    return StoryAngle(
        key="team_luck",
        subject="Padres offense",
        title="DUE FOR A BOUNCE" if up else "OUTRUNNING THE BAT",
        headline=headline,
        thesis=thesis,
        direction="up" if up else "down",
        effect=abs(owed),
        reliability=r,
        interest=0.0,
        # A lineup mean varies less than one hitter, by root-n.
        tail=_z_tail(abs(owed) * r, ctx.gap_sd_pts / math.sqrt(len(rows))),
        shape={"gap_woba": float(owed)},
        confidence=confidence_tier(r),
        as_of=ctx.as_of,
        panels=panels,
        stats=stats,
        caveats=[
            f"{ctx.season} season, {pa:,} PA through {ctx.as_of}",
            *([park_caveat] if park_caveat else []),
        ],
    )


def _pythagorean(rs: int, ra: int, exp: float = _PYTH_EXP) -> float:
    """Expected win% from runs scored/allowed (returns 0.5 when no runs yet)."""
    if rs <= 0 and ra <= 0:
        return 0.5
    return rs**exp / (rs**exp + ra**exp)


def _game_ledger(ctx: _Ctx) -> tuple[int, int, int, int, int, int] | None:
    """Walk game_box for the Padres' run ledger.

    Returns ``(wins, losses, runs_for, runs_against, close_w, close_l)`` over
    completed games, or ``None`` when fewer than the minimum games have a score.
    """
    rows = ctx.conn.execute(
        "SELECT home_team_id, away_team_id, home_score, away_score FROM game_box "
        "WHERE home_score IS NOT NULL AND away_score IS NOT NULL"
    ).fetchall()
    w = loss = rf = ra = close_w = close_l = 0
    for home, away, hs, as_ in rows:
        if PADRES_TEAM_ID not in (home, away):
            continue
        pf, pa = (hs, as_) if home == PADRES_TEAM_ID else (as_, hs)
        rf += pf
        ra += pa
        won = pf > pa
        if won:
            w += 1
        else:
            loss += 1
        if abs(pf - pa) <= _MGR_CLOSE_MARGIN:
            close_w, close_l = (close_w + 1, close_l) if won else (close_w, close_l + 1)
    if w + loss < _MGR_MIN_GAMES:
        return None
    return w, loss, rf, ra, close_w, close_l


def _staff_line(ctx: _Ctx) -> str:
    """A short evidence string for the staff the manager runs (real, from source).

    The two highest-inning arms plus the saves leader — last names with ERA, the
    closer tagged with saves. Empty when no pitching rows exist.
    """
    ph = ",".join("?" * len(ctx.ids))
    rows = ctx.conn.execute(
        f"""
        SELECT player_name, era, saves, CAST(ip AS DOUBLE) ip_n
        FROM player_season_pitching
        WHERE player_id IN ({ph}) AND season = ? AND era IS NOT NULL AND team_id = ?
        ORDER BY ip_n DESC
        """,
        [*ctx.ids, ctx.season, PADRES_TEAM_ID],
    ).fetchall()
    if not rows:
        return ""
    picks = list(rows[:2])
    closer = max(rows, key=lambda r: int(r[2] or 0))
    if int(closer[2] or 0) > 0 and closer not in picks:
        picks.append(closer)
    parts = []
    for name, era, saves, _ in picks:
        tag = f"{_short(name)} {float(era):.2f}"
        if int(saves or 0) > 0:
            tag += f" ({int(saves)} SV)"
        parts.append(tag)
    return ", ".join(parts)


def detect_manager_case(ctx: _Ctx) -> StoryAngle | None:
    """The data-grounded case that the club's record is not the manager's fault.

    Fires only when the evidence exonerates: the team is at or above the
    Pythagorean record its run margin implies (close games and bullpen leverage —
    the manager's levers — are not being squandered) *and* the offense is
    underperforming its own expected wOBA (the drag is variance/regression, the
    least manager-dependent variable on the field). Returns ``None`` otherwise, so
    the engine never manufactures an exoneration the numbers don't support.
    """
    ledger = _game_ledger(ctx)
    if ledger is None:
        return None
    wins, losses, rf, ra, close_w, close_l = ledger
    games = wins + losses
    pyth = _pythagorean(rf, ra)
    pyth_wins = pyth * games
    pyth_delta = wins - pyth_wins  # >0 == winning more than the run margin predicts
    ra_per_g = ra / games

    ph = ",".join("?" * len(ctx.ids))
    team = ctx.conn.execute(
        f"""
        SELECT SUM(woba * pa) / SUM(pa), SUM(est_woba * pa) / SUM(pa), SUM(pa)
        FROM statcast_batting_expected
        WHERE player_id IN ({ph}) AND pa >= 50 AND year = ?
        """,
        [*ctx.ids, ctx.season],
    ).fetchone()
    if team is None or team[0] is None:
        return None
    woba, xwoba, pa = float(team[0]), float(team[1]), int(team[2])
    prows = ctx.conn.execute(
        f"SELECT pa, est_woba FROM statcast_batting_expected "
        f"WHERE player_id IN ({ph}) AND pa >= 50 AND year = ?",
        [*ctx.ids, ctx.season],
    ).fetchall()
    true_talent = sum(regress(float(x), int(p), ctx.league_xwoba) * int(p) for p, x in prows) / sum(
        int(p) for p, _ in prows
    )
    owed = _pts(true_talent - woba)

    # Exoneration gate: not throwing games away, and the bats are the drag.
    if pyth_delta < _MGR_PYTH_FLOOR or owed < _TEAM_GATE_PTS:
        return None

    r = reliability(pa)
    staff = _staff_line(ctx)
    charges = [
        (
            "Wins fewer games than the roster earns?",
            f"{wins}-{losses} — that's {pyth_delta:+.1f} wins "
            f"vs the {pyth_wins:.1f} its run margin predicts.",
        ),
        (
            "Loses the close ones?",
            f"{close_w}-{close_l} in games decided by {_MGR_CLOSE_MARGIN} runs or fewer.",
        ),
        (
            "Mismanages the pitching staff?",
            f"{ra_per_g:.2f} runs allowed per game. {staff}."
            if staff
            else f"{ra_per_g:.2f} runs allowed per game.",
        ),
    ]
    stats = [
        Stat("mgr_wins", wins, "count", "wins", games, "MLB Stats API"),
        Stat("mgr_losses", losses, "count", "losses", games, "MLB Stats API"),
        Stat("mgr_pyth", round(pyth_wins, 1), "count", "Pythagorean wins", games),
        Stat("mgr_pyth_delta", round(pyth_delta, 1), "count", "wins above Pythagorean", games),
        Stat("mgr_close_w", close_w, "count", "close-game wins", games, shown=False),
        Stat("mgr_close_l", close_l, "count", "close-game losses", games, shown=False),
        Stat("mgr_ra", round(ra_per_g, 2), "count", "runs allowed per game", games),
        Stat("team_woba", round(woba, 3), "woba", "team wOBA", pa, "Baseball Savant"),
        Stat("team_xwoba", round(xwoba, 3), "woba", "team xwOBA", pa, "Baseball Savant"),
        Stat("owed", owed, "pts", "points of wOBA owed", pa),
    ]
    panels = [
        PanelSpec(
            "verdict",
            {
                "charges": charges,
                "gauge": {"actual": wins, "expected": round(pyth_wins, 1)},
                "problem": (
                    f"The lineup is hitting .{round(woba * 1000):03d} wOBA against a "
                    f".{round(xwoba * 1000):03d} expected — {owed} points of bad luck owed back. "
                    "A manager doesn't make hard contact start falling in."
                ),
            },
        )
    ]
    return StoryAngle(
        key="manager_case",
        subject="Craig Stammen",
        title="IT'S NOT ON STAMMEN",
        headline=(
            "Every charge a manager answers for comes back not guilty — the bats are the story."
        ),
        thesis=(
            "The club is winning more than its run margin predicts and holding the close "
            "games; the offense underperforming its own contact is what's left."
        ),
        direction="up",
        effect=float(owed),
        reliability=r,
        interest=0.0,  # a framing of team_luck's evidence, not a second rarity claim
        confidence=confidence_tier(r),
        as_of=ctx.as_of,
        panels=panels,
        stats=stats,
        caveats=[
            f"{games} games through {ctx.as_of}; Pythagorean exponent {_PYTH_EXP}",
            f"{pa:,} PA of expected-stats coverage; staff lines from season totals",
        ],
    )


def detect_manager_history(ctx: _Ctx) -> StoryAngle | None:
    """Where the rookie skipper's first-year pace ranks among comparable rookies.

    Places the Padres' live record (from ``game_box``) inside a cited cohort of
    rookie managers who inherited a prior-year playoff team. The historical rows
    are static and citation-backed (see :mod:`manager_history`); only the Padres'
    own line moves, and it is reconciled against the game ledger. Needs the run
    ledger populated, like :func:`detect_manager_case`.
    """
    from padres_analytics.detect.manager_history import (
        COHORT,
        PADRES_PRIOR_LOSSES,
        PADRES_PRIOR_WINS,
        SOURCE,
    )

    ledger = _game_ledger(ctx)
    if ledger is None:
        return None
    wins, losses = ledger[0], ledger[1]
    games = wins + losses
    pct = wins / games
    pace = round(pct * 162)
    prior_pct = PADRES_PRIOR_WINS / (PADRES_PRIOR_WINS + PADRES_PRIOR_LOSSES)

    def _row(mgr, yr, team, w, lo, pw, pl, note, subject):
        wp = w / (w + lo)
        pp = pw / (pw + pl)
        return {
            "manager": mgr,
            "year": yr,
            "team": team,
            "wins": w,
            "losses": lo,
            "win_pct": round(wp, 3),
            "prior_pct": round(pp, 3),
            "delta": _pts(wp - pp),  # points of win% gained/dropped from what he was handed
            "note": note,
            "subject": subject,
        }

    rows = [
        _row(
            s.manager, s.year, s.team, s.wins, s.losses, s.prior_wins, s.prior_losses, s.note, False
        )
        for s in COHORT
    ]
    rows.append(
        _row(
            "Craig Stammen",
            ctx.season,
            "SD",
            wins,
            losses,
            PADRES_PRIOR_WINS,
            PADRES_PRIOR_LOSSES,
            f"through {ctx.as_of:%b} · on pace ~{pace}",
            True,
        )
    )
    rows.sort(key=lambda r: r["delta"])  # biggest drop first
    pad_delta = next(r["delta"] for r in rows if r["subject"])
    fell_further = sum(1 for r in rows if r["delta"] < pad_delta)

    if fell_further == 0:
        title = "NO ROOKIE FELL FURTHER"
    elif fell_further == 1:
        title = "ONLY ONE FELL FURTHER"
    else:
        title = "IT'S HAPPENED BEFORE"

    stats = [
        Stat("mgr_wins", wins, "count", "Padres wins", games, "MLB Stats API"),
        Stat("mgr_losses", losses, "count", "Padres losses", games, "MLB Stats API"),
        Stat("mgr_winpct", round(pct, 3), "woba", "Padres winning %", games, "MLB Stats API"),
        Stat("mgr_drop", abs(pad_delta), "pts", "win% dropped from 2025", games),
    ]
    return StoryAngle(
        key="manager_history",
        subject="Craig Stammen",
        title=title,
        headline=(
            "Every rookie manager handed a playoff team since 2012 — and what he did "
            "with it. Stammen's slide has one bigger precedent, and it ended in a ring."
        ),
        thesis=(
            f"Stammen was handed a 90-win team and is {wins}-{losses} "
            f"(.{round(pct * 1000):03d}) — a {abs(pad_delta)}-point drop. The dots: every "
            "rookie since 2012 who inherited a winner, what they got and what they did."
        ),
        direction="up",
        effect=float(abs(pad_delta)),
        reliability=reliability(games, k=40),  # games-based; the cohort itself is fixed
        interest=0.0,  # a historical framing; forceable, carries no rarity of its own
        confidence=confidence_tier(reliability(games, k=40)),
        as_of=ctx.as_of,
        source=f"{SOURCE} · MLB Stats API",
        panels=[PanelSpec("history_ranking", {"rows": rows, "prior_pct": round(prior_pct, 3)})],
        stats=stats,
        caveats=[
            "every rookie manager who inherited a prior-year playoff team, 2012-2026",
            f"Padres {wins}-{losses} through {ctx.as_of}; handed a 90-72 team in 2025",
        ],
    )


def detect_player_luck(ctx: _Ctx) -> StoryAngle | None:
    """The single biggest individual over/under-performer vs. expected wOBA."""
    ph = ",".join("?" * len(ctx.ids))
    rows = ctx.conn.execute(
        f"""
        SELECT player_id, player_name, pa, woba, est_woba
        FROM statcast_batting_expected
        WHERE player_id IN ({ph}) AND pa >= {_PLAYER_MIN_PA} AND year = ?
        """,
        [*ctx.ids, ctx.season],
    ).fetchall()
    best: tuple[float, tuple] | None = None
    for pid, name, pa, woba, xwoba in rows:
        true = regress(float(xwoba), int(pa), ctx.league_xwoba)
        owed = _pts(true - float(woba))
        score = abs(owed) * reliability(int(pa))
        if abs(owed) >= _PLAYER_GATE_PTS and (best is None or score > best[0]):
            best = (score, (pid, name, int(pa), float(woba), float(xwoba), true, owed))
    if best is None:
        return None

    _, (pid, name, pa, woba, xwoba, true, owed) = best
    r = reliability(pa)
    up = owed > 0
    full = _full(name)
    headline = (
        f"{abs(owed)} points of wOBA separate {full}'s results from his contact."
        if up
        else f"{full} is outproducing his contact by {abs(owed)} points of wOBA."
    )
    thesis = (
        f"The underlying contact points to a better hitter than the .{round(woba * 1000):03d} "
        "line. Regression should be kind."
        if up
        else "He's beating his expected output. Variance is doing some of the work."
    )
    bars = _player_percentiles(ctx, pid)
    stats = [
        Stat("p_woba", round(woba, 3), "woba", f"{full} wOBA", pa, "Baseball Savant"),
        Stat("p_xwoba", round(xwoba, 3), "woba", f"{full} xwOBA", pa, shown=False),
        Stat("p_true", round(true, 3), "woba", "regressed true talent", pa),
        Stat("p_owed", owed, "pts", "points owed", pa),
    ]
    # See detect_team_luck for why this discloses rather than silently
    # recomputes owed: xwoba (hence true) is already close to park-neutral,
    # woba is not, and the raw owed number stays on the card unchanged.
    park_share = owed - _pts(true - neutralize(woba, ctx.park)) if ctx.park else 0
    park_caveat = park_share_caveat(owed, park_share, "pts", ctx.park) if ctx.park else None
    if park_caveat is not None:
        stats.append(
            Stat(
                "park_share",
                round(park_share),
                "pts",
                "of owed attributable to park",
                0,
                shown=False,
            )
        )
    panels = [
        PanelSpec(
            "ladder",
            {
                "actual": woba,
                "true_talent": true,
                "league": ctx.league_xwoba,
                "owed": owed,
                "subject": full,
            },
        ),
        PanelSpec("pctbars", {"rows": bars, "subject": full}),
    ]
    return StoryAngle(
        key="player_luck",
        subject=full,
        title="BETTER THAN THE LINE" if up else "AHEAD OF THE CONTACT",
        headline=headline,
        thesis=thesis,
        direction="up" if up else "down",
        effect=abs(owed),
        reliability=r,
        interest=0.0,
        tail=_z_tail(abs(owed) * r, ctx.gap_sd_pts),
        searched=len(rows),
        shape={"gap_woba": float(owed)},
        confidence=confidence_tier(r),
        as_of=ctx.as_of,
        subject_id=pid,
        panels=panels,
        stats=stats,
        caveats=[
            f"{pa} PA — {confidence_tier(r)} confidence" if r < 0.7 else f"{pa} PA",
            *([park_caveat] if park_caveat else []),
        ],
    )


def detect_approach_outlier(ctx: _Ctx) -> StoryAngle | None:
    """A real (not luck) approach signal: an extreme chase or whiff percentile.

    Unlike the luck angles, this is a *skill* read — a hole or a strength that
    persists. Gated to the tails and to an adequate PA sample.
    """
    ph = ",".join("?" * len(ctx.ids))
    rows = ctx.conn.execute(
        f"""
        SELECT r.player_id, r.player_name, r.chase_percent, r.whiff_percent, e.pa
        FROM statcast_batter_percentile_ranks r
        JOIN statcast_batting_expected e
          ON r.player_id = e.player_id AND r.year = e.year
        WHERE r.player_id IN ({ph}) AND r.year = ? AND e.pa >= {_PLAYER_MIN_PA}
          AND r.chase_percent IS NOT NULL
        """,
        [*ctx.ids, ctx.season],
    ).fetchall()
    best: tuple[float, tuple] | None = None
    for pid, name, chase, whiff, pa in rows:
        # Savant percentile: high = good (low chase). Distance from 50 = extremity.
        dist = abs(50 - float(chase))
        whiff_v = float(whiff) if whiff is not None else 0.0
        if dist >= (50 - _APPROACH_EXTREME) and (best is None or dist > best[0]):
            best = (dist, (pid, name, float(chase), whiff_v, int(pa)))
    if best is None:
        return None

    _, (pid, name, chase, whiff, pa) = best
    full = _full(name)
    weak = chase <= 50  # low percentile = chases a lot = a hole
    r = reliability(pa, k=_APPROACH_PA_PRIOR)
    headline = (
        f"{full} is chasing at a {int(chase)}th-percentile rate."
        if weak
        else f"{full} runs a {int(chase)}th-percentile chase rate."
    )
    thesis = (
        "He goes after more pitches off the plate than most hitters do."
        if weak
        else "Elite plate discipline — a repeatable strength to build the lineup around."
    )
    bars = _player_percentiles(ctx, pid)
    stats = [
        Stat("chase_pct", round(chase), "pct", f"{full} chase percentile", pa, "Baseball Savant"),
        Stat("whiff_pct", round(whiff), "pct", f"{full} whiff pct", pa, shown=False),
    ]
    return StoryAngle(
        key="approach_outlier",
        subject=full,
        title="A REAL HOLE" if weak else "CONTROLS THE ZONE",
        headline=headline,
        thesis=thesis,
        direction="down" if weak else "up",
        effect=abs(50 - chase),
        reliability=r,
        # percentile-distance scaled to ~points so it competes with luck angles
        interest=0.0,
        # Percentile shrunk toward the median by sample reliability.
        tail=(50 - abs(50 - chase) * r) / 100,
        searched=len(rows),
        confidence=confidence_tier(r),
        as_of=ctx.as_of,
        subject_id=pid,
        panels=[PanelSpec("pctbars", {"rows": bars, "subject": full})],
        stats=stats,
        caveats=[f"{pa} PA, {ctx.season}"],
    )


def detect_power_outlier(ctx: _Ctx) -> StoryAngle | None:
    """An elite individual contact-quality signal — top-percentile barrels/hard-hit."""
    ph = ",".join("?" * len(ctx.ids))
    row = ctx.conn.execute(
        f"""
        SELECT r.player_id, r.player_name, r.brl_percent, r.hard_hit_percent, e.attempts
        FROM statcast_batter_percentile_ranks r
        JOIN statcast_batter_exitvelo_barrels e
          ON r.player_id = e.player_id AND r.year = e.year
        WHERE r.player_id IN ({ph}) AND r.year = ? AND e.attempts >= 100
          AND r.brl_percent IS NOT NULL
        ORDER BY r.brl_percent DESC LIMIT 1
        """,
        [*ctx.ids, ctx.season],
    ).fetchone()
    if row is None:
        return None
    pid, name, brl_rank, hh_rank, bbe = row
    if float(brl_rank) < _POWER_EXTREME:
        return None  # only an *elite* signal is a story
    full = _full(name)
    r = reliability(int(bbe), k=_POWER_ATTEMPTS_PRIOR)
    bars = _player_percentiles(ctx, pid)
    stats = [
        Stat(
            "barrel_percentile",
            round(float(brl_rank)),
            "pct",
            f"{full} barrel percentile",
            int(bbe),
        ),
        Stat(
            "hard_hit_percentile",
            round(float(hh_rank)),
            "pct",
            f"{full} hard-hit percentile",
            int(bbe),
        ),
    ]
    return StoryAngle(
        key="power_outlier",
        subject=full,
        title="ELITE CONTACT",
        headline=f"{full}'s barrel rate sits in the {round(float(brl_rank))}th percentile.",
        thesis=(
            f"Top-shelf batted-ball quality on {int(bbe)} balls — a skill that should sustain."
        ),
        direction="up",
        effect=float(brl_rank),
        reliability=r,
        interest=0.0,
        tail=(50 - (float(brl_rank) - 50) * r) / 100,
        searched=len(ctx.ids),
        confidence=confidence_tier(r),
        as_of=ctx.as_of,
        subject_id=int(pid),
        panels=[PanelSpec("pctbars", {"rows": bars, "subject": full})],
        stats=stats,
        caveats=[f"{int(bbe)} batted balls, {ctx.season}"],
    )


# What each measure is called on a card, whether more of it is good for the hitter, and
# how its change reads: on-base in points of OBP, walk and strikeout rate in percentage points.
_CHANGE_COPY = {
    "on_base": ("ON-BASE", "on-base", 1, 1000, "points", "OBP"),
    "walks": ("WALKS", "walk rate", 1, 100, "percentage points", "walk rate"),
    "strikeouts": ("STRIKEOUTS", "strikeout rate", -1, 100, "percentage points", "strikeout rate"),
}


def _roster_plate_shifts(ctx: _Ctx) -> list[tuple[int, str, Shift]]:
    """Every current hitter's strongest shift on a plate-appearance measure, strongest first."""
    out = []
    for pid, name in zip(ctx.ids, _names(ctx), strict=False):
        shifts = plate_shifts(ctx.conn, pid, ctx.season, ctx.as_of)
        if shifts:
            out.append((pid, name, max(shifts, key=lambda s: s.margin)))
    return sorted(out, key=lambda t: -t[2].margin)


def _current(ctx: _Ctx, shift: Shift) -> bool:
    """A lead describes now: his last game in it is within two weeks of the date asked."""
    return (ctx.as_of - shift.recent_to).days <= _STALE_DAYS


def _windows(s: Shift) -> tuple[tuple[float, int], tuple[float, int], list[float], tuple[str, str]]:
    span = (str(s.recent_from), str(s.recent_to))
    return (s.before * s.before_n, s.before_n), (s.recent * s.recent_n, s.recent_n), s.series, span


def _change_windows(
    ctx: _Ctx, pid: int
) -> tuple[tuple[float, int], tuple[float, int], list[float], tuple[str, str]] | None:
    """The change card's two stretches for one hitter, re-derived for games through ``as_of``.

    Returns ``((sum_before, pa_before), (sum_recent, pa_recent), rolling_rates,
    (first_recent_date, last_date))`` for his strongest measure, or None without two
    long enough stretches.
    """
    shifts = plate_shifts(ctx.conn, pid, ctx.season, ctx.as_of)
    return _windows(max(shifts, key=lambda s: s.margin)) if shifts else None


def _schedule_note(ctx: _Ctx, shift: Shift) -> str:
    """How the opponents differed between the two stretches, or that nobody checked."""
    rows = ctx.conn.execute(
        """
        WITH g AS (
          SELECT game_date, home_team_id, away_team_id, home_score, away_score FROM game_schedule
          WHERE season = ? AND game_type = 'R' AND game_date <= ? AND home_score IS NOT NULL),
        allowed AS (
          SELECT team, avg(ra) AS ra FROM (
            SELECT home_team_id AS team, away_score AS ra FROM g
            UNION ALL SELECT away_team_id, home_score FROM g) GROUP BY team)
        SELECT g.game_date >= ?, avg(ra), avg((g.home_team_id = ?)::INT), count(*)
        FROM g JOIN allowed ON team = CASE WHEN g.home_team_id = ? THEN g.away_team_id
          ELSE g.home_team_id END
        WHERE ? IN (g.home_team_id, g.away_team_id) GROUP BY 1
        """,
        [ctx.season, ctx.as_of, shift.recent_from, *[PADRES_TEAM_ID] * 3],
    ).fetchall()
    side = {bool(k): (float(ra), float(home), int(n)) for k, ra, home, n in rows}
    if len(side) < 2:
        return "Opposing pitchers and parks were not checked"
    (ra1, h1, _), (ra0, h0, _) = side[True], side[False]
    return (
        f"Opponents since {shift.recent_from} allowed {ra1:.1f} runs a game on the season, against "
        f"{ra0:.1f} before; home games were {h1:.0%} against {h0:.0%}. Neither is adjusted for"
    )


_LAST_SEASON_LIMITS = (
    "Last season helped set what was normal for him; the gap is this season's. A major leaguer "
    "well up on last season is named by mistake more often than others, so check that first"
)


_CLUB_LIMITS = (
    "What his teammates' on-base did over the same games was weighed first, so a move the whole "
    "lineup made should not count as his. It still can: in simulated seasons where every hitter "
    "rose together, one was named about one time in seven. The gap printed is his own, with "
    "nothing taken off"
)


def _change_caveats(ctx: _Ctx, s: Shift, scale: int, unit: str) -> list[str]:
    size, half = abs(s.recent - s.before) * scale, s.half * scale
    places = 0 if scale == 1000 else 1
    return [
        f"{s.recent_n} recent against {s.before_n} earlier; recent through {s.recent_to}",
        f"Allowing for every hitter, measure and date looked at, the change could be as small as "
        f"{max(size - half, 0):.{places}f} {unit}. Shuffled seasons show a gap this large "
        f"{'under 2' if s.margin > MEASURED_TO else round(s.p_season * 100)}% of the time",
        "The stretch was picked because it stands out, so expect part of the gap to fade",
        _schedule_note(ctx, s),
        *([_CLUB_LIMITS] * (s.measure == "on_base")),
        *([_LAST_SEASON_LIMITS] * s.known),
    ]


def detect_change(ctx: _Ctx) -> StoryAngle | None:
    """The hitter whose on-base, walk or strikeout rate changed during the season.

    His most recent stretch is compared with all his earlier games, at whatever split
    stands out most. :mod:`detect.season_change` holds the bar, which already pays for
    trying every split, hitter, measure and day.
    """
    leads = [t for t in _roster_plate_shifts(ctx) if t[2].cleared and _current(ctx, t[2])]
    if not leads:
        return None
    pid, name, s = leads[0]
    title, noun, good, scale, unit, label = _CHANGE_COPY[s.measure]
    rose, full = s.z > 0, _full(name)
    size = round(abs(s.recent - s.before) * scale, None if scale == 1000 else 1)
    r = reliability(min(s.before_n, s.recent_n))
    word = "up" if rose else "down"
    n = s.before_n + s.recent_n
    # The on-base change keeps its own key: the reconciler reads it in thousandths.
    key = "chg_delta" if s.measure == "on_base" else "chg_rate_delta"
    return StoryAngle(
        key="change",
        subject=full,
        title=f"{title} {word.upper()}",
        headline=f"{full}'s {noun} is {word} {size} {unit} over his last {s.recent_games} games.",
        thesis=(
            f"His last {s.recent_games} games against everything before them this season. The gap "
            "is larger than shuffled seasons produce. It is a reason to look "
            "closer, not proof he changed, and it does not say why."
        ),
        direction="up" if rose == (good > 0) else "down",
        effect=size,
        reliability=r,
        interest=0.0,
        tail=s.p_season,  # already counts the hitters, measures, splits and days
        shape={"baseline": s.before, "current": s.recent},
        confidence=confidence_tier(r),
        as_of=ctx.as_of,
        subject_id=pid,
        panels=[
            PanelSpec(
                "sparkline",
                {
                    "values": s.series,
                    "span": (str(s.recent_from), str(s.recent_to)),
                    "title": "HIS SEASON",
                    "sub": f"{noun}, trailing 15 games",
                    "note": f"recent stretch: {s.recent_from} to {s.recent_to}",
                },
            )
        ],
        stats=[
            Stat(
                "chg_prior", round(s.before, 3), "woba", f"{label} before", s.before_n, shown=False
            ),
            Stat(
                "chg_recent", round(s.recent, 3), "woba", f"{label} since", s.recent_n, shown=False
            ),
            Stat(key, size, "pts", f"{unit} of {label} change", n),
            Stat("chg_games", s.recent_games, "count", "games in the recent stretch", n),
        ],
        caveats=_change_caveats(ctx, s, scale, unit),
        supports=["change"],
    )


def _contact_windows(ctx: _Ctx, pid: int) -> tuple[list[float], list[float], str] | None:
    """A hitter's expected wOBA on contact before and since his strongest split."""
    s = contact_shift(ctx.conn, pid, ctx.season, ctx.as_of)
    if s is None:
        return None
    return [s.before] * s.before_n, [s.recent] * s.recent_n, str(s.recent_to)


def detect_contact_change(ctx: _Ctx) -> StoryAngle | None:
    """The hitter whose contact quality (expected wOBA on contact) changed during the season.

    Same test and same bar as :func:`detect_change`, on batted balls instead of results.
    """
    shifts = [
        (pid, name, s)
        for pid, name in zip(ctx.ids, _names(ctx), strict=False)
        if (s := contact_shift(ctx.conn, pid, ctx.season, ctx.as_of)) is not None
        and s.cleared
        and _current(ctx, s)
    ]
    if not shifts:
        return None
    pid, name, s = max(shifts, key=lambda t: abs(t[2].z))
    up, full, delta = s.z > 0, _full(name), abs(_pts(s.recent - s.before))
    r = reliability(min(s.before_n, s.recent_n))
    n = s.before_n + s.recent_n
    return StoryAngle(
        key="contact_change",
        subject=full,
        title="BETTER CONTACT" if up else "WEAKER CONTACT",
        headline=(
            f"{full}'s expected wOBA on contact is {'up' if up else 'down'} {delta} points over "
            f"his last {s.recent_games} games."
        ),
        thesis=(
            "Expected wOBA on contact reads exit velocity and launch angle, so fielders are not "
            "in it. The gap is larger than shuffled seasons produce. It doesn't say why."
        ),
        direction="up" if up else "down",
        effect=delta,
        reliability=r,
        interest=0.0,
        tail=s.p_season,  # already counts the hitters, measures, splits and days
        shape={"baseline": s.before, "current": s.recent},
        confidence=confidence_tier(r),
        as_of=ctx.as_of,
        subject_id=pid,
        panels=[
            PanelSpec(
                "sparkline",
                {
                    "values": s.series,
                    "span": (str(s.recent_from), str(s.recent_to)),
                    "title": "HIS SEASON",
                    "sub": "xwOBA on contact, trailing 15 games",
                    "note": f"recent stretch: {s.recent_from} to {s.recent_to}",
                },
            )
        ],
        stats=[
            Stat(
                "cc_prior", round(s.before, 3), "woba", "xwOBACON before", s.before_n, shown=False
            ),
            Stat(
                "cc_recent", round(s.recent, 3), "woba", "xwOBACON since", s.recent_n, shown=False
            ),
            Stat("cc_delta", delta, "pts", "points of xwOBACON change", n),
            Stat("cc_games", s.recent_games, "count", "games in the recent stretch", n),
        ],
        caveats=_change_caveats(ctx, s, 1000, "points"),
        supports=["change"],
    )


# Pitcher luck gates. FIP (ERA scaled to the league via the season constant)
# strips out everything but K/BB/HBP/HR, so a wide ERA-minus-FIP gap is the pitching
# analogue of the hitter's wOBA-minus-xwOBA luck signal. Symmetric to detect_player_luck.
_PITCHER_MIN_OUTS = 90  # 30 IP floor — below this the estimator is too noisy to tell
_PITCHER_GATE_RUNS = 0.50  # min |ERA - FIP| in runs to be worth telling
_PITCHER_BF_PRIOR = 300  # batters-faced prior for the reliability weight on the gap


def _era_fip_sd(ctx: _Ctx) -> float:
    """Spread of ERA minus FIP across Padres pitcher-seasons on file.

    Scoped to San Diego rows: franchise history standing in for the league.
    0.0 (unmeasured) under 30 pitcher-seasons.
    """
    from padres_analytics.ingest.mlb_api import innings_to_outs

    rows = ctx.conn.execute(
        "SELECT ip, era, so, bb, hr, hbp FROM player_season_pitching "
        "WHERE hr IS NOT NULL AND era IS NOT NULL AND team_id = ?",
        [PADRES_TEAM_ID],
    ).fetchall()
    gaps: list[float] = []
    for ip, era, so, bb, hr, hbp in rows:
        outs = innings_to_outs(str(ip))
        if outs < _PITCHER_MIN_OUTS or era == "":
            continue
        # The FIP constant only shifts the mean, so it drops out of the spread.
        fip_raw = (13 * (hr or 0) + 3 * ((bb or 0) + (hbp or 0)) - 2 * (so or 0)) / (outs / 3.0)
        gaps.append(float(era) - fip_raw)
    if len(gaps) < 30:
        logger.warning("pitcher_luck: %d pitcher-seasons, too few to size the gap", len(gaps))
        return 0.0
    mean = sum(gaps) / len(gaps)
    return math.sqrt(sum((g - mean) ** 2 for g in gaps) / len(gaps))


def detect_pitcher_luck(ctx: _Ctx) -> StoryAngle | None:
    """The Padres pitcher whose ERA most diverges from his FIP (luck, not skill).

    FIP = ``(13*HR + 3*(BB+HBP) - 2*K)/IP + C`` with ``C`` the league constant
    that scales FIP onto the ERA baseline (read from ``league_pitching_constants``,
    derived from real league totals — never hardcoded). ERA above FIP = unlucky
    (bound to improve); below = outrunning the peripherals.
    """
    from padres_analytics.ingest.mlb_api import innings_to_outs

    const_row = ctx.conn.execute(
        "SELECT fip_const FROM league_pitching_constants WHERE season = ?", [ctx.season]
    ).fetchone()
    if const_row is None or const_row[0] is None:
        return None
    const = float(const_row[0])
    ph = ",".join("?" * len(ctx.ids))
    rows = ctx.conn.execute(
        f"""
        SELECT player_id, player_name, ip, era, so, bb, hr, hbp, tbf
        FROM player_season_pitching
        WHERE player_id IN ({ph}) AND season = ? AND hr IS NOT NULL AND team_id = ?
        """,
        [*ctx.ids, ctx.season, PADRES_TEAM_ID],
    ).fetchall()
    best: tuple[float, tuple] | None = None
    for pid, name, ip, era, so, bb, hr, hbp, tbf in rows:
        outs = innings_to_outs(str(ip))
        if outs < _PITCHER_MIN_OUTS or era in (None, ""):
            continue
        innings = outs / 3.0
        fip = (13 * (hr or 0) + 3 * ((bb or 0) + (hbp or 0)) - 2 * (so or 0)) / innings + const
        gap = float(era) - fip  # positive = unlucky (ERA should fall toward FIP)
        bf = int(tbf or 0)
        r = reliability(bf, k=_PITCHER_BF_PRIOR)
        score = abs(gap) * r
        if abs(gap) >= _PITCHER_GATE_RUNS and (best is None or score > best[0]):
            best = (score, (pid, name, float(era), fip, gap, bf))
    if best is None:
        return None

    _, (pid, name, era, fip, gap, bf) = best
    unlucky = gap > 0
    full = _full(name)
    r = reliability(bf, k=_PITCHER_BF_PRIOR)
    headline = (
        f"{full}'s {era:.2f} ERA hides a {fip:.2f} FIP - {abs(gap):.2f} runs of hard luck."
        if unlucky
        else f"{full}'s {era:.2f} ERA is outrunning a {fip:.2f} FIP by {abs(gap):.2f} runs."
    )
    thesis = (
        "Strip out the balls in play and the strikeouts, walks and homers say a "
        "better pitcher than the ERA. Regression should help."
        if unlucky
        else "The peripherals haven't earned the ERA yet — some give-back is the honest call."
    )
    stats = [
        Stat("pit_era", round(era, 2), "count", f"{full} ERA", bf, "MLB Stats API"),
        Stat("pit_fip", round(fip, 2), "count", f"{full} FIP", bf, "MLB Stats API"),
        Stat("pit_gap", round(abs(gap), 2), "count", "runs of ERA-minus-FIP gap", bf),
        Stat("pit_const", round(const, 2), "count", "league FIP constant", 0, shown=False),
    ]
    # Petco suppresses runs allowed for every pitcher who throws there, which
    # inflates an "outrunning the arm" read and understates a "hard luck" one.
    # FIP's own HR term still carries some park signature this does not remove —
    # disclosed, not silently subtracted from the printed gap (see
    # detect_team_luck for why the headline number stays raw either way).
    era_neutral = neutralize(era, ctx.park, higher_is_better=False) if ctx.park else era
    park_share = gap - (era_neutral - fip) if ctx.park else 0.0
    park_caveat = park_share_caveat(gap, park_share, "runs", ctx.park) if ctx.park else None
    if park_caveat is not None:
        stats.append(
            Stat(
                "park_share",
                round(park_share, 2),
                "count",
                "runs of gap attributable to park",
                0,
                shown=False,
            )
        )
    return StoryAngle(
        key="pitcher_luck",
        subject=full,
        title="HARD LUCK ON THE MOUND" if unlucky else "OUTRUNNING THE ARM",
        headline=headline,
        thesis=thesis,
        direction="up" if unlucky else "down",
        effect=abs(gap),
        reliability=r,
        interest=0.0,
        tail=_z_tail(abs(gap) * r, _era_fip_sd(ctx)),
        searched=len(rows),
        shape={"gap_era_fip": gap},
        confidence=confidence_tier(r),
        as_of=ctx.as_of,
        subject_id=pid,
        panels=[PanelSpec("ladder", {"actual": era, "true_talent": fip, "league": fip, "owed": 0})],
        stats=stats,
        caveats=[
            f"{bf} batters faced, {ctx.season} — FIP on the league ERA scale (C={const:.2f})",
            "FIP credits only K/BB/HBP/HR; batted-ball luck and defense live in the gap",
            *([park_caveat] if park_caveat else []),
        ],
    )


# League-control gates. The differentiator: a player's change is only *his* if it
# clears league-wide drift over the same calendar window. We control subject Δ
# against a NON-team cohort's Δ (per feedback_league_control_causation) and ask
# whether the residual is large versus normal player-to-player drift (its spread).
_LEAGUE_CTRL_MIN_PA = 30  # PA floor per window, for both the subject and cohort members
_LEAGUE_CTRL_MIN_PTS = 40  # min |controlled change| in OBP points to be worth telling


def _obp_class(reaches: int, pa: int) -> float | None:
    return reaches / pa if pa else None


def _cohort_drift(
    ctx: _Ctx,
) -> tuple[float, float, int, tuple[tuple[str, str], tuple[str, str]]] | None:
    """Mean and SD of the non-team cohort's window-over-window OBP drift.

    Reads the two stored calendar windows from ``league_window_batting``, keeps
    league hitters who are NOT Padres and cleared the PA floor in *both* windows,
    and returns ``(mean_delta, sd_delta, n_cohort, (prior_dates, recent_dates))``
    — the secular drift to subtract and the spread to judge a residual against.
    """
    rows = ctx.conn.execute(
        """
        SELECT window_label, start_date, end_date, player_id, ab, hits, bb, hbp
        FROM league_window_batting WHERE season = ?
        """,
        [ctx.season],
    ).fetchall()
    if not rows:
        return None
    team = set(ctx.ids)
    prior: dict[int, float] = {}
    recent: dict[int, float] = {}
    bounds: dict[str, tuple[str, str]] = {}
    for win, start, end, pid, ab, hits, bb, hbp in rows:
        bounds[win] = (str(start), str(end))
        if int(pid) in team:
            continue
        pa = (ab or 0) + (bb or 0) + (hbp or 0)
        if pa < _LEAGUE_CTRL_MIN_PA:
            continue
        obp = _obp_class((hits or 0) + (bb or 0) + (hbp or 0), pa)
        if obp is not None:
            (prior if win == "prior" else recent)[int(pid)] = obp
    deltas = [recent[pid] - prior[pid] for pid in prior.keys() & recent.keys()]
    if len(deltas) < 20 or "prior" not in bounds or "recent" not in bounds:
        return None
    mean = sum(deltas) / len(deltas)
    var = sum((d - mean) ** 2 for d in deltas) / (len(deltas) - 1)
    sd = math.sqrt(var)
    if sd == 0.0:
        return None
    return mean, sd, len(deltas), (bounds["prior"], bounds["recent"])


def _subject_window_obp(ctx: _Ctx, pid: int, start: str, end: str) -> tuple[float | None, int]:
    """A Padres batter's OBP-class rate over a calendar window (inclusive)."""
    row = ctx.conn.execute(
        """
        SELECT SUM(hits + bb + hbp), SUM(ab + bb + hbp)
        FROM player_game_batting
        WHERE player_id = ? AND season = ? AND game_date BETWEEN ? AND ?
        """,
        [pid, ctx.season, start, end],
    ).fetchone()
    if row is None or row[1] is None:
        return None, 0
    pa = int(row[1])
    return _obp_class(int(row[0]), pa), pa


def detect_league_control(ctx: _Ctx) -> StoryAngle | None:
    """The Padre whose change is most *his own* once league drift is removed.

    Controls each hitter's window-over-window OBP change against a non-team league
    cohort's drift over the same calendar dates, then asks whether the residual is
    large versus normal player-to-player variation. This separates a real
    individual swing from "the whole league is hot/cold right now".
    """
    drift = _cohort_drift(ctx)
    if drift is None:
        return None
    lg_mean, lg_sd, n_cohort, ((p_start, p_end), (r_start, r_end)) = drift
    if date.fromisoformat(r_end) > ctx.as_of:
        return None  # the cohort's window holds games after the date asked
    best: tuple[float, tuple] | None = None
    for pid, name in zip(ctx.ids, _names(ctx), strict=False):
        # The cohort's fixed windows cannot tell noise from change for a hitter picked off a
        # roster, so his own change must first clear the season-wide bar.
        shift = max(
            (
                s
                for s in plate_shifts(ctx.conn, pid, ctx.season, ctx.as_of)
                if s.measure == "on_base" and s.cleared and _current(ctx, s)
            ),
            key=lambda s: abs(s.z),
            default=None,
        )
        if shift is None:
            continue
        obp0, pa0 = _subject_window_obp(ctx, pid, p_start, p_end)
        obp1, pa1 = _subject_window_obp(ctx, pid, r_start, r_end)
        if obp0 is None or obp1 is None or min(pa0, pa1) < _LEAGUE_CTRL_MIN_PA:
            continue
        residual = (obp1 - obp0) - lg_mean  # change net of league drift
        z = residual / lg_sd
        if abs(_pts(residual)) < _LEAGUE_CTRL_MIN_PTS or (residual > 0) != (shift.z > 0):
            continue
        score = abs(z)
        if best is None or score > best[0]:
            best = (score, (pid, name, obp0, obp1, residual, z, pa0 + pa1, shift))
    if best is None:
        return None

    _, (pid, name, obp0, obp1, residual, z, pa, shift) = best
    up = residual > 0
    full = _full(name)
    res_pts = abs(_pts(residual))
    raw_pts = abs(_pts(obp1 - obp0))
    lg_pts = _pts(lg_mean)
    r = reliability(pa)
    headline = (
        f"{full}'s on-base is {'up' if up else 'down'} {res_pts} points "
        "more than the league's moved."
    )
    thesis = (
        f"His on-base moved {raw_pts} points while the league drifted {lg_pts:+d}, so the league "
        "doesn't explain it. Who pitched to him and where were not checked."
    )
    stats = [
        Stat("lc_residual", res_pts, "pts", "points net of league drift", pa),
        Stat("lc_raw", raw_pts, "pts", "raw OBP change", pa, shown=False),
        Stat("lc_league", abs(lg_pts), "pts", "league drift", n_cohort, shown=False),
        Stat("lc_z", round(abs(z), 1), "count", "SDs past cohort drift", pa, shown=False),
    ]
    return StoryAngle(
        key="league_control",
        subject=full,
        title="PAST THE LEAGUE'S DRIFT",
        headline=headline,
        thesis=thesis,
        direction="up" if up else "down",
        effect=res_pts,
        reliability=r,
        interest=0.0,
        tail=shift.p_season,  # already counts the hitters, measures, splits and days
        shape={"league_delta": float(lg_pts)},
        confidence=confidence_tier(r),
        as_of=ctx.as_of,
        subject_id=pid,
        panels=[
            PanelSpec(
                "ladder",
                {
                    "actual": obp1,
                    "true_talent": obp0,
                    "league": obp0 + lg_mean,
                    "owed": _pts(residual),
                },
            )
        ],
        stats=stats,
        caveats=[
            f"{r_start}..{r_end} vs {p_start}..{p_end}; "
            f"controlled vs {n_cohort} non-Padres hitters",
            "OBP-class rate; calendar-matched windows; a results swing, not a talent verdict",
            *([_LAST_SEASON_LIMITS] * shift.known),
        ],
        supports=["change"],
    )


def _names(ctx: _Ctx) -> list[str]:
    """Roster player names aligned to ``ctx.ids`` order (best-effort)."""
    ph = ",".join("?" * len(ctx.ids))
    rows = ctx.conn.execute(
        f"SELECT player_id, player_name FROM team_rosters WHERE player_id IN ({ph})",
        ctx.ids,
    ).fetchall()
    lookup = {int(pid): name for pid, name in rows}
    return [lookup.get(int(pid), "") for pid in ctx.ids]


# Detectors whose top story may be picked without a person choosing it. A key joins
# once shuffled seasons run through discover() lead with its claim at most 5% of the
# time; none has yet (ADR-018).
NOISE_TESTED: frozenset[str] = frozenset()

# These read season-to-date tables that carry no date, so asked about a past day they
# would answer with games played after it.
_SEASON_TOTAL_DETECTORS = frozenset(
    {
        "detect_team_luck",
        "detect_manager_case",
        "detect_manager_history",
        "detect_player_luck",
        "detect_approach_outlier",
        "detect_power_outlier",
        "detect_pitcher_luck",
    }
)

_DETECTORS = (
    detect_team_luck,
    detect_manager_case,
    detect_manager_history,
    detect_player_luck,
    detect_approach_outlier,
    detect_power_outlier,
    detect_change,
    detect_contact_change,
    detect_pitcher_luck,
    detect_league_control,
)


# --------------------------------------------------------------------------- #
# shared data pulls
# --------------------------------------------------------------------------- #
def _daily_avg(ctx: _Ctx, window: int = 12) -> tuple[list[float], tuple[str, str]]:
    ph = ",".join("?" * len(ctx.ids))
    rows = ctx.conn.execute(
        f"""
        SELECT game_date, SUM(hits) * 1.0 / NULLIF(SUM(ab), 0)
        FROM player_game_batting WHERE player_id IN ({ph}) AND season = ?
        GROUP BY game_date HAVING SUM(ab) > 0 ORDER BY game_date
        """,
        [*ctx.ids, ctx.season],
    ).fetchall()
    rows = rows[-window:]
    vals = [float(r[1]) for r in rows]
    span = (str(rows[0][0]), str(rows[-1][0])) if rows else ("", "")
    return vals, span


def _team_contact(ctx: _Ctx) -> list[tuple[str, float]]:
    ph = ",".join("?" * len(ctx.ids))
    rows = ctx.conn.execute(
        f"""
        SELECT player_name, avg_hit_speed FROM statcast_batter_exitvelo_barrels
        WHERE player_id IN ({ph}) AND attempts >= 80 AND year = ?
        ORDER BY avg_hit_speed DESC LIMIT 5
        """,
        [*ctx.ids, ctx.season],
    ).fetchall()
    return [(_short(n), float(ev)) for n, ev in rows]


def _player_percentiles(ctx: _Ctx, pid: int) -> list[tuple[str, int]]:
    row = ctx.conn.execute(
        """
        SELECT xwoba, hard_hit_percent, brl_percent, chase_percent, k_percent
        FROM statcast_batter_percentile_ranks WHERE player_id = ? AND year = ?
        """,
        [pid, ctx.season],
    ).fetchone()
    if row is None:
        return []
    labels = ["xwOBA", "Hard-Hit%", "Barrel%", "Chase%", "K%"]
    return [(lab, round(float(v))) for lab, v in zip(labels, row, strict=True) if v is not None]


# --------------------------------------------------------------------------- #
# discovery
# --------------------------------------------------------------------------- #
# Angle keys whose claim compares actual, park-affected outcomes (wOBA, ERA,
# OBP) against a rival park or a league that spans every park. Listed
# explicitly rather than inferred: a franchise-internal record is a same-park
# comparison and does not need the caveat, and guessing which is which from the
# headline text would be exactly the kind of silent rule this file exists to
# avoid.
#
# approach_outlier and power_outlier are deliberately absent. Chase rate, whiff
# rate, barrel rate and hard-hit rate are swing-decision and contact-quality
# metrics — functions of pitch location and exit velocity/launch angle, not of
# where a ball lands or a park's dimensions. Stamping them with a park caveat
# would manufacture doubt about a bias that isn't there.
_LEAGUE_COMPARATIVE: frozenset[str] = frozenset(
    {"team_luck", "player_luck", "pitcher_luck", "league_control"}
)


def _apply_park_caveat(conn: duckdb.DuckDBPyConnection, angles: list[StoryAngle]) -> None:
    """Fill in the park caveat for any league-comparative angle that lacks one.

    team_luck, player_luck and pitcher_luck now quantify their own park share
    inline (``park_share_caveat``, prefixed with ``PARK_SHARE_PREFIX``) whenever
    ``ctx.park`` is available and the share clears half a point — a precise
    "of these N points, ~M is Petco" disclosure rather than a blanket warning.
    This function is the fallback for everything that didn't get one: no
    schedule data for the season, a coincidentally negligible share, or
    league_control, which controls for league-wide drift but not for park and
    has no numeric disclosure of its own (the residual confound there is
    home/road imbalance across two calendar windows, a different problem the
    static park factor doesn't solve).

    No digit audit can catch an unflagged park bias, because every number
    involved is individually correct — the comparison is what's tilted.

    Applied unconditionally, *not* gated on whether park data has been
    ingested: a caveat that vanished the moment ``game_schedule`` filled up
    would drop exactly when the card looked most trustworthy.
    """
    from padres_analytics.detect.park import PARK_CAVEAT, PARK_SHARE_PREFIX

    del conn  # kept for signature stability; the verdict is about this path, not the data
    for angle in angles:
        if angle.key not in _LEAGUE_COMPARATIVE:
            continue
        if any(c.startswith(PARK_SHARE_PREFIX) for c in angle.caveats):
            continue  # the detector already quantified its own park share
        if PARK_CAVEAT not in angle.caveats:
            angle.caveats.append(PARK_CAVEAT)


def discover(
    conn: duckdb.DuckDBPyConnection, season: int, *, as_of: date | None = None
) -> list[StoryAngle]:
    """Run every detector and return surviving angles, best-first.

    Args:
        conn: Read connection to padres.db.
        season: Season year.
        as_of: Card date; defaults to today.

    Returns:
        Angles that cleared their significance gates, sorted by interest
        descending. Empty when nothing rises above noise.
    """
    ctx = _context(conn, season, as_of or date.today())
    if ctx is None:
        return []
    found: list[StoryAngle] = []
    newest = _newest_game(ctx)
    past = newest is not None and ctx.as_of < newest
    if past:
        logger.warning(
            "discover: games run through %s, so season totals are not used for %s",
            newest,
            ctx.as_of,
        )
    for detector in _DETECTORS:
        if past and detector.__name__ in _SEASON_TOTAL_DETECTORS:
            continue
        try:
            angle = detector(ctx)
        except duckdb.Error as exc:  # a missing table for one lens never kills the rest
            logger.warning("discover: %s could not run: %s", detector.__name__, exc)
            continue
        if angle is not None:
            found.append(angle)
    _apply_park_caveat(conn, found)
    found = [
        replace(
            a,
            interest=score_signal(
                a.key, a.headline, tail_p=a.tail, search_space=a.searched, facts=a.shape
            ).score,
        )
        for a in found
    ]
    return _rerank(conn, found, ctx)


def _rerank(
    conn: duckdb.DuckDBPyConnection, angles: list[StoryAngle], ctx: _Ctx
) -> list[StoryAngle]:
    """Reweight raw interest by surprise, novelty, engagement, and editorial history."""
    from padres_analytics.detect.surprise import novelty, subject_surprise
    from padres_analytics.engagement import engagement_prior
    from padres_analytics.learn.apply import latest_reliability, latest_stats
    from padres_analytics.learn.priors import combine

    stats = latest_stats(conn)
    reliability = latest_reliability(conn)

    ranked: list[StoryAngle] = []
    for angle in angles:
        surprise = subject_surprise(conn, angle, ctx.season)
        nov_mult, nov_note = novelty(conn, angle, ctx.as_of)
        eng_mult = engagement_prior(conn, angle)
        eng_note = "" if eng_mult == 1.0 else f"engagement x{eng_mult:.2f}"
        # What review history says about this angle type (queued vs dismissed).
        edit_mult = combine(stats, (f"angle:{angle.key}",)) if stats else 1.0
        edit_note = "" if edit_mult == 1.0 else f"editorial x{edit_mult:.2f}"
        # How this angle type's own forecasts have turned out; only the ones we grade have any.
        rel_mult = reliability.get(angle.key, 1.0)
        rel_note = "" if rel_mult == 1.0 else f"forecast record x{rel_mult:.2f}"
        note = " · ".join(n for n in (surprise.note, nov_note, eng_note, edit_note, rel_note) if n)
        ranked.append(
            replace(
                angle,
                interest=angle.interest
                * surprise.multiplier
                * nov_mult
                * eng_mult
                * edit_mult
                * rel_mult,
                rank_note=note,
            )
        )
    return sorted(ranked, key=lambda a: a.interest, reverse=True)


def best_story(
    conn: duckdb.DuckDBPyConnection, season: int, *, as_of: date | None = None
) -> StoryAngle | None:
    """The single strongest defensible angle, or ``None`` if nothing clears the gates."""
    angles = discover(conn, season, as_of=as_of)
    return angles[0] if angles else None


def _stat_tokens(st: Stat) -> set[str]:
    """The string forms a stat's value can legitimately appear as."""
    toks = {str(round(st.value))}
    if st.unit == "woba":
        toks.add(f"{st.value:.3f}".lstrip("0"))
    toks.add(f"{st.value:.1f}")
    toks.add(f"{st.value:.2f}")  # ERA/FIP and other rate stats render to 2 places
    return toks


def caption_facts(angle: StoryAngle) -> dict[str, object]:
    """What a card's caption is checked against: stats and caveats, never the angle's own prose."""
    return {
        # Keyed by stat so the audit can bind each number to the claim it states.
        "stats": [{s.key: sorted(_stat_tokens(s))} for s in angle.stats],
        "caveats": angle.caveats,
        "supports": angle.supports,  # the claim kinds the detector's own test licenses
    }


def unbacked_numbers(angle: StoryAngle, caption: str = "") -> list[str]:
    """Numbers in the card's words, or its caption, that none of its stats or caveats back.

    ``rank_note`` is left out: it is a triage note from the surprise score, never drawn or posted.
    """
    from padres_analytics.tweets.verify import digit_audit

    texts = (angle.title, angle.headline, angle.thesis, angle.subject, caption)
    return digit_audit("\n".join(t for t in texts if t), caption_facts(angle))


def audit_angle(angle: StoryAngle) -> list[str]:
    """Self-consistency audit on the corpus, before rendering.

    Guards credibility independent of layout:

    1. Confidence label matches the reliability it was derived from.
    2. Reliability is a probability; effect is finite.
    3. Every number in the headline is backed by a :class:`Stat` in the corpus.
    4. The corpus and a coverage caveat are non-empty.

    Returns:
        Human-readable violations; empty means the angle is internally sound.
    """
    out: list[str] = []
    if angle.confidence != confidence_tier(angle.reliability):
        out.append(f"confidence {angle.confidence!r} != tier({angle.reliability:.2f})")
    if not 0.0 <= angle.reliability <= 1.0:
        out.append(f"reliability {angle.reliability} out of range")
    if not angle.stats:
        out.append("empty stat corpus")
    if not angle.caveats:
        out.append("no coverage caveat")
    backed = {tok for st in angle.stats for tok in _stat_tokens(st)}
    for num in re.findall(r"\d+\.?\d*", angle.headline):
        if num not in backed:
            out.append(f"headline number {num!r} not backed by any stat")
    return out
