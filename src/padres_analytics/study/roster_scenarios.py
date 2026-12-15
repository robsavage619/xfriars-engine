"""Roster alternatives checked for feasibility, allocation and cost before any value.

Nothing here prices a player or says a deal is available. An option is
`actionable` only when every material term is confirmed. Anything unknown or
disputed blocks it, and an option named only by a rumor stays `hypothetical`.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from padres_analytics.study.rights_import import CONSENT_STATES, TERM_KINDS

KINDS = ("stand_pat", "internal_promotion", "role_change", "external_acquisition")


@dataclass(frozen=True)
class Option:
    """One alternative. `incoming` and `outgoing` are player IDs."""

    name: str
    kind: str
    incoming: tuple[int, ...] = ()
    outgoing: tuple[int, ...] = ()
    salary_by_year: dict[int, float] = field(default_factory=dict)
    cash_sent_by_year: dict[int, float] = field(default_factory=dict)
    cash_retained_by_year: dict[int, float] = field(default_factory=dict)
    available_confirmed: bool = False


@dataclass(frozen=True)
class Context:
    """Frozen facts as of the decision, all dated before it."""

    roster: frozenset[int]
    capacity: int
    consent: dict[tuple[int, str], str]
    transactions_open: bool | None
    slot_pa: dict[int, float]


def check(opt: Option, ctx: Context) -> tuple[str, list[str]]:
    """Return (status, reasons). Status is actionable, hypothetical or blocked."""
    if opt.kind not in KINDS:
        raise ValueError(f"unknown option kind {opt.kind}")
    reasons: list[str] = []
    if opt.kind == "stand_pat":
        return (
            ("actionable", []) if not (opt.incoming or opt.outgoing) else ("blocked", ["changes"])
        )
    if ctx.transactions_open is not True:
        reasons.append("transaction window unknown" if ctx.transactions_open is None else "closed")
    for pid in opt.outgoing:
        if pid not in ctx.roster:
            reasons.append(f"{pid} is not on the roster")
        for term in TERM_KINDS:
            state = ctx.consent.get((pid, term), "unknown")
            if state not in CONSENT_STATES:
                raise ValueError(f"unknown consent state {state}")
            if state != "confirmed_none":
                reasons.append(f"{pid} {term} is {state}")
    size = len(ctx.roster) - len(set(opt.outgoing)) + len(set(opt.incoming))
    if size > ctx.capacity:
        reasons.append(f"roster would hold {size} of {ctx.capacity}")
    if set(opt.incoming) & ctx.roster:
        reasons.append("incoming player already on the roster")
    if opt.kind == "external_acquisition" and not opt.available_confirmed:
        return "hypothetical", reasons
    return ("blocked", reasons) if reasons else ("actionable", [])


def allocate(opt: Option, ctx: Context) -> dict[int, float]:
    """Give every plate appearance to exactly one player.

    Outgoing players' slots go to incoming players in ID order. If there are more
    outgoing than incoming, the surplus slots go to the lowest-ID remaining player
    on the roster, which is a placeholder rule, not an estimate of who plays.
    """
    pa = dict(ctx.slot_pa)
    freed = sum(pa.pop(p, 0.0) for p in opt.outgoing)
    total_before = sum(ctx.slot_pa.values())
    heirs = sorted(set(opt.incoming)) or [min(pa)]
    for h in heirs:
        pa[h] = pa.get(h, 0.0) + freed / len(heirs)
    if abs(sum(pa.values()) - total_before) > 1e-9:
        raise ValueError("plate appearances were created or lost")
    return pa


def cost_by_year(opt: Option) -> dict[int, float]:
    """Payroll change by year: salary taken on, less retained and sent cash.

    Each dollar counts once: a retained dollar stays with the sender and a sent
    dollar is a transfer, so the receiver's cost is salary - retained.
    """
    years = set(opt.salary_by_year) | set(opt.cash_retained_by_year) | set(opt.cash_sent_by_year)
    return {
        y: opt.salary_by_year.get(y, 0.0)
        - opt.cash_retained_by_year.get(y, 0.0)
        - opt.cash_sent_by_year.get(y, 0.0)
        for y in sorted(years)
    }
