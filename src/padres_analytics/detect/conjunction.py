"""Conjunction layer: multi-scope framing + named-anchor resolution + conjunction grouping.

Three capabilities:

1. Franchise scope evaluator — queries Statcast history for all SDP seasons to select
   the strongest provable framing tier:
     "franchise record (Statcast era)" > "first Padre since [Name, Year]" > "Statcast era best"
   The selected tier replaces the generic lens framing string. Claude sees only the
   engine-chosen tier and may never upgrade it.

2. Named-anchor resolver — embedded inside the scope evaluator. Finds the most recent
   prior SDP player who held the same feat, so framing says "since [Name] ([Year])."

3. Conjunction grouper — groups _Hit objects by player_id. Players with 2+ distinct
   metrics firing get a ConjunctionGroup whose combined_rarity is the geometric mean of
   the individual rarities. The caption-writer can use the conjunction framing to write
   "only the Nth player this season with X AND Y."
"""

from __future__ import annotations

import logging
import math
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

import numpy as np

from padres_analytics.detect.registry import MetricSpec
from padres_analytics.detect.sql import fmt_name, ordinal, resolve_table

if TYPE_CHECKING:
    import duckdb

logger = logging.getLogger(__name__)

_SD_TEAM_BREF = "SDP"

ScopeTier = Literal["franchise_record", "first_since", "statcast_era_best", "season_best"]


@dataclass
class ScopeResult:
    """Outcome of the franchise scope evaluator for one player/metric pair."""

    tier: ScopeTier
    framing: str
    prior_holder: str | None = None
    prior_year: int | None = None


def evaluate_franchise_scope(
    conn: duckdb.DuckDBPyConnection,
    metric: MetricSpec,
    player_id: int,
    player_name: str,
    focal_value: float,
    year: int,
    base_framing: str,
) -> ScopeResult:
    """Select the strongest provable franchise-scope framing for a Padre's metric value.

    Queries the Statcast table joined to bwar_player_seasons for other SDP seasons
    that matched or beat the value. Tiers (strongest to weakest):
      1. franchise_record — no other SDP season in the table matched it
      2. first_since      — last matched in an earlier season, by another player
      3. season_best      — no franchise claim (a teammate this season or the
                            player himself last matched it, or the query failed)

    Args:
        conn: DB connection with hist attached.
        metric: Metric specification (provides table, value_expr, filter_sql).
        player_id: MLBAM ID of the focal (Padre) player.
        player_name: Humanized name.
        focal_value: The focal player's metric value.
        year: Current metric year.
        base_framing: Fallback framing from the lens (used as season_best text).

    Returns:
        ScopeResult with the strongest provable tier and its framing string.
    """
    src = resolve_table(conn, metric.table)
    value_expr = metric.derived_expr if metric.derived_expr else metric.value_col
    where = f"AND ({metric.filter_sql})" if metric.filter_sql else ""

    try:
        return _query_franchise_scope(
            conn=conn,
            src=src,
            value_expr=value_expr,
            where=where,
            metric=metric,
            player_id=player_id,
            player_name=player_name,
            focal_value=focal_value,
            year=year,
            base_framing=base_framing,
        )
    except Exception as exc:
        logger.debug(
            "conjunction.evaluate_franchise_scope: query failed metric=%s player=%s: %s",
            metric.id,
            player_name,
            exc,
        )
        return ScopeResult(tier="season_best", framing=base_framing)


def _query_franchise_scope(
    *,
    conn: duckdb.DuckDBPyConnection,
    src: str,
    value_expr: str,
    where: str,
    metric: MetricSpec,
    player_id: int,
    player_name: str,
    focal_value: float,
    year: int,
    base_framing: str,
) -> ScopeResult:
    """Execute the franchise-scope query. Raises on DB errors (caller catches)."""
    # Every other SDP season through ``year`` that matched or beat this value,
    # newest first. Only the focal player-season is excluded: his own earlier
    # years and this year's teammates can both disprove a claim.
    at_least = ">=" if metric.direction == "higher" else "<="
    latest = conn.execute(
        f"""
        SELECT s.{metric.name_col}, s.{metric.year_col}, s.{metric.id_col}
        FROM {src} s
        JOIN hist.bwar_player_seasons b
          ON s.{metric.id_col} = b.mlb_id
         AND s.{metric.year_col} = b.year_id
        WHERE b.team_id = ?
          AND s.{metric.year_col} <= ?
          AND NOT (s.{metric.id_col} = ? AND s.{metric.year_col} = ?)
          AND {value_expr} {at_least} ?
          {where}
        ORDER BY s.{metric.year_col} DESC, (s.{metric.id_col} = ?) DESC,
                 s.{metric.id_col}
        LIMIT 1
        """,
        [_SD_TEAM_BREF, year, player_id, year, focal_value, player_id],
    ).fetchone()

    if latest is None:
        framing = _franchise_record_framing(player_name, focal_value, metric)
        return ScopeResult(tier="franchise_record", framing=framing)

    anchor_name, anchor_year = fmt_name(str(latest[0])), int(latest[1])
    # A teammate got there this season, or he was the last to do it himself:
    # neither "first since" nor "best" is true, so keep the lens framing.
    if anchor_year == year or latest[2] == player_id:
        return ScopeResult(tier="season_best", framing=base_framing)

    framing = _first_since_framing(player_name, focal_value, metric, anchor_name, anchor_year)
    return ScopeResult(
        tier="first_since",
        framing=framing,
        prior_holder=anchor_name,
        prior_year=anchor_year,
    )


def _franchise_record_framing(player_name: str, value: float, metric: MetricSpec) -> str:
    val_str = f"{value:{metric.value_format}}"
    if metric.unit:
        val_str = f"{val_str} {metric.unit}"
    scope = _coverage_phrase(metric.coverage)
    best = "best"
    if metric.is_percentile:
        best, val_str = "highest", ordinal(value)
    return f"{player_name} has the {best} {metric.display_label} of any Padre {scope} ({val_str})"


def _coverage_phrase(coverage: str) -> str:
    """Render a coverage tag into clean prose (e.g. 'since_2015' -> 'since 2015').

    Args:
        coverage: A metric coverage tag.

    Returns:
        Human-readable scope phrase, never starting with a dangling article.
    """
    mapping = {
        "since_2015": "in the Statcast era (since 2015)",
        "statcast_era": "in the Statcast era",
        "franchise_1969": "in franchise history",
        "mlb_all": "",
    }
    if coverage in mapping:
        return mapping[coverage]
    if coverage.startswith("since_"):
        return f"since {coverage.removeprefix('since_')}"
    return coverage.replace("_", " ")


def _first_since_framing(
    player_name: str,
    value: float,
    metric: MetricSpec,
    prior_holder: str,
    prior_year: int,
) -> str:
    val_str = f"{value:{metric.value_format}}"
    if metric.unit:
        val_str = f"{val_str} {metric.unit}"
    feat = f"achieve {val_str} in {metric.label}"
    if metric.is_percentile:
        feat = f"rank in the {ordinal(value)} percentile or better in {metric.label}"
    return f"{player_name} is the first Padre since {prior_holder} ({prior_year}) to {feat}"


# ── Conjunction grouper ───────────────────────────────────────────────────────


@dataclass
class ConjunctionGroup:
    """A player with 2+ distinct metrics firing — a multi-metric story."""

    player_id: int
    player_name: str
    hits: list  # list[_Hit]; avoid circular import, typed as list
    metric_ids: list[str]
    combined_framing: str
    combined_rarity: float


# A conjunction is only interesting when its members measure *different* things.
# Exit velocity, max EV and hard-hit% are three names for one skill: chaining them
# manufactures a guaranteed-unique claim out of a single underlying trait, and the
# geometric-mean rarity treats correlated marks as if they were independent.
# One member per family, so "elite at X and Y" means two genuinely separate things.
_METRIC_FAMILIES: tuple[tuple[str, tuple[str, ...]], ...] = (
    # Checked before expected_outcome: a *gap* between expected and actual is a
    # residual, not the skill proxy the expected stat itself is.
    ("luck_residual", ("gap_woba", "gap_", "_gap", "era_fip", "woba_minus")),
    ("expected_outcome", ("xba", "xslg", "xwoba", "est_woba", "xiso", "xera")),
    ("contact_quality", ("exit_velocity", "max_ev", "hard_hit", "barrel", "brl", "sweet_spot")),
    ("swing", ("bat_speed", "swing_length", "squared_up", "blast")),
    ("discipline", ("chase", "whiff", "k_percent", "bb_percent", "zone_contact", "swing_rate")),
    ("speed", ("sprint_speed", "baserunning", "steal")),
    ("defense", ("oaa", "arm_strength", "arm_value", "range", "framing", "pop_time")),
    ("power_output", ("home_run", "_hr", "slg", "iso")),
    ("velocity", ("fastball_velo", "release_speed", "spin")),
    ("pitch_mix", ("pitch_mix", "new_pitch")),
)

# More than this and a card stops being a story and becomes a stat dump.
MAX_CONJUNCTION_MEMBERS = 3

# Membership threshold, fixed in advance. Deriving the cut from the subject's own
# weakest percentile makes his membership true by construction and turns the peer
# count into an artifact of where the line was drawn — a conventional top-10% cut
# is a claim about the player instead.
CONJUNCTION_PERCENTILE_CUT = 0.90

# Luck residuals (xwOBA-wOBA, ERA-FIP) are not skills — they are what's left after
# skill is accounted for. "Elite fielder who has also been unlucky at the plate"
# joins a talent to a coincidence, which is why such pairs read as noise. A
# conjunction is a claim about a player, so its members must all be skills.
_RESIDUAL_FAMILIES: frozenset[str] = frozenset({"luck_residual"})


def is_skill_metric(metric_id: str) -> bool:
    """True when a metric measures a skill rather than a luck residual."""
    return metric_family(metric_id) not in _RESIDUAL_FAMILIES


def metric_family(metric_id: str) -> str:
    """Coarse family for a metric id — correlated metrics share one.

    Args:
        metric_id: A registry or discovered metric id (e.g. ``pctl_B_max_ev``).

    Returns:
        The family name, or the metric id itself when it matches none (an
        unmatched metric is treated as its own family — never silently merged).
    """
    # Strip any split suffix first. ``swing_rate__zone_bucket:heart`` and
    # ``swing_rate__pitch_class:breaking`` are the same skill measured in two
    # situations — treating them as separate families let a conjunction claim a
    # player was elite at two things when it was one thing counted twice.
    lowered = metric_id.split("__", 1)[0].lower()
    for family, needles in _METRIC_FAMILIES:
        if any(n in lowered for n in needles):
            return family
    return metric_id


def mark_percentiles(hit: Any) -> dict[int, float]:
    """Every player's percentile on the hit's own leaderboard, 0 to 100, 100 best.

    A Savant percentile column is its own answer; any other metric is the share of
    the leaderboard the player beats. Admission, the printed rank and the peer count
    all read this, so a card cannot name a hitter its own count leaves out.
    """
    rows = hit.leaderboard
    if hit.metric.is_percentile:
        return {pid: float(v) for pid, _, v in rows}
    ordered, n = sorted(v for _, _, v in rows), len(rows)
    if hit.metric.direction == "higher":
        return {pid: 100.0 * bisect_left(ordered, v) / n for pid, _, v in rows}
    return {pid: 100.0 * (n - bisect_right(ordered, v)) / n for pid, _, v in rows}


def players_at_cut(hit: Any, cut: float = CONJUNCTION_PERCENTILE_CUT) -> set[int]:
    """Players in the printed top share on one metric."""
    return {pid for pid, pct in mark_percentiles(hit).items() if pct >= 100.0 * cut}


def find_conjunctions(hits: list) -> list[ConjunctionGroup]:
    """Group _Hit objects by player; return groups with 2+ distinct metrics.

    Only marks inside the printed cut count: the lenses fire from the top 20%, and a
    card that says "top 10%" cannot be built from those.

    Combined rarity is the geometric mean of individual lens rarities — a
    pessimistic estimate that ensures conjunctions don't inflate weak singles.

    Args:
        hits: List of _Hit objects from a scan run.

    Returns:
        List of ConjunctionGroup objects, sorted by combined_rarity descending.
    """
    from collections import defaultdict

    by_player: dict[int, list] = defaultdict(list)
    for hit in hits:
        by_player[hit.player_id].append(hit)

    groups: list[ConjunctionGroup] = []
    for pid, player_hits in by_player.items():
        # One hit per *family* (best rarity), not per metric — see _METRIC_FAMILIES.
        best_per_family: dict[str, Any] = {}
        for h in player_hits:
            if not is_skill_metric(h.metric.id) or pid not in players_at_cut(h):
                continue
            fam = metric_family(h.metric.id)
            if (
                fam not in best_per_family
                or h.lens_result.rarity > best_per_family[fam].lens_result.rarity
            ):
                best_per_family[fam] = h

        if len(best_per_family) < 2:
            continue

        # Strongest few, so the claim stays legible and the independence
        # assumption behind the geometric mean stays defensible.
        selected = sorted(
            best_per_family.values(),
            key=lambda h: h.lens_result.rarity,
            reverse=True,
        )[:MAX_CONJUNCTION_MEMBERS]

        rarities = [h.lens_result.rarity for h in selected]
        combined = math.prod(rarities) ** (1.0 / len(rarities))

        player_name = player_hits[0].player_name
        feat_parts = [h.lens_result.framing for h in selected[:3]]
        combined_framing = f"{player_name}: " + " | ".join(feat_parts)

        groups.append(
            ConjunctionGroup(
                player_id=pid,
                player_name=player_name,
                hits=selected,
                metric_ids=[h.metric.id for h in selected],
                combined_framing=combined_framing,
                combined_rarity=combined,
            )
        )

    groups.sort(key=lambda g: g.combined_rarity, reverse=True)
    return groups


def count_players_meeting_all(
    hits: list, cut: float = CONJUNCTION_PERCENTILE_CUT
) -> tuple[int, int] | None:
    """Count MLB players in the top ``cut`` of *every* member metric.

    This is what earns a "one of N players" claim. The threshold is
    **pre-registered** (a conventional top-10% cut), not read off the focal
    player's own value: a cut fitted to the subject makes his membership true by
    construction and turns the count into an artifact of where the line was
    drawn. It reads the leaderboards the hits were ranked on, so a split, a window
    or a park adjustment counts the same population it names.

    Args:
        hits: Member _Hit objects (one per family).
        cut: Percentile cut in (0, 1); 0.90 means top 10%.

    Returns:
        ``(qualifying_players, population_size)``, the population being players on
        every member leaderboard, or None when the members span years; callers must
        then fall back to framing that asserts no uniqueness.
    """
    if len(hits) < 2:
        return None
    if len({h.metric_year for h in hits}) != 1:
        logger.debug("conjunction.count: members span years; no uniqueness claim")
        return None
    meeting = set.intersection(*(players_at_cut(h, cut) for h in hits))
    population = set.intersection(*({pid for pid, _, _ in h.leaderboard} for h in hits))
    return len(meeting), len(population)


# Two marks "go together" when the league's other players say so: a rank correlation this
# large that is also this many standard errors from zero.
MIN_LINK = 0.20
LINK_Z = 3.0


@dataclass(frozen=True)
class MarkLink:
    """Whether a player's marks usually go together, and what a mark not used to pick him says."""

    kind: Literal["separate", "linked", "linked_third_agrees", "linked_third_disagrees"]
    correlation: float
    expected_by_chance: float
    third_id: str | None = None
    third_label: str | None = None
    third_percentile: float | None = None
    third_expected: float | None = None
    # Share of the league at or above him on all the marks together. Only with a third measure of
    # the skill, on the card or agreeing: two lucky marks and nothing else look the same.
    together_tail: float | None = None
    # Ways to pick this many marks from the measures linked to them: his best ones made the card.
    ways_to_pick: int = 1

    def sentence(self) -> str:
        """Plain reading. A shared cause is at most plausible: one season cannot verify it."""
        if self.kind == "separate":
            return (
                "Around the league these marks show little link, so read them as separate "
                "marks from one player, not one cause."
            )
        base = "Players with one of these marks usually have the other."
        if self.kind == "linked":
            return f"{base} No other mark on file can check for a shared cause."
        seen = (
            f"{self.third_label}, which was not used to pick him, is at the "
            f"{ordinal(self.third_percentile or 0)} percentile where the other marks point to "
            f"about the {ordinal(self.third_expected or 0)}"
        )
        if self.kind == "linked_third_agrees":
            return f"{base} {seen}, so a shared cause is plausible but not verified."
        return f"{base} But {seen}, so the marks may be a good stretch, not one skill."


def link_marks(hits: list, boards: list) -> MarkLink | None:
    """Judge a card's marks against the rest of the league and one mark it did not use.

    The third mark comes from another family and is chosen by how well it tracks every
    member among the *other* players, so the subject's own value cannot influence which
    one is asked. Its expected value is their regression, read at his marks.

    Args:
        hits: Member _Hit objects.
        boards: Objects with ``metric`` and ``leaderboard`` for the other metrics that season.

    Returns:
        The reading, or None when too few players share the member leaderboards.
    """
    from statistics import NormalDist

    import pandas as pd

    norm = NormalDist()
    pid = hits[0].player_id
    marks = [mark_percentiles(h) for h in hits]
    shared = sorted(set.intersection(*(set(m) for m in marks)) - {pid})
    if len(shared) < 50:
        return None

    def scores(m: dict[int, float], pids: list[int]) -> np.ndarray:
        """Normal scores of the league's players, with the subject's own last."""
        league = np.array([m[p] for p in pids])
        ranks = (pd.Series(league).rank() - 0.5) / len(league)
        z = [norm.inv_cdf(float(q)) for q in ranks]
        below = (np.sum(league < m[pid]) + 0.5 * np.sum(league == m[pid]) + 0.5) / (len(league) + 1)
        return np.append(z, norm.inv_cdf(float(below)))

    def weakest(a: np.ndarray, others: list[np.ndarray]) -> float:
        """Smallest correlation with the others, 0 when any is not clearly there."""
        r = [float(np.corrcoef(a[:-1], b[:-1])[0, 1]) for b in others]
        clear = all(v >= MIN_LINK and v * math.sqrt(len(a) - 1) >= LINK_Z for v in r)
        return min(r) if clear else 0.0

    z = [scores(m, shared) for m in marks]
    r = min(float(np.corrcoef(a[:-1], b[:-1])[0, 1]) for i, a in enumerate(z) for b in z[:i])
    chance = len(shared) * math.prod(
        sum(m[p] >= 100.0 * CONJUNCTION_PERCENTILE_CUT for p in shared) / len(shared) for m in marks
    )
    if not all(weakest(a, z[:i]) for i, a in enumerate(z) if i):
        return MarkLink("separate", round(r, 2), round(chance, 1))
    used = {metric_family(h.metric.id) for h in hits}
    best: tuple[float, Any, list[np.ndarray]] | None = None
    linked = set(used)
    for board in boards:
        family, pct = metric_family(board.metric.id), mark_percentiles(board)
        pids = [p for p in shared if p in pct]
        if family in used or family in _RESIDUAL_FAMILIES or pid not in pct or len(pids) < 50:
            continue
        columns = [scores(m, pids) for m in (*marks, pct)]
        strength = weakest(columns[-1], columns[:-1])
        if strength:
            linked.add(family)
        if strength and (best is None or strength > best[0]):
            best = (strength, board, columns)

    def together(columns: list[np.ndarray]) -> float:
        mean = np.mean(columns, axis=0)
        return float(np.sum(mean >= mean[-1])) / len(mean)

    ways = math.comb(len(linked), len(used))
    if best is None:
        return MarkLink(
            "linked",
            round(r, 2),
            round(chance, 1),
            together_tail=together(z) if len(z) > 2 else None,
        )
    _, board, columns = best
    x, y = np.column_stack(columns[:-1]), columns[-1]
    beta = np.linalg.lstsq(x[:-1], y[:-1], rcond=None)[0]
    expected = float(x[-1] @ beta)
    # Nearer to what a shared cause predicts than to an average player.
    agrees = bool(y[-1] > expected / 2)
    return MarkLink(
        "linked_third_agrees" if agrees else "linked_third_disagrees",
        round(r, 2),
        round(chance, 1),
        board.metric.id,
        board.metric.label,
        math.floor(mark_percentiles(board)[pid]),
        math.floor(100 * norm.cdf(expected)),
        together(columns) if agrees else None,
        ways,
    )
