"""Totals that disagree with their parts: opt-in, read-only, never writes to the Board.

A change in a rate splits into what changed inside each group (``within``) and what
changed because the groups were met in different amounts (``mix``).

* ``mirage``: the total moved and almost none of it happened inside any group.
* ``masked``: the groups moved and the mix hid it from the total.

Both are net of what the league did over the same dates. Rules: private/research/PREREG2.md.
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
    SPLITS,
    Panel,
    _shuffle,
    _sum,
    _Sums,
    _threshold,
    load,
    windows,
)

if TYPE_CHECKING:
    import duckdb

KINDS = ("mirage", "masked")
_SMALL = 0.25  # the other piece may be at most this share of the one that moved


def _dimensions(panel: Panel) -> list[tuple[str, str, int, list[int]]]:
    """(measure, split, total column, part columns) for every split the panel carries."""
    index = {c: i for i, c in enumerate(panel.cells)}
    out = []
    for measure, split, _ in [c for c in panel.cells if c[1] == "all"]:
        for name, parts in SPLITS.items():
            cols = [index[(measure, name, p)] for p in parts if (measure, name, p) in index]
            if name != "all" and len(cols) == len(parts):
                out.append((measure, name, index[(measure, split, "all")], cols))
    return out


def decompose(
    a: _Sums, b: _Sums, total: int, parts: list[int], floor: int
) -> dict[str, np.ndarray]:
    """Net total, within and mix per unit, with the variances of total and within.

    Units missing support in any part are nan.
    """
    da, db = a.den[:, parts], b.den[:, parts]
    ok = ((da >= floor) & (db >= floor)).all(axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        sa, sb = da / da.sum(1, keepdims=True), db / db.sum(1, keepdims=True)
        la, lb = da.sum(0) / da.sum(), db.sum(0) / db.sum()
    pa, pb = np.nan_to_num(a.p[:, parts]), np.nan_to_num(b.p[:, parts])
    qa, qb = np.nan_to_num(a.league[parts]), np.nan_to_num(b.league[parts])
    share = (sa + sb) / 2
    change = (sb * pb).sum(1) - (sa * pa).sum(1) - ((lb * qb).sum() - (la * qa).sum())
    within = (share * (pb - pa)).sum(1) - ((la + lb) / 2 * (qb - qa)).sum()
    var_within = (share**2 * (a.var[:, parts] + b.var[:, parts])).sum(1)
    out = {
        "total": change,
        "within": within,
        "var_total": a.var[:, total] + b.var[:, total],
        "var_within": var_within,
    }
    return {k: np.where(ok, v, np.nan) for k, v in out.items()} | {
        "mix": np.where(ok, change - within, np.nan)
    }


def _hits(d: dict[str, np.ndarray], gap: float, kind: str) -> tuple[np.ndarray, np.ndarray]:
    """(units that qualify, score per unit) for one kind."""
    moved, still = (d["total"], d["within"]) if kind == "mirage" else (d["within"], d["total"])
    var = d["var_total"] if kind == "mirage" else d["var_within"]
    with np.errstate(invalid="ignore", divide="ignore"):
        score = np.abs(moved) / np.sqrt(var)
        hit = (np.abs(moved) >= gap) & (np.abs(still) <= _SMALL * np.abs(moved))
    return np.flatnonzero(hit & np.isfinite(score)), score


def _scan(
    panel: Panel, first: np.ndarray, second: np.ndarray, floors: dict[str, int]
) -> dict[str, list[tuple[float, int, int]]]:
    """Every qualifying (score, unit, dimension) per kind."""
    a, b = _sum(panel, first), _sum(panel, second)
    found: dict[str, list[tuple[float, int, int]]] = {k: [] for k in KINDS}
    for n, (measure, _, total, parts) in enumerate(_dimensions(panel)):
        d = decompose(a, b, total, parts, floors[measure])
        for kind in KINDS:
            units, score = _hits(d, MEASURES[measure].min_gap, kind)
            found[kind] += [(float(score[u]), int(u), n) for u in units]
    return found


def search(
    panel: Panel, split: date, cutoff: date, *, shuffles: int = 200, seed: int = 20261228
) -> tuple[list[dict], dict]:
    """Both kinds over every unit on the panel; Padres leads returned, one per unit and kind."""
    w = windows(panel, split, cutoff)
    floors = {m: MEASURES[m].min_den for m in MEASURES}
    real = _scan(panel, w["a"], w["b"], floors)
    rng = np.random.default_rng(seed)
    null: dict[str, list[list[float]]] = {k: [] for k in KINDS}
    for _ in range(shuffles):
        fake = _scan(panel, *_shuffle(w["a"], w["b"], rng), floors)
        for kind in KINDS:
            null[kind].append([s for s, _, _ in fake[kind]])
    early = (panel.days > 0) & (panel.days <= cutoff.toordinal())
    last = early.shape[1] - 1 - early[:, ::-1].argmax(axis=1)
    club = np.where(early.any(1), panel.clubs[np.arange(len(panel.names)), last], "")
    dims = _dimensions(panel)
    a, b = _sum(panel, w["a"]), _sum(panel, w["b"])
    later = (_sum(panel, w["reserved"]), _sum(panel, w["c"])) if w["c"].any() else None
    leads: list[dict] = []
    account: dict = {"units": len(panel.names), "dimensions": len(dims)}
    for kind in KINDS:
        cut = _threshold([s for s, _, _ in real[kind]], null[kind])
        best: dict[int, tuple[float, int, int]] = {}
        for hit in sorted(real[kind], key=lambda h: (-h[0], h[1], h[2])):
            if hit[0] >= cut and club[hit[1]] == PADRES:
                best.setdefault(hit[1], hit)
        account[kind] = {
            "passing_shape": len(real[kind]),
            "shuffled_mean": sum(map(len, null[kind])) / max(shuffles, 1),
            "threshold": None if cut == float("inf") else round(cut, 3),
            "above_threshold_all_clubs": sum(s >= cut for s, _, _ in real[kind]),
            "padres_units": len(best),
        }
        for score, u, n in best.values():
            measure, split_name, total, parts = dims[n]
            floor = floors[measure]
            now = decompose(a, b, total, parts, floor)
            later_z, verified = _check(later, total, parts, floor, kind, u, now)
            key = [kind, str(panel.players[u]), panel.season, measure, split_name]
            leads.append(
                {
                    "id": hashlib.sha256(json.dumps(key).encode()).hexdigest()[:16],
                    "kind": kind,
                    "role": panel.role,
                    "subject": panel.names[u],
                    "season": panel.season,
                    "measure": measure,
                    "split": split_name,
                    "parts": list(SPLITS[split_name]),
                    **{k: round(float(now[k][u]), 4) for k in ("total", "within", "mix")},
                    "rate_before": [round(float(a.p[u, c]), 3) for c in parts],
                    "rate_after": [round(float(b.p[u, c]), 3) for c in parts],
                    "n_before": [int(a.den[u, c]) for c in parts],
                    "n_after": [int(b.den[u, c]) for c in parts],
                    "score": round(score, 3),
                    "later_z": later_z,
                    "verified": verified,
                }
            )
    return sorted(leads, key=lambda x: -x["score"]), account


def _check(
    later: tuple[_Sums, _Sums] | None,
    total: int,
    parts: list[int],
    floor: int,
    kind: str,
    u: int,
    now: dict[str, np.ndarray],
) -> tuple[float | None, bool | None]:
    """The same shape on games the selection never read, at half the support."""
    if later is None:
        return None, None
    d = decompose(*later, total, parts, floor // 2)
    moved, still = ("total", "within") if kind == "mirage" else ("within", "total")
    var = d["var_total" if kind == "mirage" else "var_within"][u]
    value = d[moved][u] * np.sign(now[moved][u])
    if not (np.isfinite(value) and np.isfinite(var) and var > 0):
        return None, None
    z = float(value / np.sqrt(var))
    return round(z, 2), bool(z >= 1.64 and abs(d[still][u]) <= 0.5 * abs(d[moved][u]))


def mix_search(
    conn: duckdb.DuckDBPyConnection,
    season: int,
    *,
    cutoff: date | None = None,
    end: date | None = None,
    shuffles: int = 200,
    seed: int = 20261228,
) -> dict:
    """Run one season for hitters, pitchers and both sides of every club."""
    cutoff = cutoff or date(season, 8, 15)
    leads, accounts = [], []
    for clubs in (False, True):
        for role in ("b", "p"):
            panel = load(conn, season, role, end or date(season, 12, 31), clubs_as_units=clubs)
            found, account = search(panel, date(season, 7, 1), cutoff, shuffles=shuffles, seed=seed)
            leads += found
            accounts.append({"role": role, "unit": "club" if clubs else "player", **account})
    return {
        "season": season,
        "cutoff": cutoff.isoformat(),
        "seed": seed,
        "shuffles": shuffles,
        "accounts": accounts,
        "leads": leads,
    }
