"""Private daily lab dry run: pick at most one new question, build a brief, spend nothing.

Deterministic. No network, no model call, no database write: the caller supplies
the queue, source freshness and the brief store. A retry with the same packet key
returns the stored brief and adds no cost.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import date, datetime
from zoneinfo import ZoneInfo

from padres_analytics.study.export_gate import Claim, render

PACIFIC = ZoneInfo("America/Los_Angeles")


@dataclass(frozen=True)
class Item:
    """A queued question. `scheduled` marks a due confirmation of earlier work."""

    question_id: str
    revision: int
    sources: tuple[str, ...]
    scheduled: bool = False
    priority: int = 0
    answer_changes_decision: bool = False
    cost_to_verify: int = 0


@dataclass(frozen=True)
class Plan:
    """The day's work and why anything was skipped."""

    day: str
    chosen: list[str]
    skipped: dict[str, str]
    note: str


@dataclass
class Brief:
    """Private editorial brief. Never exported by this module."""

    packet_key: str
    question: str
    facts: list[str]
    unresolved: list[str]
    evidence_class: str
    reviewer: str | None
    cost_usd: float = 0.0
    egress: bool = False
    flags: list[str] = field(default_factory=list)


def pacific_day(issued: datetime) -> date:
    """The Pacific calendar day of a UTC instant."""
    if issued.tzinfo is None:
        raise ValueError("issue instant must carry a timezone")
    return issued.astimezone(PACIFIC).date()


def packet_key(item: Item, digests: dict[str, str]) -> str:
    """Stable key from question, revision and the source digests it reads."""
    body = {"q": item.question_id, "r": item.revision, "d": {s: digests[s] for s in item.sources}}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def plan_day(
    issued: datetime, queue: list[Item], fresh: dict[str, bool], done_today: int = 0
) -> Plan:
    """Scheduled confirmations first, then at most one new exploratory question.

    A stale or missing source blocks only the items that read it. Ties among
    exploratory items prefer an answer that could change a decision, then lower
    verification cost, then question ID.
    """
    day = pacific_day(issued).isoformat()
    skipped: dict[str, str] = {}
    ready: list[Item] = []
    for it in queue:
        bad = [s for s in it.sources if not fresh.get(s, False)]
        if bad:
            skipped[it.question_id] = f"blocked by source {', '.join(sorted(bad))}"
        else:
            ready.append(it)
    due = sorted((i for i in ready if i.scheduled), key=lambda i: (-i.priority, i.question_id))
    new = sorted(
        (i for i in ready if not i.scheduled),
        key=lambda i: (-i.priority, not i.answer_changes_decision, i.cost_to_verify, i.question_id),
    )
    chosen = [i.question_id for i in due]
    if new and done_today == 0:
        chosen.append(new[0].question_id)
        skipped.update({i.question_id: "one new question per day" for i in new[1:]})
    elif new:
        skipped.update({i.question_id: "new question already done today" for i in new})
    note = "" if chosen else "no work: nothing eligible"
    return Plan(day, chosen, skipped, note)


def build_brief(
    item: Item,
    digests: dict[str, str],
    claims: list[Claim],
    unresolved: list[str],
    store: dict[str, Brief],
    reviewer: str | None = None,
) -> Brief:
    """Return the stored brief for this packet key, or make one from typed claims only."""
    key = packet_key(item, digests)
    if key in store:
        return store[key]
    flags: list[str] = []
    if any(c.synthetic for c in claims):
        flags.append("synthetic numbers: ineligible for export")
    if reviewer is None:
        flags.append("independent review pending")
    classes = {c.evidence_class for c in claims}
    brief = Brief(
        packet_key=key,
        question=item.question_id,
        facts=[render(c) for c in claims],
        unresolved=unresolved,
        evidence_class=next(iter(classes)) if len(classes) == 1 else "mixed",
        reviewer=reviewer,
        flags=flags,
    )
    store[key] = brief
    return brief


def stale_briefs(
    store: dict[str, Brief], withdrawn: set[str], reads: dict[str, set[str]]
) -> list[str]:
    """Packet keys whose inputs include a withdrawn source: drop them from current briefs."""
    return sorted(k for k in store if reads.get(k, set()) & withdrawn)


def cost_report(store: dict[str, Brief]) -> dict[str, float | int | bool]:
    """Count briefs and total spend. A dry run must report zero cost and no egress."""
    return {
        "briefs": len(store),
        "usd": sum(b.cost_usd for b in store.values()),
        "egress": any(b.egress for b in store.values()),
    }
