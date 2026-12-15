"""Dated roster decision: feasibility first, then dominance, then labeled scenarios.

Values here are inputs from a validated simulator, never computed. With no
approved utility the output stops at a reporting lead and never names a trade.
Scenario results are unweighted: no probability is attached to any of them.
"""

from __future__ import annotations

from dataclasses import dataclass

from padres_analytics.study.roster_scenarios import Context, Option, check, cost_by_year


@dataclass(frozen=True)
class Outcome:
    """One option under one registered scenario. `value` is net runs versus stand pat."""

    value: float
    cost: float
    risk: float


@dataclass(frozen=True)
class Decision:
    """The question, frozen before options are compared."""

    need: str
    deadline: str
    budget: float | None
    options: tuple[Option, ...]
    scenarios: tuple[str, ...]
    validated_distributions: bool = False
    approved_utility: bool = False


def feasible(d: Decision, ctx: Context) -> tuple[list[Option], dict[str, list[str]]]:
    """Options that survive `check`, and the reasons for each one removed.

    Only actionable options pass. A hypothetical or blocked option is listed with
    its reasons and never compared as if it were available. A stand-pat option
    must be present.
    """
    if not any(o.kind == "stand_pat" for o in d.options):
        raise ValueError("the alternative set needs stand pat")
    keep: list[Option] = []
    out: dict[str, list[str]] = {}
    for o in d.options:
        status, reasons = check(o, ctx)
        if status == "actionable" and (
            d.budget is None or sum(cost_by_year(o).values()) <= d.budget
        ):
            keep.append(o)
        else:
            out[o.name] = reasons or [status if status != "actionable" else "over budget"]
    return keep, out


def dominated(table: dict[str, dict[str, Outcome]], scenarios: tuple[str, ...]) -> set[str]:
    """Options beaten on value, cost and risk in every registered scenario.

    Raises:
        ValueError: If an option lacks a registered scenario.
    """
    for name, row in table.items():
        if set(row) != set(scenarios):
            raise ValueError(f"{name} must cover exactly the registered scenarios")
    out: set[str] = set()
    for b in table:
        for a in table:
            if a == b:
                continue
            pairs = [(table[a][s], table[b][s]) for s in scenarios]
            weak = all(
                x.value >= y.value and x.cost <= y.cost and x.risk <= y.risk for x, y in pairs
            )
            strict = any(x.value > y.value or x.cost < y.cost or x.risk < y.risk for x, y in pairs)
            if weak and strict:
                out.add(b)
    return out


@dataclass(frozen=True)
class Report:
    """What may be said: status, removed options with reasons, and unweighted ranges."""

    status: str
    removed_infeasible: dict[str, list[str]]
    dominated: list[str]
    remaining: list[str]
    scenario_values: dict[str, dict[str, float]]
    winner_by_scenario: dict[str, str]
    ranking_changes: bool


def report(d: Decision, ctx: Context, table: dict[str, dict[str, Outcome]]) -> Report:
    """Feasible, nondominated options with unweighted scenario ranges and the status.

    Stand pat has value 0 by definition. Winner-by-scenario shows where the ranking
    changes. A named recommendation needs validated distributions and an approved
    utility; without both the status is `reporting_lead`.
    """
    keep, removed = feasible(d, ctx)
    names = [o.name for o in keep]
    rows = {n: table[n] for n in names if n in table}
    missing = [n for n in names if n not in table]
    if missing:
        raise ValueError(f"no simulated outcomes for {missing}")
    gone = dominated(rows, d.scenarios)
    left = [n for n in rows if n not in gone]
    winners = {s: max(left, key=lambda n: (rows[n][s].value, n)) for s in d.scenarios}
    status = (
        "eligible_for_review"
        if d.validated_distributions and d.approved_utility
        else "reporting_lead"
    )
    return Report(
        status,
        removed,
        sorted(gone),
        left,
        {n: {s: rows[n][s].value for s in d.scenarios} for n in left},
        winners,
        len(set(winners.values())) > 1,
    )
