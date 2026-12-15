"""Which module decides a change: scorecards for deterministic forecasts, lab for the rest.

Maintainer decision (2026-12-15), option 2 in docs/LEARNING_PATHS.md. A change has one
authority. A verdict from the other module is a record and never decides.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Literal

from padres_analytics.learn.lab import Record, Text
from padres_analytics.study import protocol

if TYPE_CHECKING:
    import duckdb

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


class Route(Record):
    """The authority registered for one decision, with the inputs that fixed it."""

    decision: Text
    authority: Authority
    deterministic_forecast: bool
    uses_agents: bool
    uses_memory: bool


def register(
    conn: duckdb.DuckDBPyConnection,
    decision: str,
    deterministic_forecast: bool,
    uses_agents: bool,
    uses_memory: bool,
) -> Authority:
    """Fix a decision's authority once, in the lab_events registry, and return it.

    The registry is separate from `learn.lab.Exam`, so no recorded exam digest changes.
    Registering the same inputs again is a no-op; different inputs for the same
    decision are refused, because an authority never changes silently.

    Raises:
        AuthorityError: On two authorities for a forecast, or a conflicting re-registration.
    """
    authority = route(deterministic_forecast, uses_agents, uses_memory)
    record = Route(
        decision=decision,
        authority=authority,
        deterministic_forecast=deterministic_forecast,
        uses_agents=uses_agents,
        uses_memory=uses_memory,
    )
    try:
        protocol.store(conn, "authority", decision, 1, record)
    except protocol.ProtocolError as exc:
        raise AuthorityError(f"{decision} already has a different authority") from exc
    return authority


def registered(conn: duckdb.DuckDBPyConnection, decision: str) -> Authority | None:
    """The authority registered for a decision, or None when it has none."""
    row = conn.execute(
        "SELECT payload FROM lab_events WHERE kind = 'authority' AND item = ? AND revision = 1",
        [decision],
    ).fetchone()
    return None if row is None else Route.model_validate(json.loads(row[0])).authority


def decide_for(conn: duckdb.DuckDBPyConnection, decision: str, verdicts: dict[str, str]) -> str:
    """`decide` for a registered decision.

    Raises:
        AuthorityError: If the decision has no registered authority, or it gave no verdict.
    """
    authority = registered(conn, decision)
    if authority is None:
        raise AuthorityError(f"{decision} has no registered authority")
    return decide(authority, verdicts)
