"""Memory off versus on for one researcher: allocation, run records and pairing.

Pairs on the underlying packet, never on a digest that changes when memory is added.
Team size is held fixed during the contrast. Unreviewed or missing arms stay pending.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from padres_analytics.learn.lab import Digest, Record, Text
from padres_analytics.study import blind_seal

Config = Literal["engine_only", "one_researcher", "full_team"]
Memory = Literal["none", "off", "on"]


class ArmError(ValueError):
    """A run, allocation or pairing broke a rule."""


class MemoryRun(Record):
    """One attempt at one packet under one configuration and memory setting."""

    base_packet_sha: Digest
    config: Config
    memory: Memory
    retrieved_context_sha: Digest | None = None
    attempt_id: Text
    reviewer: Text
    assessed_at: datetime | None = None
    failed: bool = False


def check(run: MemoryRun) -> None:
    """Memory rules: the deterministic baseline has none; `on` must name its retrieved context.

    Raises:
        ArmError: On a memory setting that does not fit the configuration or context.
    """
    if (run.config == "engine_only") != (run.memory == "none"):
        raise ArmError("the deterministic baseline, and only it, has no memory setting")
    if run.memory == "on" and run.retrieved_context_sha is None:
        raise ArmError("memory on needs the retrieved-context digest")
    if run.memory != "on" and run.retrieved_context_sha is not None:
        raise ArmError("retrieved context without memory on")


@dataclass(frozen=True)
class Assignment:
    """A packet's two arms, the reviewer, and the sealed label mapping the editor keeps."""

    packet: str
    family: str
    reviewer: str
    seal: blind_seal.Sealed


def allocate(
    families: dict[str, list[str]], reviewers: list[str], seed: str, salt: str
) -> list[Assignment]:
    """Randomize packets within each family, balance reviewers, conceal memory off/on.

    Every packet is run under both arms. Reviewers go round-robin over the shuffled
    packets of all families, so counts differ by at most one.
    """
    if len(reviewers) < 1 or any(not v for v in families.values()):
        raise ArmError("need a reviewer and nonempty families")
    rng = random.Random(f"{seed}/alloc")
    order: list[tuple[str, str]] = []
    for fam in sorted(families):
        pk = sorted(families[fam])
        rng.shuffle(pk)
        order.extend((fam, p) for p in pk)
    out = []
    for i, (fam, p) in enumerate(order):
        sealed = blind_seal.seal(["memory_off", "memory_on"], f"{seed}/{p}", salt)
        out.append(Assignment(p, fam, reviewers[i % len(reviewers)], sealed))
    return out


def pair(runs: list[MemoryRun]) -> dict[str, dict[str, MemoryRun | str]]:
    """Pair off and on runs of one researcher by base packet. Gaps are named, not dropped.

    Raises:
        ArmError: On a duplicate attempt for the same packet and arm, or a team-size mix.
    """
    out: dict[str, dict[str, MemoryRun | str]] = {}
    for r in runs:
        check(r)
        if r.memory == "none":
            continue
        slot = out.setdefault(r.base_packet_sha, {"config": r.config})
        if slot["config"] != r.config:
            raise ArmError("team size varies inside a memory contrast")
        if r.memory in slot:
            raise ArmError(f"duplicate {r.memory} run for packet {r.base_packet_sha[:8]}")
        slot[r.memory] = r
    for slot in out.values():
        for arm in ("off", "on"):
            slot.setdefault(arm, "missing")
        slot["status"] = (
            "pending"
            if any(
                isinstance(slot[a], str) or slot[a].assessed_at is None  # type: ignore[union-attr]
                for a in ("off", "on")
            )
            else "ready"
        )
    return out
