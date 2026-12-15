"""Exact rate-change algebra: identity products and mix versus within decomposition."""

from __future__ import annotations

from dataclasses import dataclass

TOL = 1e-10


@dataclass(frozen=True)
class Decomposition:
    """Midpoint split of a rate change into mix and within-category parts."""

    delta: float
    mix: float
    within: float
    unsupported: float


def decompose(
    shares0: dict[str, float],
    rates0: dict[str, float],
    shares1: dict[str, float],
    rates1: dict[str, float],
) -> Decomposition:
    """Split R = sum(s*r) change into mix and within parts by the midpoint rule.

    mix = sum((s1-s0)(r1+r0)/2), within = sum((r1-r0)(s1+s0)/2). A category
    missing a rate in one period contributes its signed net effect to
    `unsupported`, never an invented rate.

    Raises:
        ValueError: If shares in either period do not sum to one.
    """
    for shares in (shares0, shares1):
        if abs(sum(shares.values()) - 1.0) > TOL:
            raise ValueError("shares must sum to one in each period")
    mix = within = unsupported = 0.0
    for k in sorted(set(shares0) | set(shares1)):
        s0, s1 = shares0.get(k, 0.0), shares1.get(k, 0.0)
        if k in rates0 and k in rates1:
            r0, r1 = rates0[k], rates1[k]
            mix += (s1 - s0) * (r1 + r0) / 2
            within += (r1 - r0) * (s1 + s0) / 2
        else:
            unsupported += s1 * rates1.get(k, 0.0) - s0 * rates0.get(k, 0.0)
    delta = sum(shares1[k] * rates1[k] for k in shares1 if k in rates1) - sum(
        shares0[k] * rates0[k] for k in shares0 if k in rates0
    )
    return Decomposition(delta, mix, within, unsupported)
