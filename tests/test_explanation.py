from __future__ import annotations

import pytest
from pydantic import ValidationError

from padres_analytics.detect.rate_change import decompose
from padres_analytics.study.explanation import Explanation, build

ALT = ["the schedule changed", "a different pitch mix"]


def _d():
    return decompose(
        {"a": 0.25, "b": 0.75}, {"a": 0.3, "b": 0.1}, {"a": 0.75, "b": 0.25}, {"a": 0.3, "b": 0.1}
    )


def test_pitch_mix_fixture_records_all_change_as_mix_with_nothing_unresolved():
    e = build(_d(), "rate rose .15 to .25", ALT, "split by count", "mix explains the change")
    assert e.mix == pytest.approx(0.10) and e.within == pytest.approx(0.0)
    assert e.unresolved == pytest.approx(0.0, abs=1e-10)


def test_unsupported_overlap_is_kept_apart_and_the_record_still_closes():
    d = decompose({"a": 0.5, "b": 0.5}, {"a": 0.2}, {"a": 0.5, "b": 0.5}, {"a": 0.2, "b": 0.4})
    e = build(
        d, "new category", ALT, "wait for rates", "descriptive only", data_gaps=["no b in period 0"]
    )
    assert e.unsupported == pytest.approx(0.2) and e.data_gaps == ["no b in period 0"]


def test_a_record_whose_parts_do_not_close_is_refused():
    with pytest.raises(ValidationError):
        Explanation(
            root_change="x", delta=1.0, mix=0.1, within=0.1, unsupported=0.0, unresolved=0.0,
            contradictions=[], data_gaps=[], alternatives=ALT, next_test="t",
            strongest_claim="c", pitch_choice_conditioned=False,
        )  # fmt: skip


@pytest.mark.parametrize("alts", [["one"], ["same", "same"], ["a", "b", "c"]])
def test_exactly_two_distinct_alternatives_are_required(alts):
    with pytest.raises(ValueError):
        build(_d(), "x", alts, "t", "c")
