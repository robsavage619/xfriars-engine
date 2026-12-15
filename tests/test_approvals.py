from __future__ import annotations

import pytest

from padres_analytics.study.approvals import (
    REQUIRED_CHECKS,
    ApprovalError,
    Review,
    current,
    release_blockers,
)


def test_every_release_type_needs_every_check():
    for kind in ("retrospective", "prospective", "shadow"):
        assert release_blockers(kind, set[str](REQUIRED_CHECKS)) == []
        assert release_blockers(kind, set()) == list(REQUIRED_CHECKS)
    assert release_blockers("shadow", set[str](REQUIRED_CHECKS) - {"event_audit"}) == [
        "event_audit"
    ]
    with pytest.raises(ApprovalError):
        release_blockers("other", set())


def r(i, ok=True, sup=None, rev=1, ev="d1"):
    return Review("input_valid", "chg", rev, ev, ok, "rob", sup, i)


def test_approval_is_bound_to_revision_and_digest():
    base = [r("a")]
    assert current(base, "input_valid", "chg", 1, "d1")
    assert not current(base, "input_valid", "chg", 2, "d1")
    assert not current(base, "input_valid", "chg", 1, "d2")
    assert not current([], "input_valid", "chg", 1, "d1")


def test_conflicting_reviews_need_a_chain_and_the_newest_wins():
    chain = [r("a"), r("b", ok=False, sup="a"), r("c", ok=True, sup="b")]
    assert current(chain, "input_valid", "chg", 1, "d1")
    assert not current(chain[:2], "input_valid", "chg", 1, "d1")
    with pytest.raises(ApprovalError):
        current([r("a"), r("b", ok=False)], "input_valid", "chg", 1, "d1")
    with pytest.raises(ApprovalError):
        current([r("a"), r("b", sup="a"), r("c", sup="a")], "input_valid", "chg", 1, "d1")
