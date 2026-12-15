"""24-state half-inning reference chain: transitions, absorption and expected runs.

Reference runner rules, stated so they can be audited: a walk moves only forced
runners; a single, double or triple moves every runner that many bases; a home run
clears the bases; an out leaves runners where they are. These are simplifications
of real baseball, not estimates. A fitted kernel must replace the rules only
through the same `transition` seam.
"""

from __future__ import annotations

import random
from collections.abc import Mapping, Sequence

import numpy as np

EVENTS = ("out", "walk", "single", "double", "triple", "hr")
BASES = {"single": 1, "double": 2, "triple": 3}
State = tuple[int, int, int, int]  # first, second, third, outs
TOL = 1e-10


class KernelError(ValueError):
    """The kernel is not a legal absorbing chain."""


def transition(state: State, event: str) -> tuple[State | None, int]:
    """Next state (None when the third out ends the half-inning) and runs scored."""
    b = list(state[:3])
    outs = state[3]
    if event == "out":
        return (None, 0) if outs == 2 else ((b[0], b[1], b[2], outs + 1), 0)
    if event == "walk":
        runs = 0
        if b[0]:
            if b[1]:
                runs = 1 if b[2] else 0
                b[2] = 1
            b[1] = 1
        b[0] = 1
        return (b[0], b[1], b[2], outs), runs
    if event == "hr":
        return (0, 0, 0, outs), sum(b) + 1
    if event in BASES:
        n = BASES[event]
        runs = 0
        new = [0, 0, 0]
        for i, occupied in enumerate(b):
            if occupied:
                j = i + n
                if j >= 3:
                    runs += 1
                else:
                    new[j] = 1
        if n - 1 < 3:
            new[n - 1] = 1
        return (new[0], new[1], new[2], outs), runs
    raise KernelError(f"unknown event {event}")


NON_PA = ("wild_pitch", "steal_second", "caught_stealing_second")


def non_pa_transition(state: State, event: str) -> tuple[State | None, int]:
    """Next state and runs for an event between plate appearances, under simplified rules.

    `wild_pitch` moves every runner up one base (third scores); `steal_second` moves a
    runner from first to an empty second; `caught_stealing_second` removes that runner and
    adds an out (None when it is the third out). An event with no legal runner raises, so a
    caller never silently skips it. Real play (pickoffs, errors, two-out plays) is not modeled.

    Raises:
        KernelError: On an unknown event or one with no runner to act on.
    """
    a, b, c, outs = state
    if event == "wild_pitch":
        if not (a or b or c):
            raise KernelError("wild pitch with the bases empty")
        return (0, a, b, outs), c
    if event in ("steal_second", "caught_stealing_second"):
        if not a or (event == "steal_second" and b):
            raise KernelError(f"{event} needs a runner on first and an open second")
        if event == "steal_second":
            return (0, 1, c, outs), 0
        return (None, 0) if outs == 2 else ((0, b, c, outs + 1), 0)
    raise KernelError(f"unknown non-PA event {event}")


def walk_off_runs(deficit_before: int, runs: int) -> int:
    """Runs that count when the home team bats last: play stops once it takes the lead.

    `deficit_before` is visitor minus home score before the event. Returns `runs` while the
    home team is still tied or behind after it; otherwise only the runs up to the lead.

    Raises:
        ValueError: On a negative run count.
    """
    if runs < 0:
        raise ValueError("runs must not be negative")
    if deficit_before < 0:
        return 0
    return min(runs, deficit_before + 1)


STATES: list[State] = [
    (a, b, c, o) for o in range(3) for c in (0, 1) for b in (0, 1) for a in (0, 1)
]


def _check(kernel: Mapping[str, float]) -> None:
    if set(kernel) - set(EVENTS) or any(p < 0 for p in kernel.values()):
        raise KernelError("kernel names an unknown event or a negative probability")
    if abs(sum(kernel.values()) - 1.0) > TOL:
        raise KernelError("kernel probabilities must sum to one")


def expected_runs(kernel: Mapping[str, float]) -> float:
    """Expected runs from the empty-bases, no-out state, solving (I - Q) v = r.

    Raises:
        KernelError: If rows are not stochastic or absorption is not certain.
    """
    _check(kernel)
    idx = {s: i for i, s in enumerate(STATES)}
    q = np.zeros((len(STATES), len(STATES)))
    r = np.zeros(len(STATES))
    for s in STATES:
        for ev, p in kernel.items():
            nxt, runs = transition(s, ev)
            r[idx[s]] += p * runs
            if nxt is not None:
                q[idx[s], idx[nxt]] += p
    if max(abs(np.linalg.eigvals(q))) >= 1 - 1e-9:
        raise KernelError("the half-inning is not absorbed with probability one")
    v = np.linalg.solve(np.eye(len(STATES)) - q, r)
    return float(v[idx[(0, 0, 0, 0)]])


def simulate(kernel: Mapping[str, float], draws: int, seed: int) -> list[int]:
    """Runs per half-inning, with runner conservation asserted at every step."""
    _check(kernel)
    rng = random.Random(seed)
    events, weights = list(kernel), list(kernel.values())
    out = []
    for _ in range(draws):
        s: State | None = (0, 0, 0, 0)
        total = 0
        for _step in range(10_000):
            ev = rng.choices(events, weights)[0]
            assert s is not None
            nxt, runs = transition(s, ev)
            if ev != "out" and nxt is not None:
                assert sum(s[:3]) + 1 == sum(nxt[:3]) + runs, "runner conservation"
            total += runs
            s = nxt
            if s is None:
                break
        else:
            raise KernelError("half-inning did not end")
        out.append(total)
    return out


def shrunk_kernel(
    counts: Mapping[str, int], pooled: Mapping[str, float], kappa: float
) -> dict[str, float]:
    """(n_j + kappa q_j) / (N + kappa) on the legal events.

    Raises:
        KernelError: If `pooled` is not a legal distribution, kappa is negative, or
            there are no counts and no prior weight, so no probability can be given.
    """
    _check(pooled)
    if kappa < 0 or any(c < 0 for c in counts.values()) or set(counts) - set(EVENTS):
        raise KernelError("bad counts or kappa")
    n = sum(counts.values())
    if n + kappa == 0:
        raise KernelError("zero-support parent: use a broader pool or block")
    return {e: (counts.get(e, 0) + kappa * pooled.get(e, 0.0)) / (n + kappa) for e in EVENTS}


def choose_kappa(
    folds: Sequence[Mapping[str, int]], pooled: Mapping[str, float], grid: tuple[float, ...]
) -> float:
    """The kappa with the smallest log loss on each fold, trained only on earlier folds."""
    if len(folds) < 2 or not grid:
        raise KernelError("need two or more folds and a grid")
    best: tuple[float, float] | None = None
    for k in grid:
        loss = 0.0
        seen: dict[str, int] = {}
        for t, fold in enumerate(folds):
            if t > 0:
                kern = shrunk_kernel(seen, pooled, k)
                for e, c in fold.items():
                    p = kern.get(e, 0.0)
                    if c and p <= 0:
                        loss = float("inf")
                    elif c:
                        loss -= c * float(np.log(p))
            for e, c in fold.items():
                seen[e] = seen.get(e, 0) + c
        if best is None or loss < best[0]:
            best = (loss, k)
    assert best is not None
    return best[1]


def lineup_game(
    kernels: Sequence[Mapping[str, float]], innings: int, seed: int
) -> tuple[int, list[int]]:
    """Runs and plate appearances per slot, carrying the next batter across innings."""
    if not kernels:
        raise KernelError("empty lineup")
    for k in kernels:
        _check(k)
    rng = random.Random(seed)
    slot, runs = 0, 0
    pa = [0] * len(kernels)
    for _ in range(innings):
        s: State | None = (0, 0, 0, 0)
        for _step in range(10_000):
            kern = kernels[slot]
            ev = rng.choices(list(kern), list(kern.values()))[0]
            assert s is not None
            nxt, r = transition(s, ev)
            runs += r
            pa[slot] += 1
            slot = (slot + 1) % len(kernels)
            s = nxt
            if s is None:
                break
        else:
            raise KernelError("half-inning did not end")
    return runs, pa
