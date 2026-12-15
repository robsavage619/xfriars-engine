from __future__ import annotations

import pytest

from padres_analytics.study.rights_import import TERM_KINDS
from padres_analytics.study.roster_decision import Decision, Outcome, dominated, report
from padres_analytics.study.roster_scenarios import Context, Option

SC = ("low", "base", "high")


def ctx(state="confirmed_none"):
    return Context(
        roster=frozenset({1, 2}), capacity=26,
        consent={(p, t): state for p in (1, 2) for t in TERM_KINDS},
        transactions_open=True, slot_pa={1: 600.0, 2: 500.0},
    )  # fmt: skip


def opts(budget=None, **kw):
    return Decision(
        "bullpen arm", "2027-07-31", budget,
        (
            Option("hold", "stand_pat"),
            Option("promote", "internal_promotion", incoming=(8,), outgoing=(2,)),
            Option("buy", "external_acquisition", incoming=(9,), outgoing=(1,),
                   salary_by_year={2027: 10.0}, available_confirmed=True),
            Option("rumor", "external_acquisition", incoming=(7,), outgoing=(1,)),
        ),
        SC, **kw,
    )  # fmt: skip


def row(v, c, r):
    return {s: Outcome(v + i, c, r) for i, s in enumerate(SC)}


def test_infeasible_and_hypothetical_options_are_removed_with_reasons():
    t = {"hold": row(0, 0, 0), "promote": row(1, 0, 1), "buy": row(2, 10, 2)}
    out = report(opts(), ctx(), t)
    assert "rumor" in out.removed_infeasible and out.status == "reporting_lead"
    blocked = report(opts(), ctx("unknown"), {"hold": row(0, 0, 0)})
    assert set(blocked.removed_infeasible) == {"promote", "buy", "rumor"}
    assert blocked.remaining == ["hold"]


def test_dominance_needs_every_scenario_and_budget_removes_options():
    t = {"a": row(2, 1, 1), "b": row(1, 2, 2)}
    assert dominated(t, SC) == {"b"}
    crossing = {"a": row(2, 1, 1), "b": {**row(1, 1, 1), "low": Outcome(3, 1, 1)}}
    assert dominated(crossing, SC) == set()
    with pytest.raises(ValueError, match="registered scenarios"):
        dominated({"a": {"base": Outcome(1, 1, 1)}}, SC)
    tight = report(opts(budget=5.0), ctx(), {"hold": row(0, 0, 0), "promote": row(1, 0, 1)})
    assert "buy" in tight.removed_infeasible


def test_ranking_flip_is_shown_and_no_recommendation_without_validation():
    t = {
        "hold": row(0, 0, 0),
        "promote": {"low": Outcome(1, 0, 3), "base": Outcome(1, 0, 3), "high": Outcome(1, 0, 3)},
        "buy": {"low": Outcome(-1, 10, 1), "base": Outcome(0.5, 10, 1), "high": Outcome(4, 10, 1)},
    }
    out = report(opts(), ctx(), t)
    assert out.ranking_changes and out.winner_by_scenario["high"] == "buy"
    assert out.status == "reporting_lead"
    ok = report(opts(validated_distributions=True, approved_utility=True), ctx(), t)
    assert ok.status == "eligible_for_review"


def test_stand_pat_is_required_and_missing_simulation_blocks():
    no_hold = Decision("n", "d", None, (Option("p", "internal_promotion", incoming=(8,)),), SC)
    with pytest.raises(ValueError, match="stand pat"):
        report(no_hold, ctx(), {})
    with pytest.raises(ValueError, match="no simulated outcomes"):
        report(opts(), ctx(), {"hold": row(0, 0, 0)})
