"""Questions the leaderboards cannot ask: opt-in, read-only, never writes to the Board.

Two kinds of surprise, both measured net of what every player did:

* ``tradeoff``: a total holds still while two of its parts move opposite ways.
* ``missing``: two measures that usually move together, and this player's did not.

SQL counts every numerator and denominator per player and game. numpy only adds those
counts over date windows. Selection is judged against the same search rerun on shuffled
windows, then checked on games the selection never read.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import asdict, dataclass
from datetime import date
from itertools import combinations
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    import duckdb

logger = logging.getLogger(__name__)

PADRES = "SD"
_SWING = (
    "description IN ('foul','hit_into_play','swinging_strike','foul_tip',"
    "'swinging_strike_blocked','foul_bunt','missed_bunt','bunt_foul_tip')"
)
_WHIFF = "description IN ('swinging_strike','swinging_strike_blocked','missed_bunt')"
_PA = "woba_denom = 1"
_BIP = "type = 'X'"
_FB = "pitch_type IN ('FF','SI','FC','FA')"


@dataclass(frozen=True)
class Measure:
    """A ratio with its floor: ``num`` and ``den`` are per-pitch SQL expressions."""

    num: str
    den: str
    min_den: int
    min_gap: float
    roles: str = "bp"


def _rate(event: str, among: str, floor: int, gap: float, roles: str = "bp") -> Measure:
    return Measure(f"(({among}) AND ({event}))::INT", f"({among})::INT", floor, gap, roles)


def _mean(column: str, among: str, floor: int, gap: float, roles: str = "bp") -> Measure:
    ok = f"(({among}) AND {column} IS NOT NULL)"
    return Measure(f"CASE WHEN {ok} THEN {column} ELSE 0 END", f"{ok}::INT", floor, gap, roles)


MEASURES: dict[str, Measure] = {
    "swing": _rate(_SWING, "TRUE", 100, 0.08),
    "whiff": _rate(_WHIFF, _SWING, 40, 0.10),
    "chase": _rate(_SWING, "zone > 9", 50, 0.10),
    "zone": _rate("zone BETWEEN 1 AND 9", "zone IS NOT NULL", 100, 0.08),
    "first_pitch_strike": _rate("type <> 'B'", "balls = 0 AND strikes = 0", 30, 0.10),
    "fastball": _rate(_FB, "pitch_type IS NOT NULL", 100, 0.10),
    "strikeout": _rate("events IN ('strikeout','strikeout_double_play')", _PA, 35, 0.10),
    "walk": _rate("events = 'walk'", _PA, 35, 0.06),
    "ground_ball": _rate("bb_type = 'ground_ball'", f"{_BIP} AND bb_type IS NOT NULL", 25, 0.15),
    "hard_hit": _rate("launch_speed >= 95", f"{_BIP} AND launch_speed IS NOT NULL", 25, 0.15),
    "contact_value": _mean("estimated_woba_using_speedangle", _BIP, 25, 0.060),
    "pa_value": _mean(
        "coalesce(CASE WHEN type = 'X' THEN estimated_woba_using_speedangle END, woba_value)",
        _PA, 35, 0.060,
    ),
    "fastball_speed": _mean("release_speed", _FB, 100, 1.0, "p"),
    "extension": _mean("release_extension", "TRUE", 100, 0.3, "p"),
    "bat_speed": _mean("bat_speed", f"{_SWING} AND bat_speed >= 50", 40, 1.5, "b"),
}  # fmt: skip

SPLITS: dict[str, dict[str, str]] = {
    "all": {"all": "TRUE"},
    "pitch": {
        "fastball": _FB,
        "breaking": "pitch_type IN ('SL','ST','CU','KC','SV','CS')",
        "offspeed": "pitch_type IN ('CH','FS','FO','SC')",
    },
    "hand": {"left": "{other} = 'L'", "right": "{other} = 'R'"},
    "strikes": {"under two": "strikes < 2", "two": "strikes = 2"},
    "order": {
        "first time": "n_thruorder_pitcher = 1",
        "second": "n_thruorder_pitcher = 2",
        "third or later": "n_thruorder_pitcher >= 3",
    },
}
# Pairs that share events by construction, so moving apart or together says nothing.
_LINKED = [
    {"swing", "chase"}, {"swing", "whiff"}, {"contact_value", "pa_value"},
    {"hard_hit", "contact_value"}, {"hard_hit", "pa_value"}, {"strikeout", "pa_value"},
    {"walk", "pa_value"}, {"strikeout", "whiff"}, {"zone", "chase"},
]  # fmt: skip


@dataclass(frozen=True)
class Lead:
    """One surprising pair of facts, with the numbers that make it and its later check."""

    id: str
    kind: str
    role: str
    player_id: int
    player: str
    season: int
    cells: tuple[tuple[str, str, str], ...]
    before: tuple[float, ...]
    after: tuple[float, ...]
    league: tuple[float, ...]
    support: tuple[int, ...]
    score: float
    later_z: float | None = None
    verified: bool | None = None


@dataclass
class Panel:
    """Per player, game and cell: numerator, denominator and their products."""

    role: str
    season: int
    players: np.ndarray
    names: list[str]
    clubs: np.ndarray  # (player, game) club abbreviation
    days: np.ndarray  # (player, game) ordinal date, 0 where there is no game
    cells: list[tuple[str, str, str]]  # (measure, split, part)
    num: np.ndarray  # (player, game, cell)
    den: np.ndarray


def load(
    conn: duckdb.DuckDBPyConnection,
    season: int,
    role: str,
    end: date,
    *,
    years: int = 1,
    clubs_as_units: bool = False,
) -> Panel:
    """Read ``years`` seasons to ``season``: regular-season counts for ``b`` or ``p``.

    With ``clubs_as_units`` each row is a club's hitting or pitching, not a player.
    Nothing dated after ``end`` is read.
    """
    who, other = ("batter", "p_throws") if role == "b" else ("pitcher", "stand")
    home_when = "Bot" if role == "b" else "Top"
    # The 2026 zone is the challenge system's and location moved, so these do not cross years.
    moved = ("chase", "zone", "first_pitch_strike") if years > 1 and season == 2026 else ()
    cells, selects = [], []
    for name, m in MEASURES.items():
        if role not in m.roles or name in moved:
            continue
        for split, parts in SPLITS.items():
            if split == "pitch" and name in ("fastball", "fastball_speed"):
                continue
            for part, where in parts.items():
                cond = where.format(other=other)
                i = len(cells)
                cells.append((name, split, part))
                selects.append(f"sum(CASE WHEN {cond} THEN {m.num} ELSE 0 END) AS n{i}")
                selects.append(f"sum(CASE WHEN {cond} THEN {m.den} ELSE 0 END) AS d{i}")
    club_of = f"CASE WHEN inning_topbot = '{home_when}' THEN home_team ELSE away_team END"
    if clubs_as_units:
        who = club_of
    rows = conn.execute(
        f"""SELECT {who} AS who, game_pk, any_value(game_date::DATE) AS day,
              any_value({club_of}) AS club,
              {", ".join(selects)}
            FROM statcast_all_pitches
            WHERE season BETWEEN ? AND ? AND game_type = 'R' AND game_date::DATE <= ?
            GROUP BY 1, 2 ORDER BY 1, day, 2""",
        [season - years + 1, season, end],
    ).fetchnumpy()
    if not len(rows["who"]):
        raise ValueError(f"no regular-season pitches for {season} through {end}")
    players, first, counts = np.unique(rows["who"], return_index=True, return_counts=True)
    row_p = np.repeat(np.arange(len(players)), counts)
    row_g = np.arange(len(row_p)) - first[row_p]
    shape = (len(players), int(counts.max()), len(cells))
    num, den = np.zeros(shape, np.float32), np.zeros(shape, np.float32)
    for i in range(len(cells)):
        num[row_p, row_g, i] = np.ma.filled(rows[f"n{i}"], 0)
        den[row_p, row_g, i] = np.ma.filled(rows[f"d{i}"], 0)
    days = np.zeros(shape[:2], np.int64)
    days[row_p, row_g] = [d.toordinal() for d in rows["day"].astype("datetime64[D]").tolist()]
    clubs = np.zeros(shape[:2], "U3")
    clubs[row_p, row_g] = rows["club"].astype("U3")
    return Panel(
        role, season, players,
        [str(c) for c in players] if clubs_as_units else _names(conn, season, players, role),
        clubs, days, cells, num, den,
    )  # fmt: skip


def _names(
    conn: duckdb.DuckDBPyConnection, season: int, players: np.ndarray, role: str
) -> list[str]:
    found: dict[int, str] = {}
    for table, key, column in (
        ("statcast_batting_expected", "player_id", "player_name"),
        ("team_rosters", "player_id", "player_name"),
    ):
        try:
            found.update(conn.execute(f"SELECT {key}, {column} FROM {table}").fetchall())
        except Exception as exc:  # a missing name table only costs readability
            logger.info("names: %s unavailable: %s", table, exc)
    if role == "p":
        found.update(
            conn.execute(
                "SELECT pitcher, any_value(player_name) FROM statcast_all_pitches "
                "WHERE season = ? GROUP BY 1",
                [season],
            ).fetchall()
        )
    return [str(found.get(int(p), int(p))) for p in players]


def windows(panel: Panel, split: date, cutoff: date) -> dict[str, np.ndarray]:
    """Game masks: selection A, reserved A, B (to the cutoff) and C (after it)."""
    played = panel.days > 0
    a = played & (panel.days < split.toordinal())
    reserved = a & (np.cumsum(a, axis=1) % 3 == 0)
    return {
        "a": a & ~reserved,
        "reserved": reserved,
        "b": played & (panel.days >= split.toordinal()) & (panel.days <= cutoff.toordinal()),
        "c": played & (panel.days > cutoff.toordinal()),
    }


@dataclass
class _Sums:
    p: np.ndarray  # rate per (player, cell)
    var: np.ndarray
    den: np.ndarray
    league: np.ndarray  # rate per cell


def _sum(panel: Panel, mask: np.ndarray) -> _Sums:
    w = mask.astype(np.float32)
    n, d = panel.num, panel.den
    num = np.einsum("pg,pgc->pc", w, n, dtype=np.float64)
    den = np.einsum("pg,pgc->pc", w, d, dtype=np.float64)
    nn = np.einsum("pg,pgc,pgc->pc", w, n, n, dtype=np.float64)
    nd = np.einsum("pg,pgc,pgc->pc", w, n, d, dtype=np.float64)
    dd = np.einsum("pg,pgc,pgc->pc", w, d, d, dtype=np.float64)
    games = np.einsum("pg,pgc->pc", w, (d > 0).astype(np.float32), dtype=np.float64)
    with np.errstate(invalid="ignore", divide="ignore"):
        p = num / den
        # Ratio estimator clustered by game: pitches within a game are not independent.
        var = (nn - 2 * p * nd + p * p * dd) / (den * den) * games / (games - 1)
        league = num.sum(0) / den.sum(0)
    var[games < 5] = np.nan
    return _Sums(p, var, den, league)


@dataclass
class _Change:
    delta: np.ndarray  # net of the league, nan below support
    var: np.ndarray
    before: _Sums
    after: _Sums
    league: np.ndarray

    def z(self) -> np.ndarray:
        with np.errstate(invalid="ignore", divide="ignore"):
            return self.delta / np.sqrt(self.var)


def _change(panel: Panel, first: np.ndarray, second: np.ndarray) -> _Change:
    a, b = _sum(panel, first), _sum(panel, second)
    floor = np.array([MEASURES[m].min_den for m, _, _ in panel.cells])
    ok = (a.den >= floor) & (b.den >= floor)
    league = b.league - a.league
    delta = np.where(ok, b.p - a.p - league, np.nan)
    var = np.where(ok, a.var + b.var, np.nan)
    var[var <= 0] = np.nan
    return _Change(delta, var, a, b, league)


def _tradeoffs(panel: Panel, ch: _Change) -> list[tuple[float, int, tuple[int, ...]]]:
    """(score, player, (part 1, part 2, total)) for every part pair that qualifies."""
    index = {c: i for i, c in enumerate(panel.cells)}
    z = ch.z()
    out = []
    for measure, _, _ in [c for c in panel.cells if c[1] == "all"]:
        total = index[(measure, "all", "all")]
        for name, parts in SPLITS.items():
            if name == "all" or (measure, name, next(iter(parts))) not in index:
                continue
            for one, two in combinations(parts, 2):
                i, j = index[(measure, name, one)], index[(measure, name, two)]
                gap = ch.delta[:, i] - ch.delta[:, j]
                with np.errstate(invalid="ignore"):
                    hit = (
                        (ch.delta[:, i] * ch.delta[:, j] < 0)
                        & (np.abs(gap) >= MEASURES[measure].min_gap)
                        & (np.abs(ch.delta[:, total]) <= 0.25 * np.abs(gap))
                    )
                score = np.minimum(np.abs(z[:, i]), np.abs(z[:, j]))
                out += [
                    (float(score[p]), int(p), (i, j, total))
                    for p in np.flatnonzero(hit & np.isfinite(score))
                ]
    return out


Cell = tuple[str, str, str]
Pairs = list[tuple[Cell, Cell, float]]


def _split(year: int, against: str) -> date:
    return date(year, 1, 1) if against == "year" else date(year, 7, 1)


def learn_pairs(
    conn: duckdb.DuckDBPyConnection, season: int, role: str, against: str = "halves"
) -> Pairs:
    """(x, y, slope), cells by name, for measures that moved together in earlier seasons."""
    past: list[np.ndarray] = []
    cells: list[tuple[str, str, str]] = []
    for year in (season - 3, season - 2, season - 1):
        try:
            panel = load(conn, year, role, date(year, 8, 15), years=1 + (against == "year"))
        except ValueError:
            continue
        w = windows(panel, _split(year, against), date(year, 8, 15))
        if not w["a"].any():
            continue
        past.append(_change(panel, w["a"] | w["reserved"], w["b"]).delta)
        cells = panel.cells
    if not past:
        return []
    totals = [i for i, c in enumerate(cells) if c[1] == "all"]
    out: Pairs = []
    for x, y in ((x, y) for x in totals for y in totals if x != y):
        if {cells[x][0], cells[y][0]} in _LINKED:
            continue
        xs, ys, signs = [], [], set()
        for delta in past:
            ok = np.isfinite(delta[:, x]) & np.isfinite(delta[:, y])
            if ok.sum() < 30 or not delta[ok, x].std() or not delta[ok, y].std():
                continue
            xs.append(delta[ok, x])
            ys.append(delta[ok, y])
            signs.add(np.sign(np.corrcoef(xs[-1], ys[-1])[0, 1]))
        if len(signs) != 1:
            continue
        vx, vy = np.concatenate(xs), np.concatenate(ys)
        if len(vx) >= 300 and abs(np.corrcoef(vx, vy)[0, 1]) >= 0.30:
            out.append((cells[x], cells[y], float(vx @ vy / (vx @ vx))))
    return out


def _missing(panel: Panel, ch: _Change, pairs: Pairs) -> list[tuple[float, int, tuple[int, ...]]]:
    z = ch.z()
    out = []
    index = {c: i for i, c in enumerate(panel.cells)}
    for k, (first, second, slope) in enumerate(pairs):
        if first not in index or second not in index:  # a measure this comparison leaves out
            continue
        x, y = index[first], index[second]
        dx, dy = ch.delta[:, x], ch.delta[:, y]
        resid = dy - slope * dx
        with np.errstate(invalid="ignore", divide="ignore"):
            zr = resid / np.sqrt(ch.var[:, y])
            hit = (
                (np.abs(dx) >= MEASURES[panel.cells[x][0]].min_gap)
                & (np.abs(z[:, x]) >= 2)
                & (dy * slope * dx < 0)
            )
        score = np.minimum(np.abs(z[:, x]), np.abs(zr))
        out += [
            (float(score[p]), int(p), (x, y, k)) for p in np.flatnonzero(hit & np.isfinite(score))
        ]
    return out


def _threshold(found: list[float], null: list[list[float]], rate: float = 0.10) -> float:
    """Lowest score where the shuffled search finds at most ``rate`` as many; inf if none."""
    pooled = np.sort([s for run in null for s in run])
    for t in sorted(found):
        kept = sum(s >= t for s in found)
        false = (len(pooled) - np.searchsorted(pooled, t)) / len(null)
        if false <= rate * kept:
            return t
    return float("inf")


def _shuffle(
    a: np.ndarray, b: np.ndarray, rng: np.random.Generator
) -> tuple[np.ndarray, np.ndarray]:
    """Deal each player's A and B games out again at random, keeping both counts."""
    used = a | b
    key = np.where(used, rng.random(a.shape), np.inf)
    rank = key.argsort(axis=1).argsort(axis=1)
    fake_a = used & (rank < a.sum(axis=1, keepdims=True))
    return fake_a, used & ~fake_a


def _finder(panel: Panel, ch: _Change, kind: str, pairs: Pairs):
    return _tradeoffs(panel, ch) if kind == "tradeoff" else _missing(panel, ch, pairs)


def search(
    panel: Panel,
    split: date,
    cutoff: date,
    pairs: Pairs,
    *,
    shuffles: int = 50,
    seed: int = 20261228,
) -> tuple[list[Lead], dict]:
    """Run both kinds on one panel: every club searched, Padres leads returned.

    Returns:
        Leads that beat the shuffled search, one per player and kind, and an account of
        how many comparisons were made and what the thresholds were.
    """
    w = windows(panel, split, cutoff)
    real = _change(panel, w["a"], w["b"])
    rng = np.random.default_rng(seed)
    kinds = ("tradeoff", "missing")
    null: dict[str, list[list[float]]] = {k: [] for k in kinds}
    for _ in range(shuffles):
        fake = _change(panel, *_shuffle(w["a"], w["b"], rng))
        for kind in kinds:
            null[kind].append([s for s, _, _ in _finder(panel, fake, kind, pairs)])
    later = _change(panel, w["reserved"], w["c"]) if w["c"].any() else None
    leads: list[Lead] = []
    before_cutoff = (panel.days > 0) & (panel.days <= cutoff.toordinal())
    last = before_cutoff.shape[1] - 1 - before_cutoff[:, ::-1].argmax(axis=1)
    club = np.where(before_cutoff.any(1), panel.clubs[np.arange(len(panel.players)), last], "")
    account: dict = {"role": panel.role, "players": len(panel.players), "pairs": len(pairs)}
    account["testable_values"] = int(np.isfinite(real.delta).sum())
    for kind in kinds:
        hits = _finder(panel, real, kind, pairs)
        cut = _threshold([s for s, _, _ in hits], null[kind])
        best: dict[int, tuple[float, int, tuple[int, ...]]] = {}
        for hit in sorted(hits, key=lambda h: (-h[0], h[1], h[2])):
            if hit[0] >= cut and club[hit[1]] == PADRES:
                best.setdefault(hit[1], hit)
        account[kind] = {
            "passing_shape": len(hits),
            "shuffled_mean": sum(map(len, null[kind])) / max(shuffles, 1),
            "threshold": None if cut == float("inf") else round(cut, 3),
            "above_threshold_all_clubs": sum(s >= cut for s, _, _ in hits),
            "padres_players": len(best),
        }
        leads += [_lead(panel, kind, hit, real, later, pairs) for hit in best.values()]
    return sorted(leads, key=lambda x: -x.score), account


def _lead(
    panel: Panel,
    kind: str,
    hit: tuple[float, int, tuple[int, ...]],
    real: _Change,
    later: _Change | None,
    pairs: Pairs,
) -> Lead:
    score, p, where = hit
    cols = list(where) if kind == "tradeoff" else list(where[:2])
    cells = tuple(panel.cells[c] for c in cols)
    later_z = None
    if later is not None:
        i, j = cols[0], cols[1]
        sign_i, sign_j = np.sign(real.delta[p, i]), np.sign(real.delta[p, j])
        if kind == "tradeoff":
            value = sign_i * (later.delta[p, i] - later.delta[p, j])
            var = later.var[p, i] + later.var[p, j]
        else:
            slope = pairs[where[2]][2]
            value = sign_j * (later.delta[p, j] - slope * later.delta[p, i])
            var = later.var[p, j]
        if np.isfinite(value) and np.isfinite(var):
            later_z = round(float(value / np.sqrt(var)), 2)
    key = [kind, panel.role, int(panel.players[p]), panel.season, cells]
    return Lead(
        id=hashlib.sha256(json.dumps(key).encode()).hexdigest()[:16],
        kind=kind,
        role=panel.role,
        player_id=int(panel.players[p]),
        player=panel.names[p],
        season=panel.season,
        cells=cells,
        before=tuple(round(float(real.before.p[p, c]), 3) for c in cols),
        after=tuple(round(float(real.after.p[p, c]), 3) for c in cols),
        league=tuple(round(float(real.league[c]), 3) for c in cols),
        support=tuple(int(min(real.before.den[p, c], real.after.den[p, c])) for c in cols),
        score=round(score, 3),
        later_z=later_z,
        verified=None if later_z is None else later_z >= 1.64,
    )


def overlooked(
    conn: duckdb.DuckDBPyConnection,
    season: int,
    *,
    cutoff: date | None = None,
    end: date | None = None,
    against: str = "halves",
    shuffles: int = 50,
    seed: int = 20261228,
) -> dict:
    """Search one season. Selection reads nothing after ``cutoff``; the check reads to ``end``.

    ``against`` is what the season is compared with: ``halves`` (from July 1, against before
    it) or ``year`` (this season, against the whole prior one).
    """
    split, cutoff = _split(season, against), cutoff or date(season, 8, 15)
    end = end or date(season, 12, 31)
    leads, accounts = [], []
    for role in ("b", "p"):
        panel = load(conn, season, role, end, years=1 + (against == "year"))
        pairs = learn_pairs(conn, season, role, against)
        found, account = search(panel, split, cutoff, pairs, shuffles=shuffles, seed=seed)
        leads += found
        accounts.append(account)
    return {
        "season": season,
        "against": against,
        "split": split.isoformat(),
        "cutoff": cutoff.isoformat(),
        "seed": seed,
        "shuffles": shuffles,
        "accounts": accounts,
        "leads": [asdict(x) for x in leads],
    }
