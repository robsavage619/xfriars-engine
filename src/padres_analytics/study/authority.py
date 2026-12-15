"""Which module decides a change: scorecards for deterministic forecasts, lab for the rest.

Maintainer decision (2026-12-15), option 2 in docs/LEARNING_PATHS.md. A change has one
authority. A verdict from the other module is a record and never decides.
"""

from __future__ import annotations

from typing import Literal

Authority = Literal["scorecards", "lab"]


class AuthorityError(ValueError):
    """A change has no clear authority, or a verdict came from the wrong one."""


def route(deterministic_forecast: bool, uses_agents: bool, uses_memory: bool) -> Authority:
    """Deterministic forecasts with no agent or memory go to scorecards, everything else to lab.

    Raises:
        AuthorityError: If a deterministic forecast also uses agents or memory.
    """
    if deterministic_forecast and (uses_agents or uses_memory):
        raise AuthorityError("a forecast that uses agents or memory has two authorities")
    return "scorecards" if deterministic_forecast else "lab"


def decide(authority: Authority, verdicts: dict[str, str]) -> str:
    """The verdict of the routed authority only; the other module's verdict is ignored.

    Raises:
        AuthorityError: If the routed authority gave no verdict.
    """
    if authority not in verdicts:
        raise AuthorityError(f"no verdict from {authority}")
    return verdicts[authority]
