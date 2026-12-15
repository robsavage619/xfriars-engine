from __future__ import annotations

import pytest

from padres_analytics.study.dispositions import (
    DispositionError,
    check_dispositions,
    frozen,
    manifest,
)


def test_exactly_one_disposition_per_eligible_row_is_counted():
    out = check_dispositions(
        [1, 2, 3], [(1, "scored"), (2, "scored"), (3, "no_positive_denominator")]
    )
    assert out == {"scored": 2, "no_positive_denominator": 1}


@pytest.mark.parametrize(
    "assigned",
    [
        [(1, "scored"), (2, "scored")],
        [(1, "scored"), (2, "scored"), (3, "scored"), (3, "scored")],
        [(1, "scored"), (2, "scored"), (3, "maybe")],
        [(1, "scored"), (2, "scored"), (3, "scored"), (9, "scored")],
    ],
)
def test_missing_repeated_unknown_and_ineligible_rows_are_refused(assigned):
    with pytest.raises(DispositionError):
        check_dispositions([1, 2, 3], assigned)


def test_duplicate_eligible_keys_are_refused_and_extra_vocabulary_must_be_explicit():
    with pytest.raises(DispositionError):
        check_dispositions([1, 1], [(1, "scored")])
    got = check_dispositions([1], [(1, "excluded")], allowed=frozenset({"excluded"}))
    assert got == {"excluded": 1}


def test_manifest_ignores_order_and_flags_any_change():
    a = manifest({"pa": [3, 1, 2], "games": ["g1"]})
    assert a == manifest({"games": ["g1"], "pa": [1, 2, 3]})
    assert frozen(a, {"pa": [1, 2, 3], "games": ["g1"]}) == []
    assert frozen(a, {"pa": [1, 2, 4], "games": ["g1"]}) == ["pa"]
    assert frozen(a, {"pa": [1, 2, 3]}) == ["games"]
