from __future__ import annotations

import pytest

from padres_analytics.study.authority import AuthorityError, decide, route


def test_routing_by_study_type():
    assert route(True, False, False) == "scorecards"
    assert route(False, True, False) == "lab"
    assert route(False, False, True) == "lab"
    with pytest.raises(AuthorityError):
        route(True, True, False)


def test_a_disagreement_is_settled_by_the_routed_authority_alone():
    split = {"scorecards": "hold", "lab": "promote"}
    assert decide(route(True, False, False), split) == "hold"
    assert decide(route(False, True, False), split) == "promote"
    with pytest.raises(AuthorityError):
        decide("scorecards", {"lab": "promote"})
