"""Pitching-change detectors: fastball velocity, pitch mix, and new pitches.

Each asks whether a pitcher's last three outings differ from his own earlier
outings this season. The unit of observation is the game (one mean or usage
share per outing), so game-to-game noise sets the yardstick rather than pooled
pitches. The test is an exact permutation test over game labels: with three
recent games its smallest possible p is 1/C(n, 3), so the resolution limit is
honest instead of assumed away. Small samples are handled by that test and by
minimum-games floors rather than a shrinkage prior, because there is no league
cohort of per-window changes to shrink toward.

Every detector runs one test per pitcher and then applies Benjamini-Hochberg
within its metric family (``metric_family``): fastball velocity is the
``velocity`` family, the mix and new-pitch detectors share ``pitch_mix``. Each
candidate carries :class:`RarityEvidence` (``tail_p`` is the adjusted p,
``search_space`` the number of tests in the family run).

Coverage: Statcast, 2015 onward, enforced in SQL. Claims are scoped
``since_2015`` and about the pitcher, not about his time with the Padres.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import date
from itertools import combinations
from typing import TYPE_CHECKING

from padres_analytics.detect.base import register
from padres_analytics.detect.candidates import (
    ChartDataset,
    Column,
    RarityEvidence,
    StatCandidate,
    make_candidate_id,
)
from padres_analytics.detect.conjunction import metric_family
from padres_analytics.detect.lenses import bh_surviving_indices
from padres_analytics.detect.sql import available_padre_ids, fmt_name

if TYPE_CHECKING:
    import duckdb

logger = logging.getLogger(__name__)

STATCAST_FIRST_YEAR = 2015
RECENT_GAMES = 3
MIN_BASELINE_GAMES = 5
MAX_BASELINE_GAMES = 20
MIN_FB_PER_GAME = 10
MIN_PITCHES_PER_GAME = 15
VELO_GATE_MPH = 1.0
MIX_GATE_POINTS = 10
MIX_MIN_SHARE = 0.05
P_FLOOR = 0.10
NEW_PITCH_MAX_BASELINE_SHARE = 0.01
NEW_PITCH_MIN_RECENT = 15
NEW_PITCH_MIN_GAMES = 2
FASTBALLS = ("FF", "SI")

PITCH_NAMES = {
    "FF": "four-seam fastball",
    "SI": "sinker",
    "FC": "cutter",
    "SL": "slider",
    "ST": "sweeper",
    "SV": "slurve",
    "CU": "curveball",
    "KC": "knuckle curve",
    "CH": "changeup",
    "FS": "splitter",
    "KN": "knuckleball",
    "FA": "fastball",
    "EP": "eephus",
}


@dataclass
class _Game:
    game_pk: int
    game_date: date
    counts: dict[str, int]
    velo: dict[str, float]

    @property
    def total(self) -> int:
        return sum(self.counts.values())


def _fdr_config() -> tuple[float, str]:
    """``(alpha, mode)`` from the scan registry; advisory 0.05 if it cannot load."""
    try:
        from padres_analytics.detect.registry import load_registry

        cfg = load_registry().scan
        return cfg.fdr_alpha, cfg.fdr_mode
    except Exception as exc:
        logger.warning("pitching_change: scan config unavailable, using advisory 0.05: %s", exc)
        return 0.05, "advisory"


def load_games(
    conn: duckdb.DuckDBPyConnection, season: int, as_of: date, pitcher_ids: set[int]
) -> tuple[dict[int, list[_Game]], dict[int, str]]:
    """Per-pitcher game lines (regular season, Statcast era), oldest first."""
    if not pitcher_ids:
        return {}, {}
    ids = ",".join(str(int(i)) for i in pitcher_ids)
    rows = conn.execute(
        f"""
        SELECT pitcher_id, ANY_VALUE(pitcher_name), game_pk, MIN(game_date), pitch_type,
               COUNT(*), AVG(release_speed)
        FROM statcast_pitches
        WHERE season = ? AND game_date <= ?
          AND COALESCE(game_type, 'R') = 'R'
          AND EXTRACT(YEAR FROM game_date) >= {STATCAST_FIRST_YEAR}
          AND pitch_type IS NOT NULL AND pitcher_id IN ({ids})
        GROUP BY pitcher_id, game_pk, pitch_type
        """,
        [season, as_of],
    ).fetchall()
    games: dict[tuple[int, int], _Game] = {}
    names: dict[int, str] = {}
    for pid, name, gpk, gdate, ptype, n, v in rows:
        names[int(pid)] = fmt_name(str(name)) if name else str(pid)
        g = games.setdefault((int(pid), int(gpk)), _Game(int(gpk), gdate, {}, {}))
        g.counts[str(ptype)] = int(n)
        if v is not None:
            g.velo[str(ptype)] = float(v)
    out: dict[int, list[_Game]] = {}
    for (pid, _), g in games.items():
        out.setdefault(pid, []).append(g)
    for lst in out.values():
        lst.sort(key=lambda g: (g.game_date, g.game_pk))
    return out, names


def permutation_p(baseline: list[float], recent: list[float]) -> float:
    """Exact two-sided permutation p for recent-minus-baseline mean difference."""
    k, n = len(recent), len(baseline) + len(recent)
    allv = baseline + recent
    total = sum(allv)
    observed = abs(sum(recent) / k - sum(baseline) / (n - k))
    hits = count = 0
    for idx in combinations(range(n), k):
        s = sum(allv[i] for i in idx)
        stat = abs(s / k - (total - s) / (n - k))
        count += 1
        if stat >= observed - 1e-9:
            hits += 1
    return hits / count


def _split(games: list[_Game]) -> tuple[list[_Game], list[_Game]] | None:
    if len(games) < RECENT_GAMES + MIN_BASELINE_GAMES:
        return None
    return games[-(RECENT_GAMES + MAX_BASELINE_GAMES) : -RECENT_GAMES], games[-RECENT_GAMES:]


@dataclass
class _Test:
    pid: int
    name: str
    p: float
    facts: dict[str, str | int | float]
    headline: str
    series: list[tuple[str, float]]
    value_label: str
    unit: str
    hero_value: str
    hero_label: str


CURRENT_DAYS = 14


def _tense(last: _Game, as_of: date, now: str, then: str) -> tuple[str, str]:
    """Verb and span for a window: present while it is current, past once the season is over."""
    if (as_of - last.game_date).days <= CURRENT_DAYS:
        return now, ""
    return then, " of the season"


def _bh_filter(tests: list[_Test], family: str) -> list[_Test]:
    """Benjamini-Hochberg within the family, honouring the registry's fdr_mode."""
    alpha, mode = _fdr_config()
    if mode == "off" or not tests:
        return tests
    keep = bh_surviving_indices([1.0 - t.p for t in tests], alpha)
    logger.info(
        "pitching_change: BH family=%s mode=%s alpha=%.3f tested=%d survivors=%d",
        family,
        mode,
        alpha,
        len(tests),
        len(keep),
    )
    if mode == "advisory":
        return tests
    return [t for i, t in enumerate(tests) if i in keep]


def _candidate(
    detector: str,
    metric_id: str,
    t: _Test,
    season: int,
    as_of: date,
    tested: int,
    source_table: str = "statcast_pitches",
) -> StatCandidate:
    family = metric_family(metric_id)
    facts = {
        **t.facts,
        "padre_player_id": t.pid,
        "player_name": t.name,
        "p_value": round(t.p, 4),
        "tests_in_family": tested,
        "fdr_family": family,
        "season": season,
    }
    dataset = ChartDataset(
        title=t.name.upper(),
        subtitle=f"{season} · {t.value_label} by outing",
        as_of=as_of,
        columns=[
            Column(key="game", label="Game", role="temporal"),
            Column(key="value", label=t.value_label, role="measure", unit=t.unit),
        ],
        rows=[[d, round(v, 1)] for d, v in t.series],
        hero={"value": t.hero_value, "label": t.hero_label},
        framing=t.headline,
        source="Baseball Savant",
        headline=t.headline,
        claim_scope="since_2015",
        facts=facts,
    )
    subject = f"SDP|{detector}|{t.pid}|{season}"
    cid = make_candidate_id(detector, subject, dataset.model_dump(mode="json"))
    return StatCandidate(
        candidate_id=cid,
        detector=detector,
        subject=subject,
        as_of=as_of,
        category="season",
        payload_kind="dataset",
        facts_json=dataset.model_dump(mode="json"),
        provenance_json=[{"source_table": source_table, "as_of": str(as_of)}],
        coverage_window=f"{season}-{season}",
        claim_scope="since_2015",
        novelty_score=0.0,
        rarity_evidence=RarityEvidence(
            kind="contrast", tail_p=t.p, population=tested, search_space=max(1, tested)
        ),
    )


def _subjects(
    conn: duckdb.DuckDBPyConnection, season: int, as_of: date
) -> tuple[dict[int, list[_Game]], dict[int, str]]:
    ids = available_padre_ids(conn, season)
    return load_games(conn, season, as_of, ids)


class FastballVeloChangeDetector:
    """A pitcher's last three outings against his own earlier fastball velocity."""

    name = "fastball_velo_change"

    def run(self, conn: duckdb.DuckDBPyConnection, as_of: date) -> list[StatCandidate]:
        """Emit velocity moves of at least 1 mph that survive the family correction."""
        season = as_of.year
        games_by, names = _subjects(conn, season, as_of)
        tests: list[tuple[_Test, float]] = []
        for pid, games in games_by.items():
            test = self._test(pid, names[pid], games, as_of)
            if test is not None:
                tests.append(test)
        only = [t for t, _ in tests]
        kept = {id(t) for t in _bh_filter(only, metric_family("fastball_velo_change"))}
        return [
            _candidate(self.name, "fastball_velo_change", t, season, as_of, len(only))
            for t, delta in tests
            if id(t) in kept and abs(delta) >= VELO_GATE_MPH and t.p <= P_FLOOR
        ]

    @staticmethod
    def _test(pid: int, name: str, games: list[_Game], as_of: date) -> tuple[_Test, float] | None:
        kind_counts = {k: sum(g.counts.get(k, 0) for g in games) for k in FASTBALLS}
        ptype = max(kind_counts, key=lambda k: kind_counts[k])
        valid = [g for g in games if g.counts.get(ptype, 0) >= MIN_FB_PER_GAME and ptype in g.velo]
        split = _split(valid)
        if split is None:
            return None
        base, recent = split
        bv = [g.velo[ptype] for g in base]
        rv = [g.velo[ptype] for g in recent]
        b_mean, r_mean = sum(bv) / len(bv), sum(rv) / len(rv)
        delta = round(round(r_mean, 1) - round(b_mean, 1), 1)
        p = permutation_p(bv, rv)
        pn = PITCH_NAMES[ptype]
        word = "up" if delta > 0 else "down"
        verb, span = _tense(recent[-1], as_of, "is", "was")
        headline = (
            f"{name}'s {pn} {verb} {word} {abs(delta):.1f} mph over his last {len(rv)} "
            f"outings{span}: {r_mean:.1f} mph against {b_mean:.1f} mph across his "
            f"previous {len(bv)}."
        )
        facts: dict[str, str | int | float] = {
            "pitch_type": ptype,
            "recent_velo": round(r_mean, 1),
            "baseline_velo": round(b_mean, 1),
            "delta_mph": abs(delta),
            "direction": word,
            "recent_games": len(rv),
            "baseline_games": len(bv),
        }
        series = [(str(g.game_date), g.velo[ptype]) for g in base + recent]
        test = _Test(
            pid,
            name,
            p,
            facts,
            headline,
            series,
            f"{pn} velocity",
            "mph",
            f"{abs(delta):.1f}",
            f"mph {word}",
        )
        return test, delta


class PitchMixChangeDetector:
    """The pitch whose usage moved most over a pitcher's last three outings."""

    name = "pitch_mix_change"

    def run(self, conn: duckdb.DuckDBPyConnection, as_of: date) -> list[StatCandidate]:
        """Emit usage moves of at least 10 points that survive the family correction."""
        season = as_of.year
        games_by, names = _subjects(conn, season, as_of)
        tests: list[tuple[_Test, float]] = []
        for pid, games in games_by.items():
            test = self._test(pid, names[pid], games, as_of)
            if test is not None:
                tests.append(test)
        only = [t for t, _ in tests]
        kept = {id(t) for t in _bh_filter(only, metric_family("pitch_mix_change"))}
        return [
            _candidate(self.name, "pitch_mix_change", t, season, as_of, len(only))
            for t, delta in tests
            if id(t) in kept and abs(delta) >= MIX_GATE_POINTS and t.p <= P_FLOOR
        ]

    @staticmethod
    def _test(pid: int, name: str, games: list[_Game], as_of: date) -> tuple[_Test, float] | None:
        split = _split([g for g in games if g.total >= MIN_PITCHES_PER_GAME])
        if split is None:
            return None
        base, recent = split
        window = base + recent
        grand = sum(g.total for g in window)
        types = {
            t
            for g in window
            for t in g.counts
            if sum(x.counts.get(t, 0) for x in window) / grand >= MIX_MIN_SHARE
        }

        # Shares shown are pooled (pitches of a type over all pitches in the window), which is what
        # "X% of the time over his last N outings" means; the p-value tests per-outing shares.
        def pooled(gs: list[_Game], t: str) -> float:
            return 100.0 * sum(g.counts.get(t, 0) for g in gs) / sum(g.total for g in gs)

        best: tuple[float, str] | None = None
        for t in sorted(types):
            d = pooled(recent, t) - pooled(base, t)
            if best is None or abs(d) > abs(best[0]):
                best = (d, t)
        if best is None:
            return None
        _, ptype = best
        bs = [100.0 * g.counts.get(ptype, 0) / g.total for g in base]
        rs = [100.0 * g.counts.get(ptype, 0) / g.total for g in recent]
        b_share, r_share = round(pooled(base, ptype), 1), round(pooled(recent, ptype), 1)
        delta = round(r_share - b_share, 1)
        p = min(1.0, permutation_p(bs, rs) * len(types))
        pn = PITCH_NAMES.get(ptype, ptype)
        word = "up" if delta > 0 else "down"
        verb, span = _tense(recent[-1], as_of, "is throwing", "threw")
        headline = (
            f"{name} {verb} his {pn} {r_share:.1f}% of the time over his last {len(rs)} "
            f"outings{span}, {word} {abs(delta):.1f} points from {b_share:.1f}% across his "
            f"previous {len(bs)}."
        )
        facts: dict[str, str | int | float] = {
            "pitch_type": ptype,
            "recent_share_pct": r_share,
            "baseline_share_pct": b_share,
            "delta_points": abs(delta),
            "direction": word,
            "recent_games": len(rs),
            "baseline_games": len(bs),
            "pitch_types_considered": len(types),
        }
        series = [(str(g.game_date), 100.0 * g.counts.get(ptype, 0) / g.total) for g in window]
        test = _Test(
            pid,
            name,
            p,
            facts,
            headline,
            series,
            f"{pn} usage",
            "%",
            f"{abs(delta):.1f}",
            f"points {word}",
        )
        return test, float(delta)


def binom_sf(k: int, n: int, p: float) -> float:
    """P(X >= k) for X ~ Binomial(n, p), exact."""
    return min(1.0, sum(math.comb(n, i) * p**i * (1 - p) ** (n - i) for i in range(k, n + 1)))


class NewPitchDetector:
    """A pitch type absent from his earlier outings that shows up in the last three."""

    name = "new_pitch"

    def run(self, conn: duckdb.DuckDBPyConnection, as_of: date) -> list[StatCandidate]:
        """Emit new pitch types that clear the usage floor and the family correction."""
        season = as_of.year
        games_by, names = _subjects(conn, season, as_of)
        tests: list[_Test] = []
        for pid, games in games_by.items():
            test = self._test(pid, names[pid], games, as_of)
            if test is not None:
                tests.append(test)
        kept = {id(t) for t in _bh_filter(tests, metric_family("new_pitch"))}
        return [
            _candidate(self.name, "new_pitch", t, season, as_of, len(tests))
            for t in tests
            if id(t) in kept and t.p <= P_FLOOR
        ]

    @staticmethod
    def _test(pid: int, name: str, games: list[_Game], as_of: date) -> _Test | None:
        games = [g for g in games if g.total >= MIN_PITCHES_PER_GAME]
        if len(games) < RECENT_GAMES + MIN_BASELINE_GAMES:
            return None
        base, recent = games[:-RECENT_GAMES], games[-RECENT_GAMES:]
        b_total = sum(g.total for g in base)
        r_total = sum(g.total for g in recent)
        best: tuple[float, str, int, int, int] | None = None
        for t in {t for g in recent for t in g.counts}:
            b = sum(g.counts.get(t, 0) for g in base)
            r = sum(g.counts.get(t, 0) for g in recent)
            used = sum(1 for g in recent if g.counts.get(t, 0) > 0)
            if (
                b / b_total >= NEW_PITCH_MAX_BASELINE_SHARE
                or r < NEW_PITCH_MIN_RECENT
                or used < NEW_PITCH_MIN_GAMES
            ):
                continue
            p = binom_sf(r, r_total, (b + 1) / (b_total + 2))
            if best is None or p < best[0]:
                best = (p, t, b, r, used)
        if best is None:
            return None
        p, ptype, b, r, used = best
        pn = PITCH_NAMES.get(ptype, ptype)
        verb, span = _tense(recent[-1], as_of, "has started throwing", "started throwing")
        span = " late in the season" if span else ""
        headline = (
            f"{name} {verb} a {pn}{span}: {r} of his last {r_total} pitches "
            f"across {used} outings, after {b} in his previous {b_total}."
        )
        facts: dict[str, str | int | float] = {
            "pitch_type": ptype,
            "recent_count": r,
            "recent_total": r_total,
            "baseline_count": b,
            "baseline_total": b_total,
            "recent_games_used": used,
            "recent_games": RECENT_GAMES,
        }
        series = [(str(g.game_date), float(g.counts.get(ptype, 0))) for g in base[-10:] + recent]
        return _Test(
            pid, name, p, facts, headline, series, f"{pn} thrown", "pitches", str(r), "pitches"
        )


register(FastballVeloChangeDetector())
register(PitchMixChangeDetector())
register(NewPitchDetector())
