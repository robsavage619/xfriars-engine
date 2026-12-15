"""Apply a detailed-model action contrast to a common league baseline, once."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

from padres_analytics.study.league_sim import Game


class CouplingError(ValueError):
    """The contrast cannot be applied. Nothing is returned."""


@dataclass(frozen=True)
class Contrast:
    """Detailed-model home-win probabilities for hold and the action, same game."""

    pk: int
    hold: float
    action: float


def _logit(p: float) -> float:
    if not 0.0 < p < 1.0:
        raise CouplingError(f"probability {p} is outside (0, 1)")
    return math.log(p / (1 - p))


def apply(
    games: list[Game],
    contrasts: list[Contrast],
    *,
    validated: bool,
    adjusted: frozenset[int] = frozenset(),
) -> tuple[list[Game], frozenset[int]]:
    """Add each game's log-odds increment (action minus hold) to the baseline.

    Absolute forecasts are never added. Unnamed games are unchanged.

    Args:
        games: Common calibrated baseline.
        contrasts: One per affected game.
        validated: The detailed-to-league mapping must be validated first.
        adjusted: Game pks already carrying an increment from an earlier call.

    Returns:
        New games and the full set of adjusted pks, to pass to the next call.

    Raises:
        CouplingError: On an unvalidated mapping, an unknown or duplicate pk, a
            second increment for one game, or a probability outside (0, 1).
    """
    if not validated:
        raise CouplingError("the detailed-to-league mapping is not validated")
    pks = [c.pk for c in contrasts]
    if len(set(pks)) != len(pks):
        raise CouplingError("duplicate game in the contrast")
    known = {g.pk for g in games}
    if set(pks) - known:
        raise CouplingError("contrast names a game not in the schedule")
    if set(pks) & adjusted:
        raise CouplingError("a game would receive a second increment")
    shift = {c.pk: _logit(c.action) - _logit(c.hold) for c in contrasts}
    out = [
        replace(g, p_home=1 / (1 + math.exp(-(_logit(g.p_home) + shift[g.pk]))))
        if g.pk in shift
        else g
        for g in games
    ]
    return out, adjusted | frozenset(pks)
