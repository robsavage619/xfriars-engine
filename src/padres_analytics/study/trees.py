"""Decomposition trees — the deterministic walk from anomaly to mechanism.

The flagship tree investigates a wOBA-minus-xwOBA gap: a hitter whose results
trail (or outrun) the quality of his contact. "He's been unlucky" is where most
accounts stop; it is where a study starts.

The walk is fixed in code, not chosen per case. Picking which questions to ask
after seeing the data is how a narrative gets fitted to a conclusion — the tree
asks the same things in the same order every time, and reports the ones it
cannot answer rather than dropping them.

Every node is one SQL query with a threshold decided in advance.
"""

from __future__ import annotations

import logging
import math
import statistics
import uuid
from datetime import date
from typing import TYPE_CHECKING

import numpy as np

from padres_analytics.detect.sql import fmt_name, resolve_table
from padres_analytics.study.dossier import StudyComp, StudyDossier, StudyNode

if TYPE_CHECKING:
    import duckdb

logger = logging.getLogger(__name__)

# Minimum plate appearances before any part of this study is worth running.
MIN_PA = 150

# A component (batting average or slugging) counts as carrying the gap when it
# accounts for at least this share of it.
_COMPONENT_SHARE = 0.4

# An approach metric has moved when it shifts by at least this many league
# standard deviations year over year.
_APPROACH_Z = 1.0

# "Hitters like this": a prior season whose gap and starting wOBA both sit this close
# to his. Hitters with no gap are held to the same wOBA band, so both groups start level.
_COMP_GAP_TOLERANCE = 0.012
_WOBA_TOLERANCE = 0.020
_NO_GAP = 0.005

# Seasons of each kind needed near his level before the comparison means anything.
_MIN_COMPS = 20

# The estimate reads every prior season within this wOBA distance, nearest weighted most.
_WOBA_BANDWIDTH = 0.060

# The value of a gap may bend here, so a big gap is not read off a line fit to small ones.
_GAP_BEND = 0.020

# Next-season wOBA varies with talent, plus luck that shrinks with plate appearances.
_TALENT_VAR = 0.0006
_PA_VAR = 0.25

# How much the gap must be worth, at equal wOBA, to count as predictive.
_MIN_NET_EFFECT = 0.010

# How many individual comps to carry on the dossier for display.
_MAX_COMPS = 5


def _ordinal(n: int) -> str:
    """English ordinal — 62nd, not 62th."""
    if 11 <= n % 100 <= 13:
        return f"{n}th"
    return f"{n}{ {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th') }".replace(" ", "")


def _pct_rank(values: list[float], focal: float) -> float:
    """Share of the population the focal value exceeds."""
    if not values:
        return 0.5
    return sum(1 for v in values if v < focal) / len(values)


def _node_gap(
    conn: duckdb.DuckDBPyConnection, player_id: int, year: int
) -> tuple[StudyNode, dict[str, float | str] | None]:
    """The anomaly: how far do results sit from contact quality, and is that rare?"""
    src = resolve_table(conn, "statcast_batting_expected")
    rows = conn.execute(
        f"""
        SELECT player_id, player_name, woba, est_woba, ba, est_ba, slg, est_slg, pa
        FROM {src}
        WHERE year = ? AND pa >= ? AND woba IS NOT NULL AND est_woba IS NOT NULL
        """,
        [year, MIN_PA],
    ).fetchall()

    if not rows:
        return (
            StudyNode(
                node_id="gap",
                question="How far are his results from the quality of his contact?",
                verdict="insufficient",
                reason=f"No expected-stats rows for {year} at {MIN_PA}+ PA.",
            ),
            None,
        )

    subject = next((r for r in rows if int(r[0]) == player_id), None)
    if subject is None:
        return (
            StudyNode(
                node_id="gap",
                question="How far are his results from the quality of his contact?",
                verdict="insufficient",
                reason=f"Subject has fewer than {MIN_PA} PA in {year}.",
            ),
            None,
        )

    _pid, name, woba, est_woba, ba, est_ba, slg, est_slg, pa = subject
    gap = float(est_woba) - float(woba)
    population = [float(r[3]) - float(r[2]) for r in rows]
    pct = _pct_rank([abs(v) for v in population], abs(gap))

    direction = "behind" if gap > 0 else "ahead of"
    finding = (
        f"{fmt_name(str(name))}'s wOBA sits {abs(gap):.3f} {direction} his expected wOBA "
        f"({float(woba):.3f} actual vs {float(est_woba):.3f} expected over {int(pa)} PA) — "
        f"a wider gap than {round(pct * 100)}% of the {len(rows)} qualified hitters"
    )

    return (
        StudyNode(
            node_id="gap",
            question="How far are his results from the quality of his contact?",
            verdict="fired" if abs(gap) >= 0.020 else "quiet",
            finding=finding,
            facts={
                "woba": round(float(woba), 3),
                "est_woba": round(float(est_woba), 3),
                "gap": round(gap, 3),
                "pa": int(pa),
                "gap_percentile": round(pct * 100),
                "population_size": len(rows),
            },
            n=int(pa),
            claim_scope=f"{year}, qualified hitters (min {MIN_PA} PA)",
        ),
        {
            "gap": gap,
            "woba": float(woba),
            "ba": float(ba),
            "est_ba": float(est_ba),
            "slg": float(slg),
            "est_slg": float(est_slg),
            "name": fmt_name(str(name)),
        },
    )


def _node_components(vals: dict[str, float | str]) -> StudyNode:
    """Where the gap lives: hits that aren't falling, or power that isn't landing."""
    ba, est_ba = float(vals["ba"]), float(vals["est_ba"])
    slg, est_slg = float(vals["slg"]), float(vals["est_slg"])
    ba_gap = est_ba - ba
    slg_gap = est_slg - slg
    total = abs(ba_gap) + abs(slg_gap)

    if total == 0:
        return StudyNode(
            node_id="components",
            question="Is the gap in getting hits, or in the damage on them?",
            verdict="quiet",
            finding="Batting average and slugging both match expectation.",
        )

    ba_share = abs(ba_gap) / total
    if ba_share >= 1 - _COMPONENT_SHARE:
        carrier = "singles and base hits that aren't falling"
    elif ba_share <= _COMPONENT_SHARE:
        carrier = "extra-base damage that isn't landing"
    else:
        carrier = "both average and power, in roughly equal measure"

    return StudyNode(
        node_id="components",
        question="Is the gap in getting hits, or in the damage on them?",
        verdict="fired",
        finding=(
            f"The gap is carried by {carrier}: batting average is {abs(ba_gap):.3f} "
            f"{'below' if ba_gap > 0 else 'above'} expected, slugging {abs(slg_gap):.3f} "
            f"{'below' if slg_gap > 0 else 'above'}"
        ),
        facts={
            "ba": round(ba, 3),
            "est_ba": round(est_ba, 3),
            "ba_gap": round(ba_gap, 3),
            "slg": round(slg, 3),
            "est_slg": round(est_slg, 3),
            "slg_gap": round(slg_gap, 3),
        },
    )


def _node_contact(conn: duckdb.DuckDBPyConnection, player_id: int, year: int) -> StudyNode:
    """Is the contact behind the expectation actually good?"""
    src = resolve_table(conn, "statcast_batter_exitvelo_barrels")
    try:
        rows = conn.execute(
            f"""
            SELECT player_id, avg_hit_speed, brl_percent, attempts
            FROM {src}
            WHERE year = ? AND attempts >= 50 AND avg_hit_speed IS NOT NULL
            """,
            [year],
        ).fetchall()
    except Exception as exc:
        return StudyNode(
            node_id="contact",
            question="Is the contact itself any good?",
            verdict="insufficient",
            reason=f"Exit-velocity table unavailable: {exc}",
        )

    subject = next((r for r in rows if int(r[0]) == player_id), None)
    if subject is None or len(rows) < 30:
        return StudyNode(
            node_id="contact",
            question="Is the contact itself any good?",
            verdict="insufficient",
            reason="Subject or population below the 50-batted-ball minimum.",
        )

    ev_pct = _pct_rank([float(r[1]) for r in rows], float(subject[1]))
    brl_pct = _pct_rank([float(r[2]) for r in rows if r[2] is not None], float(subject[2] or 0))

    strong = ev_pct >= 0.6 or brl_pct >= 0.6
    return StudyNode(
        node_id="contact",
        question="Is the contact itself any good?",
        verdict="fired" if strong else "quiet",
        finding=(
            f"He is hitting the ball {float(subject[1]):.1f} mph on average "
            f"({_ordinal(round(ev_pct * 100))} percentile) with a "
            f"{float(subject[2] or 0):.1f}% barrel rate "
            f"({_ordinal(round(brl_pct * 100))}) over {int(subject[3])} batted balls"
        ),
        facts={
            "avg_exit_velocity": round(float(subject[1]), 1),
            "exit_velocity_percentile": round(ev_pct * 100),
            "barrel_rate": round(float(subject[2] or 0), 1),
            "barrel_percentile": round(brl_pct * 100),
            "batted_balls": int(subject[3]),
        },
        n=int(subject[3]),
        claim_scope=f"{year}, hitters with 50+ batted balls",
    )


def _node_approach(conn: duckdb.DuckDBPyConnection, player_id: int, year: int) -> StudyNode:
    """Has he changed his approach, or is he doing what he always did?"""
    from padres_analytics.detect.aggregates import BATTER_AGGS
    from padres_analytics.study.strike_zone import chase_under_one_zone

    chase = next(m for m in BATTER_AGGS if m.id == "chase_rate")
    prior = year - 1

    read = chase_under_one_zone(conn, year, min_outside=chase.stabilization_n // 5)
    if player_id in read and read[player_id] is None:
        return StudyNode(
            node_id="approach",
            question="Has he changed his approach at the plate?",
            verdict="insufficient",
            reason=(
                f"Comparison unavailable: his strike zone or pitch locations are missing in {prior}"
                f" or {year}, and the filed zone is not the same zone in every season."
            ),
        )
    both = {pid: v for pid, v in read.items() if v is not None}
    then = {pid: v[0] for pid, v in both.items()}
    now = {pid: v[1] for pid, v in both.items()}

    if player_id not in now:
        return StudyNode(
            node_id="approach",
            question="Has he changed his approach at the plate?",
            verdict="insufficient",
            reason=(
                f"Needs qualifying pitch-level data in both {prior} and {year}; "
                f"the subject is missing from at least one."
            ),
        )

    moves = [now[pid] - then[pid] for pid in now]
    if len(moves) < 30:
        return StudyNode(
            node_id="approach",
            question="Has he changed his approach at the plate?",
            verdict="insufficient",
            reason=(
                f"Only {len(moves)} hitters measurable in both seasons; too few to judge a move."
            ),
        )

    sd = statistics.pstdev(moves)
    delta = now[player_id] - then[player_id]
    z = delta / sd if sd else 0.0

    moved = abs(z) >= _APPROACH_Z
    direction = "more" if delta > 0 else "less"
    return StudyNode(
        node_id="approach",
        question="Has he changed his approach at the plate?",
        verdict="fired" if moved else "quiet",
        finding=(
            f"He is chasing {abs(delta):.1f} points {direction} than in {prior} "
            f"({then[player_id]:.1f}% to {now[player_id]:.1f}%), a move of {abs(z):.1f} "
            f"standard deviations against how {len(moves)} hitters shifted"
            if moved
            else (
                f"His chase rate is essentially unchanged from {prior} "
                f"({then[player_id]:.1f}% to {now[player_id]:.1f}%) — the approach is not the story"
            )
        ),
        facts={
            "chase_now": round(now[player_id], 1),
            "chase_prior": round(then[player_id], 1),
            "chase_delta": round(delta, 1),
            "cohort_z": round(z, 2),
            "cohort_size": len(moves),
        },
        n=both[player_id][2],
        claim_scope=(
            f"{prior} vs {year}, hitters with pitch-level data in both, "
            f"both years read with his {year} strike zone"
        ),
    )


def _gap_effect(
    woba: np.ndarray,
    gap: np.ndarray,
    change: np.ndarray,
    next_pa: np.ndarray,
    year: np.ndarray,
    player: np.ndarray,
    at: tuple[float, float],
) -> tuple[float, float]:
    """Next-season wOBA a gap is worth against no gap, for hitters at the same wOBA.

    A regression weighted toward seasons near ``at[0]``, holding starting wOBA and season
    fixed. The standard error treats all of a player's seasons as one cluster.

    Args:
        woba: Starting wOBA, one entry per player-season.
        gap: Expected wOBA minus wOBA.
        change: Next-season wOBA minus wOBA.
        next_pa: Next-season plate appearances.
        year: Season.
        player: Player ID.
        at: The subject's ``(woba, gap)``.

    Returns:
        ``(effect, standard_error)``.
    """

    def curve(g: np.ndarray) -> np.ndarray:
        return np.column_stack([g, np.maximum(0, g - _GAP_BEND), np.maximum(0, -g - _GAP_BEND)])

    kernel = np.maximum(0, 1 - ((woba - at[0]) / _WOBA_BANDWIDTH) ** 2)
    use = kernel > 0
    weight = kernel[use] / (_TALENT_VAR + _PA_VAR / next_pa[use])
    weight /= weight.mean()
    seasons = np.unique(year[use])[1:]
    level = [np.ones(int(use.sum())), woba[use] - at[0], *(year[use] == y for y in seasons)]
    x = np.column_stack([curve(gap[use]), *level])
    target = curve(np.array([at[1]]))[0]
    if np.linalg.matrix_rank(x) < x.shape[1]:  # too few distinct gaps to see a bend
        x, target = np.delete(x, [1, 2], axis=1), target[:1]
    bread = np.linalg.pinv(x.T @ (x * weight[:, None]))
    beta = bread @ (x.T @ (weight * change[use]))
    score = x * (weight * (change[use] - x @ beta))[:, None]
    _, cluster = np.unique(player[use], return_inverse=True)
    totals = np.zeros((int(cluster.max()) + 1, x.shape[1]))
    np.add.at(totals, cluster, score)
    k = len(target)
    cov = (bread @ (totals.T @ totals) @ bread)[:k, :k] * len(totals) / max(len(totals) - 1, 1)
    return float(target @ beta[:k]), math.sqrt(max(0.0, float(target @ cov @ target)))


def _node_comps(
    conn: duckdb.DuckDBPyConnection,
    player_id: int,
    year: int,
    gap: float,
    woba: float,
) -> tuple[StudyNode, list[StudyComp]]:
    """Did a gap like this actually predict anything — beyond ordinary regression?

    The naive version of this question is a trap. Hitters carrying a large
    positive gap have, by construction, just had a *bad* results season, and bad
    seasons are followed by better ones whether or not luck was involved. So
    "72% of hitters with this gap improved" can be entirely mean regression
    wearing a luck story.

    The comparison is therefore between hitters at the same wOBA, with and without
    the gap. Both groups have to start level: leave the gap group unmatched and the
    answer follows the subject's own wOBA, not the gap. Hitters who came back for
    any plate appearances count, weighted by how many; the ones who never came back
    have no outcome, so their numbers are reported for each group.
    """
    question = "Did a gap like this predict anything, beyond ordinary regression?"
    src = resolve_table(conn, "statcast_batting_expected")
    try:
        rows = conn.execute(
            f"""
            SELECT s.player_id, s.year, s.woba, s.est_woba - s.woba,
                   n.woba - s.woba, CASE WHEN n.woba IS NULL THEN 0 ELSE n.pa END
            FROM {src} s
            LEFT JOIN {src} n ON n.player_id = s.player_id AND n.year = s.year + 1
            WHERE s.player_id != ? AND s.year < ? AND s.pa >= ?
              AND s.woba IS NOT NULL AND s.est_woba IS NOT NULL
            ORDER BY s.year, s.player_id
            """,
            [player_id, year, MIN_PA],
        ).fetchall()
    except Exception as exc:
        reason = f"Historical expected-stats query failed: {exc}"
        return (
            StudyNode(node_id="comps", question=question, verdict="insufficient", reason=reason),
            [],
        )

    data = np.array(rows, dtype=float).reshape(-1, 6)
    pid, yr, start, gaps, change, next_pa = data.T
    back = next_pa > 0
    like = np.abs(gaps - gap) <= _COMP_GAP_TOLERANCE
    level = np.abs(start - woba) <= _WOBA_TOLERANCE
    groups = {"treated": like & level, "control": (np.abs(gaps) <= _NO_GAP) & level}
    facts: dict[str, str | int | float] = {}
    for name, rows_in in groups.items():
        n = int(rows_in.sum())
        facts[f"{name}_seasons"] = n
        facts[f"{name}_n"] = int((rows_in & back).sum())
        facts[f"{name}_never_returned"] = n - int(facts[f"{name}_n"])
        facts[f"{name}_under_{MIN_PA}_pa"] = int((rows_in & back & (next_pa < MIN_PA)).sum())
        if n:
            facts[f"{name}_start_woba"] = round(float(start[rows_in].mean()), 3)
    if like.any():
        facts["start_woba_before_matching"] = round(float(start[like].mean()), 3)

    if min(int(facts["treated_n"]), int(facts["control_n"])) < _MIN_COMPS:
        return (
            StudyNode(
                node_id="comps",
                question=question,
                verdict="insufficient",
                facts=facts,
                reason=(
                    f"Near his {woba:.3f} wOBA there are {facts['treated_n']} comparable "
                    f"season(s) with this gap and {facts['control_n']} control season(s) "
                    f"without one; {_MIN_COMPS} of each are needed. Without a control the "
                    f"cohort's rebound can't be separated from mean regression."
                ),
            ),
            [],
        )

    net, se = _gap_effect(
        start[back], gaps[back], change[back], next_pa[back], yr[back], pid[back], (woba, gap)
    )
    lo, hi = net - 1.96 * se, net + 1.96 * se
    facts |= {
        "net_effect": round(net, 3),
        "net_low": round(lo, 3),
        "net_high": round(hi, 3),
        "seasons_read": int((back & (np.abs(start - woba) < _WOBA_BANDWIDTH)).sum()),
    }
    worth = abs(net) >= _MIN_NET_EFFECT and lo * hi > 0
    nothing = max(abs(lo), abs(hi)) < _MIN_NET_EFFECT
    against = "hitters who started at the same wOBA with no gap"
    span = f"(95% range {lo:+.3f} to {hi:+.3f}, {facts['seasons_read']} seasons)"
    finding = reason = ""
    if worth:
        finding = (
            f"Against {against}, the gap itself is worth {net:+.3f} of wOBA the next season {span}"
        )
    elif nothing:
        finding = (
            f"Against {against}, the gap is worth {net:+.3f} the next season {span}, so any "
            f"rebound is ordinary regression, not owed luck"
        )
    else:
        doubt = (
            f"That is more than nothing but may be under the {_MIN_NET_EFFECT:.3f} worth telling"
            if lo * hi > 0
            else "That range holds both nothing and an effect worth telling"
        )
        reason = (
            f"Against {against}, the gap is worth {net:+.3f} the next season {span}. "
            f"{doubt}, so it can't be called."
        )
    return (
        StudyNode(
            node_id="comps",
            question=question,
            verdict="fired" if worth else "quiet" if nothing else "insufficient",
            finding=finding,
            reason=reason,
            facts=facts,
            n=int(facts["treated_n"]),
            claim_scope=(
                f"prior seasons through {year - 1} of {MIN_PA}+ PA, hitters who came back "
                f"the next season, compared at the same starting wOBA"
            ),
        ),
        [],
    )


def build_gap_study(
    conn: duckdb.DuckDBPyConnection,
    player_id: int,
    year: int,
    as_of: date,
    candidate_id: str | None = None,
) -> StudyDossier:
    """Walk the wOBA-gap decomposition and freeze the result.

    Args:
        conn: Read connection with hist attached.
        player_id: Subject.
        year: Season under study.
        as_of: Reference date.
        candidate_id: The candidate that triggered this study, if any.

    Returns:
        The frozen dossier. Always returns — a study that could answer nothing
        is itself a reportable outcome, not an error.
    """
    gap_node, vals = _node_gap(conn, player_id, year)
    nodes: list[StudyNode] = [gap_node]
    comps: list[StudyComp] = []

    if vals is not None:
        nodes.append(_node_components(vals))
        nodes.append(_node_contact(conn, player_id, year))
        nodes.append(_node_approach(conn, player_id, year))
        comps_node, comps = _node_comps(
            conn, player_id, year, float(vals["gap"]), float(vals["woba"])
        )
        nodes.append(comps_node)

    name = vals["name"] if vals else str(player_id)
    dossier = StudyDossier(
        study_id=str(uuid.uuid4())[:8],
        candidate_id=candidate_id,
        subject_id=player_id,
        subject_name=str(name),
        tree="gap_woba",
        as_of=as_of,
        headline=gap_node.finding or "No qualifying gap to study.",
        nodes=nodes,
        comps=comps,
        coverage_notes=[n.reason for n in nodes if n.verdict == "insufficient" and n.reason],
    )
    logger.info("study %s: %s — %s", dossier.study_id, dossier.subject_name, dossier.summary())
    return dossier
