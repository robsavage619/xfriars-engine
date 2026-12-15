"""Private-to-public boundary for research claims: wording class, rights and approval.

A claim is rendered from its typed fields, never from free prose. The gate lists
every reason a claim cannot leave; an empty list means a human may still decline.
Nothing here publishes.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass

CLASSES = ("historical", "hypothetical", "forecast", "intervention")
VERBS = {
    "historical": {"rose", "fell", "was", "held"},
    "hypothetical": {"would"},
    "forecast": {"is forecast to"},
    "intervention": {"changed"},
}
CAUSAL = {"caused", "fixed", "drove", "driving", "will rebound", "available for trade"}


@dataclass(frozen=True)
class Claim:
    """One checkable statement."""

    subject: str
    verb: str
    metric: str
    value: float
    unit: str
    denominator: str
    comparison: str
    start: str
    end: str
    evidence_class: str
    synthetic: bool = False
    rights: str = "restricted"
    released: bool = False
    approved_by: str | None = None
    validated_forecast: bool = False
    identification_reviewed: bool = False
    adjusted: bool = False


def render(c: Claim) -> str:
    """Sentence built only from the claim's fields."""
    adj = "adjusted " if c.adjusted else ""
    return (
        f"{c.subject} {c.verb} {c.value:g} {c.unit} in {adj}{c.metric} "
        f"per {c.denominator}, {c.comparison}, {c.start} to {c.end}"
        f" ({c.evidence_class})."
    )


def gate(c: Claim) -> list[str]:
    """Every reason this claim cannot be exported. Empty means no automatic block."""
    why: list[str] = []
    if c.evidence_class not in CLASSES:
        return ["unknown evidence class"]
    if c.synthetic:
        why.append("synthetic example")
    if c.rights != "open":
        why.append("rights not cleared for export")
    if not c.released:
        why.append("inputs not released")
    if not c.approved_by:
        why.append("no human approval")
    if c.verb in CAUSAL:
        why.append(f"causal wording: {c.verb}")
    elif c.verb not in VERBS[c.evidence_class]:
        why.append(f"verb {c.verb!r} not allowed for {c.evidence_class}")
    if c.evidence_class == "forecast" and not c.validated_forecast:
        why.append("forecast not validated")
    if c.evidence_class == "intervention" and not c.identification_reviewed:
        why.append("no identification review")
    return why


def fingerprint(c: Claim) -> str:
    """Digest of the claim and its rendered sentence, so numbers reproduce from artifacts."""
    body = {"claim": asdict(c), "text": render(c)}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
