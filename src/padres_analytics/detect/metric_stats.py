"""Measurements that decide what a metric can be trusted to say.

Persistence, split-half reliability and held-out incremental prediction, each with a
player-level bootstrap interval. These are descriptive instruments: they report what
the supplied rows show and never promote a relationship on their own.
"""

from __future__ import annotations

from typing import Any

import numpy as np
from numpy.typing import ArrayLike

SEED = 20261216
DRAWS = 2000


def weighted_corr(x: ArrayLike, y: ArrayLike, w: ArrayLike | None = None) -> float:
    """Weighted Pearson correlation.

    Raises:
        ValueError: On mismatched lengths, fewer than three points, a nonpositive weight,
            or a constant series (the correlation is undefined, not zero).
    """
    a, b = np.asarray(x, float), np.asarray(y, float)
    wt = np.ones_like(a) if w is None else np.asarray(w, float)
    if not (len(a) == len(b) == len(wt)) or len(a) < 3:
        raise ValueError("need three or more matched points")
    if np.any(wt <= 0) or not np.all(np.isfinite([*a, *b, *wt])):
        raise ValueError("weights must be positive and values finite")
    ma, mb = np.average(a, weights=wt), np.average(b, weights=wt)
    va = np.average((a - ma) ** 2, weights=wt)
    vb = np.average((b - mb) ** 2, weights=wt)
    if va == 0 or vb == 0:
        raise ValueError("a constant series has no correlation")
    return float(np.average((a - ma) * (b - mb), weights=wt) / np.sqrt(va * vb))


def _boot(n: int, draws: int, seed: int) -> np.ndarray:
    return np.random.Generator(np.random.PCG64(seed)).integers(0, n, size=(draws, n))


def persistence(
    now: ArrayLike,
    nxt: ArrayLike,
    w: ArrayLike | None = None,
    draws: int = DRAWS,
    seed: int = SEED,
    groups: ArrayLike | None = None,
) -> dict[str, Any]:
    """Year-to-year weighted correlation of one metric for the same players, with a bootstrap CI.

    Pass `groups` (a player id per row) when a player contributes several season pairs: the
    bootstrap then resamples whole players, so repeats do not shrink the interval. Without
    it rows are treated as independent. A draw whose resample is constant is skipped.
    """
    a, b = np.asarray(now, float), np.asarray(nxt, float)
    wt = np.ones_like(a) if w is None else np.asarray(w, float)
    r = weighted_corr(a, b, wt)
    est, skipped = [], 0
    if groups is None:
        picks = _boot(len(a), draws, seed)
    else:
        labels, inv = np.unique(np.asarray(groups), return_inverse=True)
        members = [np.flatnonzero(inv == i) for i in range(len(labels))]
        draws_by_player = _boot(len(labels), draws, seed)
        picks = [np.concatenate([members[j] for j in row]) for row in draws_by_player]
    for idx in picks:
        try:
            est.append(weighted_corr(a[idx], b[idx], wt[idx]))
        except ValueError:
            skipped += 1
    lo, hi = np.quantile(est, [0.025, 0.975])
    return {"r": r, "n": len(a), "ci95": [float(lo), float(hi)], "skipped_draws": skipped}


def split_half(a: ArrayLike, b: ArrayLike) -> dict[str, Any]:
    """Reliability of the full-season metric from two random halves (Spearman-Brown).

    `a` and `b` are the same metric on two disjoint halves of each player's events.
    The half correlation r becomes 2r / (1 + r). A nonpositive r gives reliability 0,
    not a negative number.
    """
    r = weighted_corr(a, b)
    return {
        "half_r": r,
        "reliability": max(0.0, 2 * r / (1 + r)) if r > -1 else 0.0,
        "n": int(np.size(a)),
    }


def _fit_mse(xtr: np.ndarray, ytr: np.ndarray, xte: np.ndarray, yte: np.ndarray) -> np.ndarray:
    design = np.column_stack([np.ones(len(xtr)), xtr])
    beta, *_ = np.linalg.lstsq(design, ytr, rcond=None)
    pred = np.column_stack([np.ones(len(xte)), xte]) @ beta
    return (yte - pred) ** 2


def held_out_gain(
    x_train: np.ndarray,
    y_train: ArrayLike,
    x_test: np.ndarray,
    y_test: ArrayLike,
    baseline: list[int],
    candidate: list[int],
    draws: int = DRAWS,
    seed: int = SEED,
    groups: ArrayLike | None = None,
) -> dict[str, Any]:
    """Squared-error improvement on unseen rows from adding columns to a baseline.

    Fits least squares on training rows twice: baseline columns only, then baseline plus
    `candidate` columns. Reports mean test squared error for each and the mean per-row
    improvement (positive means the candidate helps), with a bootstrap interval over
    test rows, or over `groups` (such as players) when rows repeat a unit. A candidate is
    informative only when the interval excludes zero on the held-out rows; training fit
    alone never counts.
    """
    xtr, xte = np.asarray(x_train, float), np.asarray(x_test, float)
    ytr, yte = np.asarray(y_train, float), np.asarray(y_test, float)
    base = list(baseline)
    full = [*base, *candidate]
    e0 = _fit_mse(xtr[:, base], ytr, xte[:, base], yte)
    e1 = _fit_mse(xtr[:, full], ytr, xte[:, full], yte)
    d = e0 - e1
    if groups is None:
        boots = d[_boot(len(d), draws, seed)].mean(axis=1)
    else:
        labels, inv = np.unique(np.asarray(groups), return_inverse=True)
        sums, counts = np.bincount(inv, weights=d), np.bincount(inv)
        pick = _boot(len(labels), draws, seed)
        boots = sums[pick].sum(axis=1) / counts[pick].sum(axis=1)
    lo, hi = np.quantile(boots, [0.025, 0.975])
    return {
        "mse_baseline": float(e0.mean()), "mse_candidate": float(e1.mean()),
        "gain": float(d.mean()), "ci95": [float(lo), float(hi)], "n_test": len(d),
    }  # fmt: skip


def reliability_curve(
    series: list[np.ndarray],
    sizes: list[int],
    splits: int = 50,
    seed: int = SEED,
) -> list[dict[str, Any]]:
    """Split-half reliability of a per-event mean as the sample size grows.

    Each entry of `series` is one player's event values (for example 1 if the batted ball
    was a barrel, else 0). For each size N, players with at least N events are kept, N
    events are drawn at random, split into two halves of N // 2, and the half means are
    correlated across players. The Spearman-Brown value is averaged over `splits` repeats.
    Reliability describes the metric's noise at N events, not whether it predicts anything.
    """
    g = np.random.Generator(np.random.PCG64(seed))
    out: list[dict[str, Any]] = []
    for n in sizes:
        pool = [s for s in series if len(s) >= n]
        rel = []
        for _ in range(splits):
            a, b = [], []
            for s in pool:
                pick = g.permutation(len(s))[: n // 2 * 2]
                a.append(s[pick[: n // 2]].mean())
                b.append(s[pick[n // 2 :]].mean())
            try:
                rel.append(split_half(a, b)["reliability"])
            except ValueError:
                continue
        mean = float(np.mean(rel)) if rel else None
        out.append({"n_events": n, "players": len(pool), "reliability": mean})
    return out
