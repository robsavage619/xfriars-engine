from __future__ import annotations

from datetime import UTC, datetime

import pytest

from padres_analytics.study.memory_arms import (
    ArmError,
    Config,
    Memory,
    MemoryRun,
    allocate,
    check,
    pair,
)

SHA = "a" * 64
CTX = "b" * 64


def run(
    sha: str = SHA,
    memory: Memory = "off",
    config: Config = "one_researcher",
    ctx: str | None = None,
    att: str = "1",
    assessed: bool = True,
) -> MemoryRun:
    when = datetime(2027, 1, 1, tzinfo=UTC) if assessed else None
    return MemoryRun(
        base_packet_sha=sha, config=config, memory=memory, retrieved_context_sha=ctx,
        attempt_id=att, reviewer="r", assessed_at=when,
    )  # fmt: skip


def test_memory_settings_must_fit_the_configuration_and_context():
    check(run(memory="none", config="engine_only"))
    check(run(memory="on", ctx=CTX))
    for bad in (
        run(memory="none"),
        run(memory="off", config="engine_only"),
        run(memory="on"),
        run(memory="off", ctx=CTX),
    ):
        with pytest.raises(ArmError):
            check(bad)


def test_pairing_is_by_packet_and_names_missing_or_unassessed_arms():
    out = pair([run(memory="off"), run(memory="on", ctx=CTX)])
    assert out[SHA]["status"] == "ready"
    half = pair([run(memory="off")])
    assert half[SHA]["on"] == "missing" and half[SHA]["status"] == "pending"
    unrated = pair([run(memory="off"), run(memory="on", ctx=CTX, assessed=False)])
    assert unrated[SHA]["status"] == "pending"
    with pytest.raises(ArmError, match="duplicate"):
        pair([run(memory="off"), run(memory="off", att="2")])
    with pytest.raises(ArmError, match="team size"):
        pair([run(memory="off"), run(memory="on", ctx=CTX, config="full_team")])
    assert pair([run(memory="none", config="engine_only")]) == {}


def test_allocation_balances_reviewers_and_conceals_the_arms():
    fam = {"stale": ["p1", "p2", "p3"], "valid": ["p4", "p5", "p6"], "absent": ["p7"]}
    a = allocate(fam, ["x", "y"], "s", "salt")
    assert a == allocate(fam, ["x", "y"], "s", "salt")
    counts = {r: sum(1 for i in a if i.reviewer == r) for r in ("x", "y")}
    assert abs(counts["x"] - counts["y"]) <= 1 and len(a) == 7
    assert all(set(i.seal.labels) == {"A", "B"} for i in a)
    assert {i.seal.mapping["A"] for i in a} == {"memory_off", "memory_on"}
    with pytest.raises(ArmError):
        allocate({"f": []}, ["x"], "s", "salt")
