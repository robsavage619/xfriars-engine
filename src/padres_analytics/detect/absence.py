"""What changes for everyone else when a regular disappears, and on no rest.

Opt-in and read-only. ``absence_search`` compares teammates' pitches inside a stretch of
ten or more missed games with the rest of the season, net of the league on the same
dates, and judges it against random stretches of the same length. ``rest_search``
compares a reliever pitching on consecutive days with himself on rest.
Rules: private/research/PREREG2.md.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from typing import TYPE_CHECKING

import numpy as np

from padres_analytics.detect.overlooked import (
    MEASURES,
    PADRES,
    Panel,
    _change,
    _shuffle,
    _sum,
    _threshold,
    load,
)

if TYPE_CHECKING:
    import duckdb

TEAMMATE_MEASURES = ("fastball", "zone", "first_pitch_strike", "walk", "pa_value")
GROUPS = ("all", "ahead")
_MIN_STRETCH = 10
_REGULAR = 0.70
_MIN_BEFORE = 20
_MIN_BLOCKS = 20
_MIN_SHORT = 20  # fastballs thrown on no rest


def stretches(present: np.ndarray) -> list[tuple[int, int]]:
    """(start, length) of each long absence by someone who had been a regular."""
    out, i, games = [], 0, len(present)
    while i < games:
        if present[i]:
            i += 1
            continue
        j = i
        while j < games and not present[j]:
            j += 1
        if j - i >= _MIN_STRETCH and i >= _MIN_BEFORE and present[:i].mean() >= _REGULAR:
            out.append((i, j - i))
        i = j
    return out


def effects(
    num: np.ndarray,
    den: np.ndarray,
    league_num: np.ndarray,
    league_den: np.ndarray,
    inside: np.ndarray,
    outside: np.ndarray,
    floor: int,
) -> np.ndarray:
    """Weighted teammate change per block, inside minus outside, net of the league.

    Args:
        num: (teammate, club game) numerators. ``den`` matches.
        den: Denominators.
        league_num: Per club game, the league's totals on that date. ``league_den`` matches.
        league_den: League denominators.
        inside: (block, game) mask of each block's games.
        outside: (block, game) mask of every other game.
        floor: Support a teammate needs outside the block (half that inside).

    Returns:
        One effect per block, nan where no teammate has the support.
    """
    i, o = inside.T.astype(float), outside.T.astype(float)
    ni, di, no, do = num @ i, den @ i, num @ o, den @ o
    ok = (di >= floor / 2) & (do >= floor)
    with np.errstate(invalid="ignore", divide="ignore"):
        delta = np.where(ok, ni / di - no / do, 0.0)
        weight = np.where(ok, 1 / (1 / di + 1 / do), 0.0)
        league = (league_num @ i) / (league_den @ i) - (league_num @ o) / (league_den @ o)
        return (weight * delta).sum(0) / weight.sum(0) - league


def _selected_and_held(
    data: tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray],
    blocks: list[np.ndarray],
    games: int,
    floor: int,
) -> np.ndarray:
    """(block, 2): the effect on selection games, and on the every-third ones held back."""
    num, den, league_num, league_den = data
    outside = np.ones((len(blocks), games), bool)
    kept = np.zeros_like(outside)
    held = np.zeros_like(outside)
    for n, block in enumerate(blocks):
        outside[n, block] = False
        kept[n, block[np.arange(len(block)) % 3 != 2]] = True
        held[n, block[2::3]] = True
    return np.column_stack(
        [effects(num, den, league_num, league_den, m, outside, floor) for m in (kept, held)]
    )


def _spots(conn: duckdb.DuckDBPyConnection, season: int, end: date) -> list[tuple]:
    """(batter, club, day, lineup spot 1-9) from the order hitters first came up."""
    return conn.execute(
        """
        WITH first AS (
            SELECT CASE WHEN inning_topbot = 'Bot' THEN home_team ELSE away_team END AS club,
                   game_pk, batter, any_value(game_date::DATE) AS day,
                   min(at_bat_number) AS first_pa
            FROM statcast_all_pitches
            WHERE season = ? AND game_type = 'R' AND game_date::DATE <= ?
            GROUP BY 1, 2, 3
        )
        SELECT batter, club, day, spot FROM (
            SELECT *, row_number() OVER (PARTITION BY game_pk, club ORDER BY first_pa) AS spot
            FROM first
        ) WHERE spot <= 9
        """,
        [season, end],
    ).fetchall()


def events(panel: Panel, spots: list[tuple]) -> list[dict]:
    """Every stretch, with its effect per measure and group and the null it is judged by."""
    cols = {m: panel.cells.index((m, "all", "all")) for m in TEAMMATE_MEASURES}
    ordinals = np.unique(panel.days[panel.days > 0])
    league = {}
    for m, c in cols.items():
        totals = np.zeros((2, len(ordinals)))
        played = panel.days > 0
        where = np.searchsorted(ordinals, panel.days[played])
        np.add.at(totals[0], where, panel.num[:, :, c][played])
        np.add.at(totals[1], where, panel.den[:, :, c][played])
        league[m] = totals
    row = {int(p): i for i, p in enumerate(panel.players)}
    out = []
    for club in sorted(set(panel.clubs[panel.days > 0])):
        mine = panel.clubs == club
        games = np.unique(panel.days[mine])
        who = np.flatnonzero(mine.any(1))
        local = {int(p): k for k, p in enumerate(who)}
        present = np.zeros((len(who), len(games)), bool)
        counts = {m: np.zeros((2, len(who), len(games))) for m in cols}
        for k, p in enumerate(who):
            g = np.flatnonzero(mine[p])
            at = np.searchsorted(games, panel.days[p, g])
            present[k, at] = True
            for m, c in cols.items():
                np.add.at(counts[m][0, k], at, panel.num[p, g, c])
                np.add.at(counts[m][1, k], at, panel.den[p, g, c])
        spot = np.zeros((len(who), len(games)), int)
        for batter, team, day, n in spots:
            k = local.get(row.get(int(batter), -1))
            if team == club and k is not None:
                spot[k, np.searchsorted(games, day.toordinal())] = n
        on = np.searchsorted(ordinals, games)
        for k in range(len(who)):
            for start, length in stretches(present[k]):
                before = counts["pa_value"][:, :, :start].sum(2)
                rate = np.where(before[1] >= 150, before[0] / np.maximum(before[1], 1), -np.inf)
                star = bool(rate[k] > -np.inf and (rate > rate[k]).sum() < 3)
                together = (spot > 0) & (spot[k] > 0)
                ahead = together & ((spot[k] - spot) % 9 == 1)
                behind = ahead.sum(1) >= 0.4 * np.maximum(together.sum(1), 1)
                others = np.arange(len(who)) != k
                real = np.arange(start, start + length)
                blocks = [
                    np.arange(s, s + length)
                    for s in range(len(games) - length + 1)
                    if max(0, min(s + length, start + length) - max(s, start)) < length / 2
                ]
                if len(blocks) < _MIN_BLOCKS:
                    continue
                for group, members in (("all", others), ("ahead", others & behind)):
                    if not members.any():
                        continue
                    for m in cols:
                        num, den = counts[m][0][members], counts[m][1][members]
                        # every other club on those dates: a club is not its own baseline
                        ln = league[m][0][on] - counts[m][0].sum(0)
                        ld = league[m][1][on] - counts[m][1].sum(0)
                        floor = MEASURES[m].min_den

                        data = (num, den, ln, ld)
                        found = _selected_and_held(data, [real, *blocks], len(games), floor)
                        (now, then), null = found[0], found[1:]
                        sd = np.nanstd(null, axis=0)
                        if not np.isfinite(now) or np.isfinite(null[:, 0]).sum() < _MIN_BLOCKS:
                            continue
                        if not sd[0] > 0:
                            continue
                        absent = int(panel.players[who[k]])
                        key = [club, absent, int(games[start]), group, m]
                        later = None
                        if np.isfinite(then) and sd[1] > 0:
                            later = round(float(then * np.sign(now) / sd[1]), 2)
                        out.append(
                            {
                                "id": hashlib.sha256(json.dumps(key).encode()).hexdigest()[:16],
                                "kind": "absence",
                                "club": str(club),
                                "absent": panel.names[who[k]],
                                "from": date.fromordinal(int(games[start])).isoformat(),
                                "to": date.fromordinal(int(games[start + length - 1])).isoformat(),
                                "games": int(length),
                                "star": star,
                                "group": group,
                                "teammates": [panel.names[i] for i in who[members]][:12],
                                "measure": m,
                                "effect": round(float(now), 4),
                                "z": round(float(now / sd[0]), 3),
                                "null_z": [
                                    round(float(v), 3) for v in null[:, 0] / sd[0] if np.isfinite(v)
                                ],
                                "null_effect": [
                                    round(float(v), 4) for v in null[:, 0] if np.isfinite(v)
                                ],
                                "later_z": later,
                                "verified": None if later is None else later >= 1.64,
                            }
                        )
    return out


def judge(found: list[dict], *, shuffles: int = 200, seed: int = 20261228) -> tuple[list, dict]:
    """Keep the stretches that beat random ones, and pool the star stretches."""
    rng = np.random.default_rng(seed)
    leads, account = [], {}
    for group in GROUPS:
        for m in TEAMMATE_MEASURES:
            here = [e for e in found if e["group"] == group and e["measure"] == m]
            if not here:
                continue
            null = [[abs(float(rng.choice(e["null_z"]))) for e in here] for _ in range(shuffles)]
            cut = _threshold([abs(e["z"]) for e in here], null)
            kept = [e for e in here if abs(e["z"]) >= cut]
            stars = [e for e in here if e["star"]]
            pooled = None
            if stars:
                mean = float(np.mean([e["effect"] for e in stars]))
                draws = np.array(
                    [np.mean([rng.choice(e["null_effect"]) for e in stars]) for _ in range(2000)]
                )
                centered = draws - draws.mean()
                p = (1 + (np.abs(centered) >= abs(mean - draws.mean())).sum()) / 2001
                pooled = {
                    "stretches": len(stars),
                    "mean_effect": round(mean - float(draws.mean()), 4),
                    "null_sd": round(float(draws.std()), 4),
                    "p": round(float(p), 4),
                }
            account[f"{group}:{m}"] = {
                "stretches": len(here),
                "threshold": None if cut == float("inf") else round(cut, 3),
                "above_threshold_all_clubs": len(kept),
                "padres": sum(e["club"] == PADRES for e in kept),
                "star_pool": pooled,
            }
            leads += [e for e in kept if e["club"] == PADRES]
    return leads, account


def absence_search(
    conn: duckdb.DuckDBPyConnection,
    season: int,
    *,
    end: date | None = None,
    shuffles: int = 200,
    seed: int = 20261228,
) -> dict:
    """Every long absence in one season."""
    end = end or date(season, 12, 31)
    panel = load(conn, season, "b", end)
    found = events(panel, _spots(conn, season, end))
    leads, account = judge(found, shuffles=shuffles, seed=seed)
    strip = ("null_z", "null_effect")
    return {
        "season": season,
        "seed": seed,
        "shuffles": shuffles,
        "account": account,
        "leads": [{k: v for k, v in e.items() if k not in strip} for e in leads],
        "padres_all": [
            {k: v for k, v in e.items() if k not in strip} for e in found if e["club"] == PADRES
        ],
    }


def rest_search(
    conn: duckdb.DuckDBPyConnection,
    season: int,
    *,
    end: date | None = None,
    shuffles: int = 200,
    seed: int = 20261228,
) -> dict:
    """Relievers on consecutive days against themselves on one to six days off."""
    end = end or date(season, 12, 31)
    panel = load(conn, season, "p", end)
    gaps = {
        (int(p), d.toordinal()): g
        for p, d, g in conn.execute(
            "SELECT pitcher, game_date::DATE, max(pitcher_days_since_prev_game) "
            "FROM statcast_all_pitches WHERE season = ? AND game_type = 'R' "
            "AND game_date::DATE <= ? GROUP BY 1, 2",
            [season, end],
        ).fetchall()
        if g is not None
    }
    gap = np.zeros(panel.days.shape, int)
    for p, player in enumerate(panel.players):
        for g in np.flatnonzero(panel.days[p]):
            gap[p, g] = gaps.get((int(player), int(panel.days[p, g])), 0)
    leads, account = rest(panel, gap, shuffles=shuffles, seed=seed)
    return {"season": season, "seed": seed, "account": account, "leads": leads}


def _speed(
    panel: Panel, c: int, rested: np.ndarray, short: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """(change, its standard error) per pitcher in one mean, no rest minus rested.

    Few no-rest games make a pitcher's own no-rest variance noisy, and that noise sets the
    bar everyone must clear. The spread of his game means is taken from both kinds of game
    together, then averaged with the league's median. The change itself is never shrunk.
    """
    x, n = panel.num[:, :, c].astype(float), panel.den[:, :, c].astype(float)
    total, games, squares, means = [], [], [], []
    resid = np.zeros(len(panel.players))
    with np.errstate(invalid="ignore", divide="ignore"):
        for mask in (rested, short):
            total.append((n * mask).sum(1))
            means.append((x * mask).sum(1) / total[-1])
            games.append(((n > 0) & mask).sum(1))
            squares.append((n**2 * mask).sum(1))
            resid += np.nan_to_num((x - means[-1][:, None] * n) ** 2 * mask).sum(1)
        ok = (total[0] >= MEASURES[panel.cells[c][0]].min_den) & (total[1] >= _MIN_SHORT)
        ok &= (games[0] >= 2) & (games[1] >= 2)
        delta = np.where(ok, means[1] - means[0], np.nan)
        dof = games[0] + games[1]
        spread = resid / (squares[0] + squares[1]) * dof / (dof - 2)
        if ok.any():
            spread = (spread + np.median(spread[ok])) / 2
        var = spread * (squares[0] / total[0] ** 2 + squares[1] / total[1] ** 2)
        return delta, np.sqrt(var)


def rest(
    panel: Panel, gap: np.ndarray, *, shuffles: int = 200, seed: int = 20261228
) -> tuple[list[dict], dict]:
    """Judge each pitcher's no-rest games. ``gap`` is days since his last game, per cell."""
    season = panel.season
    short = gap == 1
    rested = (gap >= 2) & (gap <= 7)
    held = short & (np.cumsum(short, axis=1) % 3 == 0)
    kept = short & ~held
    cols = [panel.cells.index((m, "all", "all")) for m in ("fastball_speed", "whiff")]

    def judge_cell(
        name: str, c: int, a: np.ndarray, b: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray, float]:
        """(net change, z, typical change). Typical is the median change within a pitcher.

        The league's no-rest average is not a baseline: harder throwers pitch on no rest
        more often, so it moves with who pitched and not with what rest did.
        """
        if name == "fastball_speed":
            change, se = _speed(panel, c, a, b)
        else:
            ch = _change(panel, a, b)
            change, se = ch.delta[:, c] + ch.league[c], np.sqrt(ch.var[:, c])
        typical = float(np.nanmedian(change)) if np.isfinite(change).any() else 0.0
        with np.errstate(invalid="ignore", divide="ignore"):
            return change - typical, (change - typical) / se, typical

    rng = np.random.default_rng(seed)
    names = ("fastball_speed", "whiff")
    runs: list[list[list[float]]] = [[] for _ in cols]
    for _ in range(shuffles):
        a, b = _shuffle(rested, kept, rng)
        for n, (name, c) in enumerate(zip(names, cols, strict=True)):
            z = np.abs(judge_cell(name, c, a, b)[1])
            runs[n].append(z[np.isfinite(z)].tolist())
    club = np.array(
        [panel.clubs[p, np.flatnonzero(panel.days[p])[-1]] for p in range(len(panel.players))]
    )
    before, after = _sum(panel, rested), _sum(panel, kept)
    leads, account = [], {}
    for n, (name, c) in enumerate(zip(names, cols, strict=True)):
        delta, z, typical = judge_cell(name, c, rested, kept)
        _, later_z, _ = judge_cell(name, c, rested, held)
        units = np.flatnonzero(np.isfinite(z))
        cut = _threshold([abs(float(z[u])) for u in units], runs[n])
        account[name] = {
            "pitchers": len(units),
            "threshold": None if cut == float("inf") else round(cut, 3),
            "above_threshold_all_clubs": int((np.abs(z[units]) >= cut).sum()),
            "typical_change": round(typical, 4),
        }
        for u in units:
            if abs(z[u]) < cut or club[u] != PADRES:
                continue
            lz = float(later_z[u] * np.sign(delta[u]))
            lz = round(lz, 2) if np.isfinite(lz) else None
            leads.append(
                {
                    "id": hashlib.sha256(
                        json.dumps([name, int(panel.players[u]), season]).encode()
                    ).hexdigest()[:16],
                    "kind": "rest",
                    "subject": panel.names[u],
                    "measure": name,
                    "rested": round(float(before.p[u, c]), 3),
                    "no_rest": round(float(after.p[u, c]), 3),
                    "net_change": round(float(delta[u]), 4),
                    "n_no_rest": int(after.den[u, c]),
                    "z": round(float(z[u]), 3),
                    "later_z": lz,
                    "verified": None if lz is None else lz >= 1.64,
                }
            )
    return leads, account
