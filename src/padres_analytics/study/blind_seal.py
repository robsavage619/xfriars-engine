"""Sealed arm labels, reviewer exposure status and verified reveal for a manual review.

The mapping from blind labels to arms is committed by digest before review and
held by the editor. A reviewer who has already seen any result for the same
question is `unblinded`, and a result seen cannot be made blind again.
"""

from __future__ import annotations

import hashlib
import json
import random
from dataclasses import dataclass


class SealError(ValueError):
    """A reveal or exposure rule failed."""


@dataclass(frozen=True)
class Sealed:
    """What the reviewer gets (`labels`, `commitment`) and what the editor keeps."""

    labels: tuple[str, ...]
    commitment: str
    mapping: dict[str, str]
    salt: str


def _commit(mapping: dict[str, str], salt: str) -> str:
    body = json.dumps({"m": mapping, "salt": salt}, sort_keys=True)
    return hashlib.sha256(body.encode()).hexdigest()


def seal(arms: list[str], seed: str, salt: str) -> Sealed:
    """Assign shuffled labels A, B, ... to arms and commit to the mapping.

    The salt keeps a reviewer from recomputing the commitment over the few
    possible mappings. Same seed and salt reproduce the same seal.
    """
    if len(arms) < 2 or len(set(arms)) != len(arms):
        raise SealError("need two or more distinct arms")
    order = sorted(arms)
    random.Random(f"{seed}/{salt}").shuffle(order)
    labels = tuple(chr(ord("A") + i) for i in range(len(order)))
    mapping = dict(zip(labels, order, strict=True))
    return Sealed(labels, _commit(mapping, salt), mapping, salt)


def exposure(reviewer: str, question: str, seen: dict[str, set[str]]) -> str:
    """`blind` only when the reviewer has seen nothing about this question."""
    return "unblinded" if question in seen.get(reviewer, set()) else "blind"


def reveal(
    mapping: dict[str, str], salt: str, commitment: str, assessed: set[str]
) -> dict[str, str]:
    """Release the mapping only if it matches the commitment and a sealed review exists.

    Raises:
        SealError: If the mapping was altered or any label has no sealed assessment.
    """
    if _commit(mapping, salt) != commitment:
        raise SealError("mapping does not match the commitment")
    if set(mapping) - assessed:
        raise SealError("reveal before every label was assessed")
    return mapping
