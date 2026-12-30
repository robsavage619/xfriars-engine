"""Scout for leads — a broad, ranked net that points Claude at what's worth exploring.

This is deliberately NOT the discovery engine. ``discover`` produces finished,
gated, reconciled *stories* from four lenses. ``scout`` casts a wider net at a
lower bar across more dimensions and emits **leads**: short, ranked observations,
each with a suggested exploration prompt. A lead is raw material — the reasoning
and the actual story stay with Claude Code.

The breadth is the point; the discipline keeps it from being noise — leads only
cover **available** players (no IL bats), require an adequate sample, and are
ranked so the strongest float to the top. The digest seeds a session's context
and feeds the app's "Leads" lane (click a lead -> ask Claude to build it).

Two sources share the ranking: the engine's open candidates in
``stat_candidates`` (headline and score read as stored) and the scout's own
checks below. Both are scored on the ``detect.interest`` scale.
"""

from __future__ import annotations

import json
import logging
import os
import statistics
from dataclasses import dataclass
from datetime import date

import duckdb

from padres_analytics.detect.angles import (
    _APPROACH_PA_PRIOR,
    _POWER_ATTEMPTS_PRIOR,
    _z_tail,
    available_roster_ids,
    reliability,
)
from padres_analytics.detect.interest import score_signal
from padres_analytics.detect.sql import season_vs_career_ops
from padres_analytics.storage.coverage import STALE_AFTER, expected_through

_MIN_PA = 100  # adequate sample before a per-player lead is worth raising
_OPS_LEAD = 0.060  # OPS pts off career to raise a "having an unusual year" lead
_LUCK_LEAD = 0.025  # |wOBA - xwOBA| to raise a luck lead
_TAIL = 12  # percentile within this of either tail is an approach/contact lead
_MAX_CANDIDATES = 10  # strongest engine candidates that join the scout's lane

logger = logging.getLogger(__name__)

# Every kind the scout emits. The Board uses this to tell scout leads from the
# engine-candidate leads that share its lane.
SCOUT_KINDS = frozenset(
    {"down_year", "up_year", "luck", "mover", "approach", "contact", "team", "engine"}
)

# Savant percentile columns a hitter can move on, with the label a lead prints.
# arm_strength is left out: it is measured on throws from the position played,
# so a move to first base reads as a collapse.
_MOVER_METRICS = {
    "xwoba": "xwOBA",
    "xba": "xBA",
    "xslg": "xSLG",
    "brl_percent": "barrel rate",
    "exit_velocity": "exit velocity",
    "max_ev": "max exit velocity",
    "hard_hit_percent": "hard-hit rate",
    "k_percent": "strikeout rate",
    "bb_percent": "walk rate",
    "whiff_percent": "whiff rate",
    "chase_percent": "chase rate",
    "sprint_speed": "sprint speed",
    "oaa": "outs above average",
    "bat_speed": "bat speed",
    "squared_up_rate": "squared-up rate",
    "swing_length": "swing length",
}
_MOVER_Z = 1.5  # SDs past normal year-to-year drift before a move is a lead
_MOVER_MIN_HISTORY = 30  # past player-seasons needed to size a metric's drift
_MOVER_MIN_CASES = 30  # past movers needed to say how much of a move sticks


@dataclass(frozen=True)
class Lead:
    """One ranked thing worth exploring — a prompt for Claude, not a finished story."""

    subject: str
    kind: str  # one of SCOUT_KINDS; the daily run's leads use the detector name
    headline: str  # the observation, one line
    explore: str  # a suggested exploration prompt for Claude Code
    interest: float  # 0..1 from detect.interest, the same scale as candidates and angles
    claim: str = ""  # stable identity of the claim; empty means "read it off the headline"


def _ops_career(
    conn: duckdb.DuckDBPyConnection, pid: int, season: int
) -> tuple[float, float] | None:
    """(current-season OPS, PA-weighted career OPS) or None when history is thin."""
    try:
        rows = conn.execute(
            "SELECT season, pa, ab, obp, slg FROM player_season_batting WHERE player_id = ?",
            [pid],
        ).fetchall()
    except duckdb.CatalogException:
        return None
    return season_vs_career_ops(rows, season)


def _league_spreads(conn: duckdb.DuckDBPyConnection, season: int) -> tuple[float, float]:
    """(luck-gap sd in points of wOBA, OPS-vs-career sd) across the league.

    The yardsticks a lead's effect is measured against. Either is 0.0 when its
    table cannot supply one, which scores the lead as unmeasured, not as rare.
    """
    gap = conn.execute(
        f"SELECT STDDEV_POP(woba - est_woba) * 1000 FROM statcast_batting_expected "
        f"WHERE pa >= {_MIN_PA} AND year = ?",
        [season],
    ).fetchone()
    try:
        ops = conn.execute(
            f"""
            WITH cur AS (
                SELECT player_id,
                       SUM(pa * TRY_CAST(obp AS DOUBLE)) / SUM(pa)
                       + SUM(ab * TRY_CAST(slg AS DOUBLE)) / SUM(ab) AS o
                FROM player_season_batting
                WHERE season = ? AND pa > 0 AND ab > 0
                  AND TRY_CAST(obp AS DOUBLE) IS NOT NULL AND TRY_CAST(slg AS DOUBLE) IS NOT NULL
                GROUP BY player_id
                HAVING SUM(pa) >= {_MIN_PA}
            ), career AS (
                SELECT player_id,
                       SUM(pa * TRY_CAST(obp AS DOUBLE)) / SUM(pa)
                       + SUM(ab * TRY_CAST(slg AS DOUBLE)) / SUM(ab) AS c
                FROM player_season_batting
                WHERE season < ? AND pa > 0 AND ab > 0
                  AND TRY_CAST(obp AS DOUBLE) IS NOT NULL AND TRY_CAST(slg AS DOUBLE) IS NOT NULL
                GROUP BY player_id
            )
            SELECT STDDEV_POP(cur.o - career.c) FROM cur JOIN career USING (player_id)
            """,
            [season, season],
        ).fetchone()
    except duckdb.CatalogException:
        ops = None
    return (
        float(gap[0]) if gap and gap[0] else 0.0,
        float(ops[0]) if ops and ops[0] else 0.0,
    )


def _prior(seasons: dict[int, float], year: int) -> float | None:
    """Mean of the up-to-three seasons before ``year``, or None with no history."""
    vals = [seasons[y] for y in (year - 1, year - 2, year - 3) if y in seasons]
    return sum(vals) / len(vals) if vals else None


def _runs_backwards(by: dict[int, dict[int, float]], season: int) -> bool:
    """True when players rank in the reverse of last season's order.

    Savant turned swing length's percentile around in 2026. Read as filed, every
    hitter's swing had changed.
    """
    pairs = [(s[season - 1], s[season]) for s in by.values() if season - 1 in s and season in s]
    if len(pairs) < _MOVER_MIN_HISTORY:
        return False
    last, this = zip(*pairs, strict=True)
    return len(set(last)) > 1 and len(set(this)) > 1 and statistics.correlation(last, this) < 0


def _movers(
    conn: duckdb.DuckDBPyConnection, season: int, eligible: dict[int, str]
) -> tuple[list[Lead], set[tuple[int, str]]]:
    """Leads for hitters who moved against their own history, one per player.

    A league-tail percentile says who is good, which a fan already knows. This
    asks the other question: who is different from himself. Each move is sized
    against how far players normally drift on that metric year to year, then
    shrunk by how much of a move that size has historically survived into the
    next season, so a jump in a sticky skill (sprint speed, whiff rate) outranks
    the same jump in one that half-regresses (xBA, barrel rate).

    Args:
        conn: Read connection.
        season: Season being scouted; calibration uses only earlier seasons.
        eligible: Available, adequately sampled hitters as ``{player_id: name}``.

    Returns:
        The leads, and the ``(player_id, metric)`` pairs that had a baseline to
        compare against, so the league-tail checks can skip what this covered.
    """
    cols = list(_MOVER_METRICS)
    try:
        rows = conn.execute(
            f"SELECT player_id, year, {', '.join(cols)} FROM statcast_batter_percentile_ranks "
            f"WHERE year <= ?",
            [season],
        ).fetchall()
    except duckdb.Error as exc:
        logger.warning("scout: mover leads unavailable: %s", exc)
        return [], set()

    moves: dict[int, list[tuple[float, str, float, float, float | None]]] = {}
    covered: set[tuple[int, str]] = set()
    kept_by_metric: dict[str, float | None] = {}
    tested = 0
    for i, col in enumerate(cols, start=2):
        by: dict[int, dict[int, float]] = {}
        for row in rows:
            # The 2026 zone is the challenge system's: chase from before it is another measure.
            if col == "chase_percent" and int(row[1]) < 2026 <= season:
                continue
            if row[i] is not None:
                by.setdefault(int(row[0]), {})[int(row[1])] = float(row[i])
        if _runs_backwards(by, season):
            logger.warning("scout: %s percentiles run backwards this season, not compared", col)
            continue

        drift: list[float] = []
        cases: list[tuple[float, float]] = []
        for seasons in by.values():
            for year, value in seasons.items():
                base = _prior(seasons, year)
                if base is None or year >= season:
                    continue
                drift.append(value - base)
                if year + 1 in seasons and year + 1 < season:
                    cases.append((value - base, seasons[year + 1] - base))
        if len(drift) < _MOVER_MIN_HISTORY:
            logger.info("scout: %s has %d past player-seasons, too few to size", col, len(drift))
            continue
        sd = statistics.pstdev(drift)
        if sd <= 0:
            continue
        kept = [after / move for move, after in cases if abs(move) >= _MOVER_Z * sd]
        kept_by_metric[col] = (
            min(1.0, max(0.0, statistics.median(kept))) if len(kept) >= _MOVER_MIN_CASES else None
        )

        for pid in eligible:
            seasons = by.get(pid, {})
            base = _prior(seasons, season)
            if base is None or season not in seasons:
                continue
            covered.add((pid, col))
            tested += 1
            z = (seasons[season] - base) / sd
            if abs(z) >= _MOVER_Z:
                moves.setdefault(pid, []).append(
                    (z, col, base, seasons[season], kept_by_metric[col])
                )

    # A metric too new to have a track record is shrunk like a typical one, and
    # the lead says its stickiness is unknown.
    known = [k for k in kept_by_metric.values() if k is not None]
    typical = statistics.median(known) if known else 0.5

    leads: list[Lead] = []
    for pid, found in moves.items():
        found.sort(key=lambda m: abs(m[0]) * (m[4] if m[4] is not None else typical), reverse=True)
        name = eligible[pid]
        top = found[:2]
        headline = f"{name}: " + ", ".join(
            f"{_MOVER_METRICS[col]} percentile {base:.0f} to {now:.0f}"
            for _, col, base, now, _ in top
        )
        sticks = "; ".join(
            f"{_MOVER_METRICS[col]} moves this size have kept about {kept:.0%} the next season"
            if kept is not None
            else f"{_MOVER_METRICS[col]} is too new a metric to know whether it sticks"
            for _, col, _, _, kept in top
        )
        linked = " Are these one adjustment or two?" if len(top) > 1 else ""
        z, _, base, now, kept = top[0]
        leads.append(
            Lead(
                name,
                "mover",
                headline,
                f"What changed for {name} against his own last three seasons? {sticks}.{linked}",
                score_signal(
                    "mover",
                    headline,
                    tail_p=_z_tail(z * (kept if kept is not None else typical), 1.0),
                    search_space=tested,
                    facts={"baseline": base, "current": now},
                ).score,
            )
        )
    return leads, covered


def _flags(conn: duckdb.DuckDBPyConnection, season: int) -> list[Lead]:
    """Every individual flag, unmerged: OPS-vs-career, luck, movers, tails, team."""
    ids = available_roster_ids(conn, season)
    if not ids:
        return []
    ph = ",".join("?" * len(ids))
    leads: list[Lead] = []

    # One pass over the available, adequately-sampled hitters.
    batters = conn.execute(
        f"SELECT player_id, player_name, woba, est_woba, pa FROM statcast_batting_expected "
        f"WHERE player_id IN ({ph}) AND pa >= {_MIN_PA} AND year = ?",
        [*ids, season],
    ).fetchall()
    pa_by = {int(b[0]): int(b[4]) for b in batters}
    gap_sd, ops_sd = _league_spreads(conn, season)

    def score(kind: str, headline: str, tail: float | None, n: int, **shape: float) -> float:
        return score_signal(kind, headline, tail_p=tail, search_space=n, facts=shape).score

    for pid, pname, woba_raw, xwoba_raw, pa_raw in batters:
        pid, name = int(pid), _short(pname)
        woba, xwoba, pa = float(woba_raw), float(xwoba_raw), int(pa_raw)
        r = reliability(pa)
        gap = woba - xwoba
        if abs(gap) >= _LUCK_LEAD:
            owed = round(gap * 1000)
            headline = (
                f"{name}: {'+' if owed > 0 else ''}{owed} pts wOBA vs expected "
                f"({_avg(woba)} / {_avg(xwoba)})"
            )
            leads.append(
                Lead(
                    name,
                    "luck",
                    headline,
                    f"Build a luck story on {name} — is the gap real or noise?",
                    score(
                        "luck",
                        headline,
                        _z_tail(abs(owed) * r, gap_sd),
                        len(batters),
                        gap_woba=gap,
                    ),
                )
            )
        oc = _ops_career(conn, pid, season)
        if oc:
            cur, career = oc
            d = cur - career
            if abs(d) >= _OPS_LEAD:
                kind = "down_year" if d < 0 else "up_year"
                headline = (
                    f"{name}: {cur:.3f} OPS, {abs(d) * 1000:.0f} pts "
                    f"{'below' if d < 0 else 'above'} his {career:.3f} career"
                )
                leads.append(
                    Lead(
                        name,
                        kind,
                        headline,
                        f"Why is {name} {'struggling' if d < 0 else 'breaking out'} "
                        f"relative to his norm?",
                        score(
                            kind,
                            headline,
                            _z_tail(d, ops_sd),
                            len(batters),
                            baseline=career,
                            current=cur,
                        ),
                    )
                )

    mover_leads, covered = _movers(conn, season, {int(b[0]): _short(b[1]) for b in batters})
    leads.extend(mover_leads)

    # Percentile extremes (approach + contact), only where the mover pass had no
    # baseline to compare against: a rookie's tail is news, a veteran's usual
    # tail is not. Mirrors detect_approach_outlier
    # and detect_power_outlier in angles.py at a lower bar — the reliability
    # weight per lead needs the same priors those detectors use, not the wOBA
    # default: chase is a swing-decision rate (stabilizes off PA, but on the
    # BB%-family prior, not wOBA's), and barrel is a contact-quality rate that
    # stabilizes off batted-ball events, not PA at all. Both were on the
    # unweighted default here, understating approach leads and overstating
    # contact leads (a batted-ball event is a fraction of a PA, so weighting
    # barrel rate by PA hands it more apparent sample than it has).
    try:
        pct_rows = conn.execute(
            f"""
            SELECT r.player_id, r.player_name, r.chase_percent, r.brl_percent, e.attempts
            FROM statcast_batter_percentile_ranks r
            LEFT JOIN statcast_batter_exitvelo_barrels e
              ON r.player_id = e.player_id AND r.year = e.year
            WHERE r.player_id IN ({ph}) AND r.year = ?
            """,
            [*ids, season],
        ).fetchall()
    except duckdb.CatalogException:
        pct_rows = []
    for pid, pname, chase, brl, bbe in pct_rows:
        if pid not in pa_by:
            continue
        name = _short(pname)
        for label, val, kind, verb, n, k in (
            (
                "chase",
                chase,
                "approach",
                "chasing" if (chase or 50) <= 50 else "controlling",
                pa_by[pid],
                _APPROACH_PA_PRIOR,
            ),
            (
                "barrel",
                brl,
                "contact",
                "barreling",
                # Falls back to PA only when the exitvelo table has no matching
                # row (a percentile without a batted-ball count behind it) —
                # never silently drops the lead for a missing join.
                int(bbe) if bbe is not None else pa_by[pid],
                _POWER_ATTEMPTS_PRIOR,
            ),
        ):
            col = "chase_percent" if label == "chase" else "brl_percent"
            if val is None or (pid, col) in covered:
                continue
            dist = abs(50 - float(val))
            if dist >= 50 - _TAIL:
                headline = f"{name}: {int(val)}th-percentile {label} rate"
                leads.append(
                    Lead(
                        name,
                        kind,
                        headline,
                        f"Explore {name}'s {label} — is this {verb} unusual for him?",
                        # Percentile shrunk toward the median by sample reliability.
                        score(
                            kind,
                            headline,
                            (50 - dist * reliability(n, k=k)) / 100,
                            len(pct_rows),
                        ),
                    )
                )

    # Team luck.
    team = conn.execute(
        f"SELECT SUM(woba*pa)/SUM(pa), SUM(est_woba*pa)/SUM(pa) FROM statcast_batting_expected "
        f"WHERE player_id IN ({ph}) AND pa >= 50 AND year = ?",
        [*ids, season],
    ).fetchone()
    if team and team[0] is not None:
        gap = round((float(team[0]) - float(team[1])) * 1000)
        if abs(gap) >= 8:
            headline = f"Team: {'+' if gap > 0 else ''}{gap} pts wOBA vs expected across the lineup"
            # A lineup mean varies less than one hitter, by root-n.
            team_sd = gap_sd / max(1, len(batters)) ** 0.5
            leads.append(
                Lead(
                    "Padres",
                    "team",
                    headline,
                    "Build the team luck story / state-of-the-lineup card.",
                    score("team", headline, _z_tail(gap, team_sd), 1, gap_woba=gap),
                )
            )

    return leads


def _candidate_leads(conn: duckdb.DuckDBPyConnection, season: int, today: date) -> list[Lead]:
    """Open engine candidates for ``season`` as leads, strongest first.

    The newest row per (detector, subject), superseded rows aside, speaks for
    that claim, so a rejected restatement never brings an older one back and a
    revived one is still read. A candidate about a
    player who is not available is dropped. Nothing is recomputed: the headline
    and score are the stored ones.
    """
    rows = conn.execute(
        """
        SELECT candidate_id, subject, as_of, facts_json, novelty_score, detector, claim_scope
        FROM (
            SELECT * FROM stat_candidates
            WHERE status != 'superseded' AND as_of <= ?
            QUALIFY ROW_NUMBER() OVER (
                PARTITION BY detector, COALESCE(subject, candidate_id)
                ORDER BY ingested_at DESC, as_of DESC, candidate_id
            ) = 1
        )
        WHERE status = 'new'
        ORDER BY novelty_score DESC, candidate_id
        """,
        [today],
    ).fetchall()
    if not rows:
        return []
    # A claim dated before the data reaches may no longer be true.
    cutoff = expected_through(conn, season, today) - STALE_AFTER

    available = set(available_roster_ids(conn, season))
    try:
        roster = {
            str(name): int(pid)
            for pid, name in conn.execute(
                "SELECT player_id, player_name FROM team_rosters"
            ).fetchall()
        }
    except duckdb.CatalogException:
        roster = {}
    names = {pid: name for name, pid in roster.items()}
    names.update(
        (int(pid), name)
        for pid, name in conn.execute(
            "SELECT player_id, player_name FROM statcast_batting_expected WHERE year = ?",
            [season],
        ).fetchall()
    )

    leads: list[Lead] = []
    subjects: set[str] = set()
    for candidate_id, key, as_of, raw, score, detector, scope in rows:
        payload = json.loads(raw)
        facts = payload.get("facts") or {}
        # ponytail: a payload with no season field is dated by as_of, so one
        # emitted after New Year drops out; store a season column if that bites.
        year = facts.get("metric_year") or facts.get("season") or facts.get("statcast_year")
        if int(year or as_of.year) != season or as_of < cutoff:
            continue

        pid = facts.get("padre_player_id") or facts.get("player_id")
        if pid is None:  # career keys carry the MLBAM id only in the subject
            pid = next((p for p in (key or "").split("|") if len(p) == 6 and p.isdigit()), None)
        name = next(
            (
                facts[k]
                for k in ("player_name", "padre_name", "leader_name", "lead_player")
                if facts.get(k)
            ),
            None,
        )
        if pid is None and name:
            pid = roster.get(name, 0)  # a named player off the roster is not available
        if pid is None:  # "leader" is a prospect or a rival club unless rostered
            pid = roster.get(facts.get("leader", ""))
        if pid is not None and int(pid) not in available:
            continue

        headline = payload.get("headline") or payload.get("framing")
        if not headline:
            logger.warning("scout: candidate %s has no headline, skipped", candidate_id)
            continue
        player = _short(names.get(int(pid)) or name) if pid is not None else ""
        subject = player or str(payload.get("title") or "Padres")
        explore = f"Dive candidate {candidate_id}: does the claim still hold?"
        if subject in subjects or len(subjects) < _MAX_CANDIDATES:
            subjects.add(subject)
            claim = f"{detector}|{key or candidate_id}|{scope}"
            leads.append(Lead(subject, "engine", str(headline), explore, float(score), claim))
    return leads


def by_subject_turns(leads: list[Lead]) -> list[Lead]:
    """Strongest first, but every subject's best claim before anyone's second."""
    seen: dict[str, int] = {}
    turns = []
    for lead in sorted(leads, key=lambda x: x.interest, reverse=True):
        turns.append((seen.get(lead.subject, 0), -lead.interest, len(turns), lead))
        seen[lead.subject] = seen.get(lead.subject, 0) + 1
    return [turn[-1] for turn in sorted(turns, key=lambda x: x[:3])]


def by_information() -> bool:
    """True when ``PADRES_RANKING=information`` asks for the challenger order."""
    return os.environ.get("PADRES_RANKING", "").strip().lower() == "information"


def in_order(conn: duckdb.DuckDBPyConnection, leads: list[Lead]) -> list[Lead]:
    """Leads in the order in use: strongest first by turns, or the challenger's."""
    if not by_information():
        return by_subject_turns(leads)
    from padres_analytics.detect.information import rank

    return [r.lead for r in rank(conn, leads)]


def scout(conn: duckdb.DuckDBPyConnection, season: int, *, as_of: date | None = None) -> list[Lead]:
    """Cast the net: every distinct claim, one turn per subject, strongest first.

    A down year, a contact move and a luck gap on the same hitter are separate
    claims that can each be read or dismissed; the ordering keeps one player from
    filling the top of the list.
    """
    found = _candidate_leads(conn, season, as_of or date.today()) + _flags(conn, season)
    return in_order(conn, found)


def digest(leads: list[Lead], as_of: date) -> str:
    """Render leads as a markdown digest — threads to pull, NOT stories.

    Each line is a flag for Claude to investigate with a deep dive (the
    `xfriars-deep-dive` skill): trends, splits, correlations, cross-validation.
    Never post a lead; post only what survives the dive.
    """
    head = (
        f"# xFriars leads — {as_of}\n\n"
        "_Ranked flags worth a deep dive. **These are starting points, not "
        "stories** — hand each to `xfriars-deep-dive` (trends, splits, "
        "correlations, sample discipline), and post only what survives. Available "
        "(non-IL) players only; sample-gated._\n\n"
    )
    if not leads:
        return head + "_Nothing clears the bar right now._\n"
    lines = [
        f"{i}. **{lead.headline}.**\n   -> dig: {lead.explore}" for i, lead in enumerate(leads, 1)
    ]
    return head + "\n".join(lines) + "\n"


def _short(name: str | None) -> str:
    if not name:
        return ""
    return name.split(",", 1)[0].strip() if ", " in (name or "") else name


def _avg(v: float) -> str:
    return f"{v:.3f}".lstrip("0")
