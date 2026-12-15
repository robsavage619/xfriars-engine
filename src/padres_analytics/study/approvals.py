"""Release types with required checks, and approvals bound to an exact revision and digest.

Maintainer decision (2026-12-15): every release type requires every check. A changed
revision or evidence digest voids the approval. Conflicting reviews are sequenced: a
later review must name the one it supersedes, or it is refused.
"""

from __future__ import annotations

from dataclasses import dataclass

RELEASE_TYPES = ("retrospective", "prospective", "shadow")
REQUIRED_CHECKS = (
    "digest_match",
    "event_audit",
    "coverage_inventory",
    "first_known_timestamps",
    "editor_approval",
)


class ApprovalError(ValueError):
    """A release or approval rule failed."""


def release_blockers(kind: str, passed: set[str]) -> list[str]:
    """Every missing check for a release type; empty means the release may be used.

    Raises:
        ApprovalError: On an unknown release type.
    """
    if kind not in RELEASE_TYPES:
        raise ApprovalError(f"unknown release type {kind}")
    return [c for c in REQUIRED_CHECKS if c not in passed]


@dataclass(frozen=True)
class Review:
    """One reviewer's verdict on a gate, bound to a revision and an evidence digest."""

    gate: str
    item: str
    revision: int
    evidence_digest: str
    ok: bool
    reviewer: str
    supersedes: str | None = None
    review_id: str = ""


def current(reviews: list[Review], gate: str, item: str, revision: int, evidence: str) -> bool:
    """True only if the newest sequenced review for this exact binding approved.

    A review of another revision or digest never counts. Two reviews of the same
    binding must form one chain, each naming the one before it.

    Raises:
        ApprovalError: If same-binding reviews do not form a single chain.
    """
    mine = [
        r for r in reviews
        if (r.gate, r.item, r.revision, r.evidence_digest) == (gate, item, revision, evidence)
    ]  # fmt: skip
    if not mine:
        return False
    ids = {r.review_id for r in mine}
    heads = [r for r in mine if r.supersedes is None]
    if len(heads) != 1 or any(r.supersedes not in ids for r in mine if r.supersedes):
        raise ApprovalError("conflicting reviews without a supersedes chain")
    by_prev = {r.supersedes: r for r in mine if r.supersedes}
    node = heads[0]
    seen = 1
    while node.review_id in by_prev:
        node = by_prev[node.review_id]
        seen += 1
    if seen != len(mine):
        raise ApprovalError("conflicting reviews without a supersedes chain")
    return node.ok
