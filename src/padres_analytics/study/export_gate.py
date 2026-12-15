"""Private-to-public boundary for research claims: wording class, rights and approval.

A claim is rendered from its typed fields, never from free prose. The gate lists
every reason a claim cannot leave; an empty list means a human may still decline.
Nothing here publishes.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from padres_analytics.detect.angles import Stat

CLASSES = ("historical", "hypothetical", "forecast", "intervention")
VERBS = {
    "historical": {"rose", "fell", "was", "held"},
    "hypothetical": {"would"},
    "forecast": {"is forecast to"},
    "intervention": {"changed"},
}
UP_WORDS = frozenset({"rose", "rise", "rising", "up", "increased", "gained", "climbed",
                      "improved", "higher", "better", "jumped"})  # fmt: skip
DOWN_WORDS = frozenset({"fell", "fall", "falling", "down", "dropped", "declined", "decreased",
                        "lower", "worse", "slipped", "sank"})  # fmt: skip
PREDICTIVE = ("will", "projected", "projects", "expected to", "forecast", "on pace", "likely to",
              "should")  # fmt: skip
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


def audit_caption(text: str, claims: list[Claim]) -> list[str]:
    """Every reason a caption built from these claims cannot go out.

    Runs each claim through `gate`, refuses causal phrases in the free text, and
    reuses the live digit audit so every number in the caption is held by a claim.
    Additive: `tweets/verify.py` is not changed, and nothing here publishes.
    """
    from padres_analytics.tweets.verify import digit_audit

    if not claims:
        return ["no claim behind this caption"]
    why = [f"{c.subject}: {r}" for c in claims for r in gate(c)]
    low = text.lower()
    why += [f"causal phrase in text: {p}" for p in sorted(CAUSAL) if p in low]
    facts = {"claims": [asdict(c) for c in claims], "text": [render(c) for c in claims]}
    why += [f"number not held by a claim: {t}" for t in digit_audit(text, facts)]
    if text.strip() != " ".join(render(c) for c in claims):
        why += _meaning(text, claims)
    return why


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z]+", text.lower()))


def _meaning(text: str, claims: list[Claim]) -> list[str]:
    """Whether free text still says what each claim's fields say."""
    low = text.lower()
    words = _words(text)
    why: list[str] = []
    for c in claims:
        tag = c.subject
        for field, label in (
            (c.subject, "subject missing"),
            (c.metric, "metric missing"),
            (c.unit, "unit missing"),
            (c.comparison, "comparison missing"),
            (c.start, "date missing"),
            (c.end, "date missing"),
        ):
            if field.lower() not in low:
                why.append(f"{tag}: {label}: {field}")
        if f"per {c.denominator}".lower() not in low:
            why.append(f"{tag}: denominator missing: per {c.denominator}")
        allowed = UP_WORDS if c.verb == "rose" else DOWN_WORDS if c.verb == "fell" else set()
        wrong = (UP_WORDS | DOWN_WORDS) - allowed
        if (c.verb == "rose" and words & DOWN_WORDS) or (c.verb == "fell" and words & UP_WORDS):
            why.append(f"{tag}: direction reversed: text says {sorted(words & wrong)[0]}")
        elif c.verb not in ("rose", "fell") and words & wrong:
            why.append(f"{tag}: direction not in the claim: text says {sorted(words & wrong)[0]}")
        if ("adjusted" in low) != c.adjusted:
            why.append(f"{tag}: adjusted status differs from the claim")
        if not (c.evidence_class == "forecast" and c.validated_forecast):
            hit = [p for p in PREDICTIVE if re.search(rf"\b{re.escape(p)}\b", low)]
            if hit:
                why.append(f"{tag}: predictive language without a validated forecast: {hit[0]}")
    return why


def verdict(text: str, claims: list[Claim]) -> str:
    """Verified (the exact structured rendering), human_review (free prose) or blocked.

    Free prose is never verified automatically: even when every check passes it goes to a
    human, because no rule here can show that prose says nothing beyond its claims.
    """
    if audit_caption(text, claims):
        return "blocked"
    return "verified" if text.strip() == " ".join(render(c) for c in claims) else "human_review"


def claim_from_stat(
    stat: Stat,
    *,
    subject: str,
    verb: str,
    denominator: str,
    comparison: str,
    start: str,
    end: str,
    evidence_class: str,
    adjusted: bool = False,
) -> Claim:
    """Lift a detector `Stat` into a claim, taking only what the stat itself holds.

    The stat supplies the value, its unit and its label (the metric). Everything a stat
    does not carry is required here and never guessed: who it is about, which way it
    moved, the denominator, the comparison, the dates and the evidence class. The claim
    starts unreleased, with restricted rights and no approver, so `gate` blocks it until a
    person clears each of those. The stat's `shown=False` numbers are not claims.

    Raises:
        ValueError: If the stat is not shown, has no label, or a required text is empty.
    """
    if not stat.shown:
        raise ValueError("a number the card does not show is not a claim")
    given = {"subject": subject, "verb": verb, "denominator": denominator,
             "comparison": comparison, "start": start, "end": end,
             "metric": stat.label, "unit": stat.unit}  # fmt: skip
    if empty := [k for k, v in given.items() if not v.strip()]:
        raise ValueError(f"claim needs {empty}")
    return Claim(
        subject=subject,
        verb=verb,
        metric=stat.label,
        value=stat.value,
        unit=stat.unit,
        denominator=denominator,
        comparison=comparison,
        start=start,
        end=end,
        evidence_class=evidence_class,
        adjusted=adjusted,
    )
