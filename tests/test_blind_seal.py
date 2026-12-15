from __future__ import annotations

import pytest

from padres_analytics.study.blind_seal import SealError, exposure, reveal, seal

ARMS = ["actual", "expected"]


def test_seal_is_reproducible_and_hides_the_arm_names():
    a = seal(ARMS, "s", "salt1")
    b = seal(ARMS, "s", "salt1")
    assert a == b and a.labels == ("A", "B")
    assert set(a.mapping.values()) == set(ARMS)
    assert not any(arm in a.commitment for arm in ARMS)
    assert seal(ARMS, "s", "salt2").commitment != a.commitment
    seen = {seal(ARMS, f"seed{i}", "x").mapping["A"] for i in range(20)}
    assert seen == set(ARMS)


def test_seal_refuses_bad_arms():
    for bad in (["only"], ["a", "a"]):
        with pytest.raises(SealError):
            seal(bad, "s", "x")


def test_a_seen_result_cannot_be_blinded_again():
    seen = {"rev1": {"q1"}}
    assert exposure("rev1", "q1", seen) == "unblinded"
    assert exposure("rev1", "q2", seen) == "blind"
    assert exposure("rev2", "q1", seen) == "blind"


def test_reveal_needs_the_matching_mapping_and_every_label_assessed():
    s = seal(ARMS, "s", "salt")
    assert reveal(s.mapping, s.salt, s.commitment, {"A", "B"}) == s.mapping
    tampered = {"A": s.mapping["B"], "B": s.mapping["A"]}
    with pytest.raises(SealError, match="commitment"):
        reveal(tampered, s.salt, s.commitment, {"A", "B"})
    with pytest.raises(SealError, match="before every label"):
        reveal(s.mapping, s.salt, s.commitment, {"A"})
