from __future__ import annotations

import pytest

from padres_analytics.detect.relations import (
    Definition,
    Library,
    RelationError,
    Relationship,
    check_join_grain,
    comparable,
    identity_holds,
    rate,
)
from padres_analytics.study.bullpen import outs


def d(
    i,
    inputs,
    family: str | None = "contact",
    park: bool | None = False,
    loc=False,
    provider="savant",
):
    return Definition(
        i, provider, "2026", "player_season", "n", "d", "share", frozenset(inputs),
        family, park, loc,
    )  # fmt: skip


def test_barrels_per_pa_identity_and_the_swing_miss_fixture():
    assert identity_holds((6 / 60) * (60 / 100), 6 / 100)
    assert identity_holds(0.50 * 0.20, 0.40 * 0.25) and identity_holds(0.5 * 0.2, 0.10)
    assert outs("5.2") == 17
    assert rate(3, 0) is None and rate(1, 4) == 0.25
    assert not identity_holds(0.10, 0.1000001)
    assert identity_holds(0.10, 0.1004, half_unit_bounds=0.0005)


def test_unclassified_metric_cannot_support_compound_evidence():
    lib = Library()
    lib.add(d("barrel_pct", {"barrels", "bip"}))
    lib.add(d("mystery", {"x"}, family=None))
    assert lib.compound_eligible(["barrel_pct", "mystery", "missing"]) == ["barrel_pct"]


def test_a_derived_copy_of_an_existing_feature_adds_no_evidence():
    lib = Library()
    lib.add(d("barrels_per_bip", {"barrels", "bip"}))
    lib.add(d("barrel_share", {"barrels", "bip"}, family="contact_alias"))
    lib.add(d("hard_hit", {"ev"}))
    assert lib.evidence_units(["barrels_per_bip"]) == 1
    assert lib.evidence_units(["barrels_per_bip", "barrel_share"]) == 1
    assert lib.evidence_units(["barrels_per_bip", "barrel_share", "hard_hit"]) == 2


def test_exact_dependencies_stay_acyclic_but_associations_may_run_both_ways():
    lib = Library()
    for i in "abc":
        lib.add(d(i, {i}))
    lib.relate(Relationship("a", "b", "identity", "recompute from counts"))
    lib.relate(Relationship("b", "c", "shared_inputs", "inputs differ"))
    with pytest.raises(RelationError, match="cycle"):
        lib.relate(Relationship("c", "a", "identity", "x"))
    lib.relate(Relationship("c", "a", "predictive", "no held-out gain"))
    lib.relate(Relationship("a", "c", "predictive", "no held-out gain"))
    assert lib.causal_reverse("a") == ["c"]
    with pytest.raises(RelationError, match="falsifier"):
        lib.relate(Relationship("a", "b", "context", " "))
    with pytest.raises(RelationError, match="defined"):
        lib.relate(Relationship("a", "zz", "context", "x"))


def test_comparison_refusals_and_the_measurement_era_boundary():
    a = d("chase", {"pitches"}, loc=True)
    comparable(a, 2024, a, 2025)
    with pytest.raises(RelationError, match="measurement change"):
        comparable(a, 2025, a, 2026)
    comparable(a, 2026, a, 2026)
    with pytest.raises(RelationError, match="park"):
        comparable(d("x", {"i"}, park=True), 2025, d("x", {"i"}, park=False), 2025)
    with pytest.raises(RelationError, match="provider"):
        comparable(d("x", {"i"}, park=False), 2025, d("x", {"i"}, park=False, provider="fg"), 2025)
    with pytest.raises(RelationError, match="unknown"):
        comparable(d("x", {"i"}, park=None), 2025, d("x", {"i"}, park=None), 2025)


def test_a_doubled_join_is_refused():
    check_join_grain(600, 600)
    with pytest.raises(RelationError, match="row count"):
        check_join_grain(600, 2200)


def test_seeding_from_the_registry_classifies_nothing():
    from padres_analytics.detect.registry import load_registry
    from padres_analytics.detect.relations import seed

    reg = load_registry()
    lib = seed(reg.metrics)
    assert set(lib.defs) == {m.id for m in reg.metrics} and lib.defs
    assert lib.compound_eligible(list(lib.defs)) == []
    d = next(iter(lib.defs.values()))
    assert d.provider == "unclassified" and d.park_adjusted is None
    with pytest.raises(RelationError, match="unknown"):
        comparable(d, 2025, d, 2025)
