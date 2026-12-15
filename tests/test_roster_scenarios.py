from __future__ import annotations

import pytest

from padres_analytics.study.rights_import import TERM_KINDS
from padres_analytics.study.roster_scenarios import (
    Context,
    Option,
    allocate,
    check,
    cost_by_year,
)


def ctx(consent_state="confirmed_none", open_: bool | None = True, capacity=26):
    return Context(
        roster=frozenset({1, 2, 3}), capacity=capacity,
        consent={(p, t): consent_state for p in (1, 2, 3) for t in TERM_KINDS},
        transactions_open=open_, slot_pa={1: 600.0, 2: 500.0, 3: 400.0},
    )  # fmt: skip


def trade(**kw):
    return Option("t", "external_acquisition", incoming=(9,), outgoing=(1,),
                  available_confirmed=True, **kw)  # fmt: skip


def test_stand_pat_is_always_actionable_and_changes_nothing():
    stay = Option("hold", "stand_pat")
    assert check(stay, ctx(open_=None)) == ("actionable", [])
    assert allocate(stay, ctx()) == ctx().slot_pa
    assert cost_by_year(stay) == {}


def test_unknown_disputed_or_closed_blocks_actionable_output():
    assert check(trade(), ctx())[0] == "actionable"
    assert check(trade(), ctx("unknown"))[0] == "blocked"
    assert check(trade(), ctx("disputed"))[0] == "blocked"
    assert check(trade(), ctx("confirmed_present"))[0] == "blocked"
    assert check(trade(), ctx(open_=None))[1] == ["transaction window unknown"]
    assert check(trade(), ctx(open_=False))[0] == "blocked"


def test_rumored_availability_stays_hypothetical_and_roster_room_is_enforced():
    rumor = Option("r", "external_acquisition", incoming=(9,), outgoing=(1,))
    assert check(rumor, ctx())[0] == "hypothetical"
    add = Option("a", "external_acquisition", incoming=(9,), available_confirmed=True)
    assert check(add, ctx(capacity=3))[0] == "blocked"
    with pytest.raises(ValueError):
        check(Option("x", "wish"), ctx())


def test_each_plate_appearance_is_given_once_and_money_counts_once():
    pa = allocate(trade(), ctx())
    assert sum(pa.values()) == pytest.approx(1500.0) and 1 not in pa and pa[9] == 600.0
    swap = Option("s", "external_acquisition", incoming=(8, 9), outgoing=(1,),
                  available_confirmed=True)  # fmt: skip
    assert allocate(swap, ctx())[8] == allocate(swap, ctx())[9] == 300.0
    o = trade(salary_by_year={2027: 10.0}, cash_retained_by_year={2027: 3.0},
              cash_sent_by_year={2027: 1.0})  # fmt: skip
    assert cost_by_year(o) == {2027: 6.0}
