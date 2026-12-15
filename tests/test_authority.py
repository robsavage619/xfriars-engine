from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from padres_analytics.storage.schemas import initialize
from padres_analytics.study.authority import (
    AuthorityError,
    decide,
    decide_for,
    register,
    registered,
    route,
)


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


@pytest.fixture
def db(tmp_path: Path) -> duckdb.DuckDBPyConnection:
    conn = duckdb.connect(str(tmp_path / "p.db"))
    initialize(conn)
    return conn


def test_registry_fixes_the_authority_once_and_decides_by_it(db):
    assert registered(db, "d1") is None
    assert register(db, "d1", True, False, False) == "scorecards"
    assert register(db, "d1", True, False, False) == "scorecards"  # same inputs: no-op
    assert register(db, "d2", False, True, False) == "lab"
    split = {"scorecards": "hold", "lab": "promote"}
    assert decide_for(db, "d1", split) == "hold" and decide_for(db, "d2", split) == "promote"


def test_registry_refuses_a_change_a_missing_registration_and_two_authorities(db):
    register(db, "d1", True, False, False)
    with pytest.raises(AuthorityError):
        register(db, "d1", False, False, True)
    with pytest.raises(AuthorityError):
        decide_for(db, "none", {"lab": "x"})
    with pytest.raises(AuthorityError):
        register(db, "d3", True, True, False)
    assert registered(db, "d3") is None
