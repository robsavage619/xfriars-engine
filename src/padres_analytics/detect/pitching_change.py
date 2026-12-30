"""Pitching-change detectors: fastball velocity, pitch mix, and new pitches.

Each compares a pitcher's latest outings with all his earlier ones this season, at the split
where they differ most. The outing is the unit (one mean or usage share each).

A detector that runs every day and stops at the first small p finds something in most
seasons of shuffled outings. So each has one bar, set on shuffled seasons of a 15-man staff
looked at after every outing, from every split and every pitch type. Outings were shuffled
in blocks of three, because neighboring outings are alike; fully shuffled they reach the
bars less often. ``*_P`` is the share of staff-seasons that do. Velocity's rests on only 22
pitcher-seasons, so it was set where the harsher of two staffs holds 5%: one drawn from all
22, and one from the seven held out. A pitcher who drifts all year is most of what is left.

A pitcher's own spread rests on few outings, so it is pulled toward a typical pitcher's.

Coverage: Statcast, 2015 onward, enforced in SQL. Claims are scoped
``since_2015`` and about the pitcher, not about his time with the Padres.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date
from typing import TYPE_CHECKING, Any

import numpy as np

from padres_analytics.detect.base import explain, register
from padres_analytics.detect.candidates import (
    ChartDataset,
    Column,
    RarityEvidence,
    StatCandidate,
    make_candidate_id,
)
from padres_analytics.detect.conjunction import metric_family
from padres_analytics.detect.sql import available_padre_ids, fmt_name

if TYPE_CHECKING:
    import duckdb

logger = logging.getLogger(__name__)

STATCAST_FIRST_YEAR = 2015
MIN_RECENT_GAMES = 5
MIN_BASELINE_GAMES = 5
MIN_FB_PER_GAME = 10
MIN_PITCHES_PER_GAME = 15
VELO_GATE_MPH = 1.0
MIX_GATE_POINTS = 10
MIX_MIN_SHARE = 0.05
NEW_PITCH_MAX_BASELINE_SHARE = 0.01
NEW_PITCH_MIN_RECENT = 15
NEW_PITCH_MIN_USE = 3  # fewer in an outing is as likely a misread pitch as a real one
# Bars and the share of shuffled staff-seasons that reach them.
VELO_BAR, VELO_P = 6.1, 0.05
MIX_BAR, MIX_P = 9.2, 0.02
NEW_PITCH_BAR, NEW_PITCH_P = 1e-5, 0.01
TYPICAL_VELO_SD = 0.56  # mph, outing to outing
TYPICAL_MIX_SPREAD = 2.04  # times what coin flips would give
PRIOR_OUTINGS = 12
FASTBALLS = ("FF", "SI")
# Two pitches look alike inside one unit of this distance: mph, then inches of movement.
LOOKALIKE = np.array([2.5, 5.0, 5.0])
LOOKALIKES = 3  # earlier pitches needed before a shape counts as one he already threw
SAME_SHAPE = 1.25  # averages of one pitch before and after a split stay inside this
NEW_DISTANCE = 2.0  # lookalike units; beyond this a pitch is not a drifted old one
NAMING_OUTINGS = 5  # his first ones, whose pitch names are taken as given
NEIGHBORS = 15  # of those pitches, that vote on what a later pitch is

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


def strongest_split(
    values: list[float], weights: list[float], typical_var: float, gate: float
) -> tuple[int, float, float] | None:
    """Where a pitcher's latest outings differ most from all his earlier ones.

    Args:
        values: One value per outing, oldest first.
        weights: Weight per outing (pitches for a share, 1 for a mean velocity).
        typical_var: Variance of one unit of weight for a typical pitcher.
        gate: Smallest difference worth reporting; smaller ones are not candidates.

    Returns:
        Outings before the split, the standardized difference and its standard error, or
        None when the season is too short or no split passes the gate.
    """
    y, w = np.array(values), np.array(weights, dtype=float)
    n = len(y)
    if n < MIN_BASELINE_GAMES + MIN_RECENT_GAMES:
        return None
    k = np.arange(MIN_BASELINE_GAMES, n - MIN_RECENT_GAMES + 1)
    cw, cy = np.cumsum(w), np.cumsum(w * y)
    w0, w1 = cw[k - 1], cw[-1] - cw[k - 1]
    before, recent = cy[k - 1] / w0, (cy[-1] - cy[k - 1]) / w1
    within = np.maximum((w * y * y).sum() - w0 * before**2 - w1 * recent**2, 0)
    var = (PRIOR_OUTINGS * typical_var + within) / (PRIOR_OUTINGS + n - 2)
    se = np.sqrt(var * (1 / w0 + 1 / w1))
    z = np.where(np.abs(recent - before) >= gate, (recent - before) / se, 0.0)
    i = int(np.abs(z).argmax())
    return (int(k[i]), float(z[i]), float(se[i])) if z[i] else None


@dataclass
class _Test:
    pid: int
    name: str
    p: float
    facts: dict[str, Any]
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
        supports=["change"],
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
            # t.p already covers the staff, the splits, the pitch types and the season of looks.
            kind="contrast",
            tail_p=t.p,
            tested=True,
            population=tested,
            search_space=1,
        ),
    )


def _subjects(
    conn: duckdb.DuckDBPyConnection, season: int, as_of: date
) -> tuple[dict[int, list[_Game]], dict[int, str]]:
    ids = available_padre_ids(conn, season)
    return load_games(conn, season, as_of, ids)


def by_shape(kind: np.ndarray, shape: np.ndarray, outing: np.ndarray) -> np.ndarray:
    """Name later pitches after the early ones they are shaped like, whatever they are called.

    A pitch shaped like none of them is "new". Names rest on his first outings only, so a pitch
    keeps its name however the season goes on, and renaming one changes nothing.

    Args:
        kind: Pitch type on file.
        shape: Speed, horizontal and vertical movement.
        outing: Outing number of each pitch, ascending from 0.
    """
    early = outing < NAMING_OUTINGS
    known, votes = np.unique(kind[early], return_inverse=True)
    base, late = shape[early] / LOOKALIKE, np.flatnonzero(~early)
    out = kind.astype(object)
    if not len(late) or not early.any():
        return out.astype(str)
    d = (((shape[late] / LOOKALIKE)[:, None, :] - base[None]) ** 2).sum(axis=2)
    near = np.argsort(d, axis=1, kind="stable")[:, :NEIGHBORS]
    close = np.take_along_axis(d, near, axis=1) <= NEW_DISTANCE**2
    tally = np.stack([(close & (votes[near] == k)).sum(axis=1) for k in range(len(known))])
    out[late] = np.where(close.sum(axis=1) >= LOOKALIKES, known[tally.argmax(axis=0)], "new")
    return out.astype(str)


def renamed_with(
    kind: np.ndarray, shape: np.ndarray, outing: np.ndarray, pitch: str, before: int
) -> str | None:
    """The other name for the same shape, when a pitch's move in usage is one taking over the other.

    Args:
        kind: Pitch type on file, one per pitch.
        shape: Speed, horizontal and vertical movement (mph, inches).
        outing: Outing number of each pitch, ascending from 0.
        pitch: The type whose usage moved.
        before: Outings before the move.
    """
    if not len(kind):
        return None
    named = by_shape(kind, shape, outing)
    named = np.where(named == "new", kind, named)
    early = outing < before
    if early.all() or not early.any():
        return None

    def share(side: np.ndarray, which: str) -> float:
        return (kind[side] == which).mean()

    # Two pitches filed under one name since: it now looks like both of them, not like itself.
    rose = share(~early, pitch) > share(early, pitch)
    for other in np.unique(kind[kind != pitch]):
        left, came = (other, pitch) if rose else (pitch, other)
        was = [share(early, k) for k in (left, came)]
        if min(was) < MIX_MIN_SHARE or share(~early, left) >= was[0] / 2 or not share(~early, came):
            continue
        now = shape[~early & (kind == came)].mean(axis=0)
        alone = shape[early & (kind == came)].mean(axis=0)
        both = shape[early & np.isin(kind, (left, came))].mean(axis=0)
        off, pooled = (np.linalg.norm((now - x) / LOOKALIKE) for x in (alone, both))
        if pooled < off / 2:
            return str(other)

    mixed = ~early & (kind != named)
    swapped = np.r_[named[mixed & (kind == pitch)], kind[mixed & (named == pitch)]]
    if not len(swapped):
        return None
    names, counts = np.unique(swapped, return_counts=True)
    other = str(names[counts.argmax()])
    left, came = (other, pitch) if share(~early, pitch) > share(early, pitch) else (pitch, other)
    was, now = shape[early & (kind == left)], shape[~early & (kind == came)]
    if not len(was) or not len(now):
        return None
    # A new pitch can sit near an old one, but the old one goes on. In a rename it goes away.
    if (
        share(~early, left) >= share(early, left) / 2
        or share(early, came) >= share(~early, came) / 2
    ):
        return None
    # A pitcher can also swap one pitch for another close to it. A rename keeps its shape.
    gap = np.linalg.norm((was.mean(axis=0) - now.mean(axis=0)) / LOOKALIKE)
    return other if gap < SAME_SHAPE else None


def _renamed(
    conn: duckdb.DuckDBPyConnection,
    pid: int,
    pitch: str,
    recent: int | None,
    games: list[_Game],
    same: dict[str, str],
) -> str | None:
    """The older name for a pitch; ``recent`` is outings since the move, None for first real use."""
    order = {
        g.game_pk: i for i, g in enumerate(g for g in games if g.total >= MIN_PITCHES_PER_GAME)
    }
    rows = conn.execute(
        """
        SELECT game_pk, pitch_type, release_speed, pfx_x * 12, pfx_z * 12
        FROM statcast_pitches
        WHERE pitcher_id = ? AND pitch_type IS NOT NULL AND release_speed IS NOT NULL
          AND pfx_x IS NOT NULL AND pfx_z IS NOT NULL
        ORDER BY game_date, game_pk, at_bat_number, pitch_number
        """,
        [pid],
    ).fetchall()
    rows = [r for r in rows if r[0] in order]
    kind = np.array([same.get(r[1], r[1]) for r in rows], dtype=str)
    used = [g.counts.get(pitch, 0) >= MIN_FB_PER_GAME for g in games if g.game_pk in order]
    if recent is None and True not in used:
        return None
    return renamed_with(
        kind,
        np.array([r[2:] for r in rows], dtype=float),
        np.array([order[r[0]] for r in rows], dtype=int),
        pitch,
        used.index(True) if recent is None else len(order) - recent,
    )


def _run(
    conn: duckdb.DuckDBPyConnection,
    as_of: date,
    name: str,
    test: Callable[[int, str, list[_Game], date], _Test | None],
) -> list[StatCandidate]:
    games_by, names = _subjects(conn, as_of.year, as_of)
    out = []
    for pid, games in games_by.items():
        if name == "fastball_velo_change":
            # Renamed as it slowed, a fastball has no one name with outings on both sides.
            for new in FASTBALLS:
                if old := _renamed(conn, pid, new, None, games, {}):
                    games = [_one_name(g, new, old) for g in games]
                    break
        t = test(pid, names[pid], games, as_of)
        same: dict[str, str] = {}
        while t is not None and name != "fastball_velo_change":
            pitch = t.facts["pitch_type"]
            other = _renamed(conn, pid, pitch, t.facts["recent_games"], games, same)
            if other is None:
                break
            # Only one pitch is reported per pitcher, so a rename could hide a real new one.
            logger.info("%s: %s, %s and %s look like one pitch", name, t.name, pitch, other)
            same = {k: other if v == pitch else v for k, v in same.items()} | {pitch: other}
            games = [_one_name(g, pitch, other) for g in games]
            t = test(pid, names[pid], games, as_of)
        if t is not None:
            out.append(_candidate(name, name, t, as_of.year, as_of, len(games_by)))
    if not games_by:
        explain("unmeasured", f"{name}: no {as_of.year} Padres pitches by {as_of}")
    elif not out:
        explain("zero", f"{name}: {len(games_by)} pitchers tested, none cleared the season bar")
    return out


def _one_name(g: _Game, pitch: str, other: str) -> _Game:
    counts, velo = dict(g.counts), dict(g.velo)
    if n := counts.pop(pitch, 0):
        was = counts.get(other, 0)
        counts[other] = was + n
        if (v := velo.pop(pitch, None)) is not None:
            velo[other] = (n * v + was * velo.get(other, v)) / (n + was)
    return replace(g, counts=counts, velo=velo)


class FastballVeloChangeDetector:
    """A pitcher's last three outings against his own earlier fastball velocity."""

    name = "fastball_velo_change"

    def run(self, conn: duckdb.DuckDBPyConnection, as_of: date) -> list[StatCandidate]:
        """Emit velocity moves of at least 1 mph that clear a season's worth of looking."""
        return _run(conn, as_of, self.name, self._test)

    @staticmethod
    def _test(pid: int, name: str, games: list[_Game], as_of: date) -> _Test | None:
        kind_counts = {k: sum(g.counts.get(k, 0) for g in games) for k in FASTBALLS}
        ptype = max(kind_counts, key=lambda k: kind_counts[k])
        valid = [g for g in games if g.counts.get(ptype, 0) >= MIN_FB_PER_GAME and ptype in g.velo]
        split = strongest_split(
            [g.velo[ptype] for g in valid], [1.0] * len(valid), TYPICAL_VELO_SD**2, VELO_GATE_MPH
        )
        if split is None or abs(split[1]) < VELO_BAR:
            return None
        base, recent = valid[: split[0]], valid[split[0] :]
        bv = [g.velo[ptype] for g in base]
        rv = [g.velo[ptype] for g in recent]
        b_mean, r_mean = sum(bv) / len(bv), sum(rv) / len(rv)
        delta = round(round(r_mean, 1) - round(b_mean, 1), 1)
        pn = PITCH_NAMES[ptype]
        word = "up" if delta > 0 else "down"
        verb, span = _tense(recent[-1], as_of, "is", "was")
        headline = (
            f"{name}'s {pn} {verb} {word} {abs(delta):.1f} mph over his last {len(rv)} "
            f"outings{span}: {r_mean:.1f} mph against {b_mean:.1f} mph across his "
            f"previous {len(bv)}."
        )
        facts: dict[str, Any] = {
            "pitch_type": ptype,
            "recent_velo": round(r_mean, 1),
            "baseline_velo": round(b_mean, 1),
            "delta_mph": abs(delta),
            "delta_margin": round(VELO_BAR * split[2], 1),
            "direction": word,
            "recent_games": len(rv),
            "baseline_games": len(bv),
        }
        series = [(str(g.game_date), g.velo[ptype]) for g in base + recent]
        return _Test(
            pid,
            name,
            VELO_P,
            facts,
            headline,
            series,
            f"{pn} velocity",
            "mph",
            f"{abs(delta):.1f}",
            f"mph {word}",
        )


class PitchMixChangeDetector:
    """The pitch whose usage moved most over a pitcher's last three outings."""

    name = "pitch_mix_change"

    def run(self, conn: duckdb.DuckDBPyConnection, as_of: date) -> list[StatCandidate]:
        """Emit usage moves of at least 10 points that clear a season's worth of looking."""
        return _run(conn, as_of, self.name, self._test)

    @staticmethod
    def _test(pid: int, name: str, games: list[_Game], as_of: date) -> _Test | None:
        window = [g for g in games if g.total >= MIN_PITCHES_PER_GAME]
        if not window:
            return None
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

        best: tuple[float, float, str, int] | None = None
        for t in sorted(types):
            share = pooled(window, t) / 100
            split = strongest_split(
                [100.0 * g.counts.get(t, 0) / g.total for g in window],
                [float(g.total) for g in window],
                100**2 * TYPICAL_MIX_SPREAD * share * (1 - share),
                MIX_GATE_POINTS,
            )
            if split is not None and (best is None or abs(split[1]) > best[0]):
                best = (abs(split[1]), split[2], t, split[0])
        if best is None or best[0] < MIX_BAR:
            return None
        _, se, ptype, k = best
        base, recent = window[:k], window[k:]
        b_share, r_share = round(pooled(base, ptype), 1), round(pooled(recent, ptype), 1)
        delta = round(r_share - b_share, 1)
        pn = PITCH_NAMES.get(ptype, ptype)
        word = "up" if delta > 0 else "down"
        verb, span = _tense(recent[-1], as_of, "is throwing", "threw")
        headline = (
            f"{name} {verb} his {pn} {r_share:.1f}% of the time over his last {len(recent)} "
            f"outings{span}, {word} {abs(delta):.1f} points from {b_share:.1f}% across his "
            f"previous {len(base)}."
        )
        facts: dict[str, Any] = {
            "pitch_type": ptype,
            "recent_share_pct": r_share,
            "baseline_share_pct": b_share,
            "delta_points": abs(delta),
            "delta_margin": round(MIX_BAR * se, 1),
            "direction": word,
            "recent_games": len(recent),
            "baseline_games": len(base),
            "pitch_types_considered": len(types),
        }
        series = [(str(g.game_date), 100.0 * g.counts.get(ptype, 0) / g.total) for g in window]
        return _Test(
            pid,
            name,
            MIX_P,
            facts,
            headline,
            series,
            f"{pn} usage",
            "%",
            f"{abs(delta):.1f}",
            f"points {word}",
        )


class NewPitchDetector:
    """A pitch type absent from his earlier outings and used in the ones since."""

    name = "new_pitch"

    def run(self, conn: duckdb.DuckDBPyConnection, as_of: date) -> list[StatCandidate]:
        """Emit new pitch types that clear the usage floor and a season's worth of looking."""
        return _run(conn, as_of, self.name, self._test)

    @staticmethod
    def _test(pid: int, name: str, games: list[_Game], as_of: date) -> _Test | None:
        games = [g for g in games if g.total >= MIN_PITCHES_PER_GAME]
        n = len(games)
        best: tuple[float, str, int, int] | None = None
        for t in {t for g in games for t in g.counts}:
            uses = [i for i, g in enumerate(games) if g.counts.get(t, 0) >= NEW_PITCH_MIN_USE]
            if not uses or uses[0] < MIN_BASELINE_GAMES:
                continue
            first = uses[0]
            b = sum(g.counts.get(t, 0) for g in games[:first])
            r = sum(g.counts.get(t, 0) for g in games[first:])
            thrown = sum(g.total for g in games[:first])
            if b / thrown >= NEW_PITCH_MAX_BASELINE_SHARE or r < NEW_PITCH_MIN_RECENT:
                continue
            # Chance that every outing with the pitch falls this late in a shuffled season.
            p = math.comb(n - first, len(uses)) / math.comb(n, len(uses))
            if best is None or p < best[0]:
                best = (p, t, first, len(uses))
        if best is None or best[0] > NEW_PITCH_BAR:
            return None
        _, ptype, first, used = best
        base, recent = games[:first], games[first:]
        b, r = (sum(g.counts.get(ptype, 0) for g in part) for part in (base, recent))
        b_total, r_total = (sum(g.total for g in part) for part in (base, recent))
        pn = PITCH_NAMES.get(ptype, ptype)
        verb, _ = _tense(recent[-1], as_of, "has started throwing", "started throwing")
        # Dated, because an April addition is not "late" just because the season is over.
        headline = (
            f"{name} {verb} a {pn} on {recent[0].game_date:%B} {recent[0].game_date.day}: "
            f"{r} of his {r_total} pitches since, across {used} outings, "
            f"after {b} in his first {b_total} of the season."
        )
        facts: dict[str, Any] = {
            "pitch_type": ptype,
            "recent_count": r,
            "recent_total": r_total,
            "baseline_count": b,
            "baseline_total": b_total,
            "recent_games_used": used,
            "recent_games": len(recent),
        }
        series = [(str(g.game_date), float(g.counts.get(ptype, 0))) for g in base[-10:] + recent]
        return _Test(
            pid,
            name,
            NEW_PITCH_P,
            facts,
            headline,
            series,
            f"{pn} thrown",
            "pitches",
            str(r),
            "pitches",
        )


register(FastballVeloChangeDetector())
register(PitchMixChangeDetector())
register(NewPitchDetector())
