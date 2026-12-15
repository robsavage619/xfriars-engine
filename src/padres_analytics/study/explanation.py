"""Private explanation record (plan section 3.3, item 5).

Built from `detect.rate_change.Decomposition` numbers. Nothing here computes a stat:
it checks that the supplied contributions close to the change and that every required
field is present, so a writer can select only verified statements.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import Field, model_validator

from padres_analytics.detect.rate_change import TOL, Decomposition
from padres_analytics.learn.lab import Record, Text


class Explanation(Record):
    """One change, its exact contributions, and the limits on what may be said."""

    root_change: Text
    delta: float
    mix: float
    within: float
    unsupported: float
    unresolved: float
    contradictions: list[Text]
    data_gaps: list[Text]
    alternatives: Annotated[list[Text], Field(min_length=2, max_length=2)]
    next_test: Text
    strongest_claim: Text
    pitch_choice_conditioned: bool

    @model_validator(mode="after")
    def _closes(self) -> Explanation:
        gap = self.delta - (self.mix + self.within + self.unsupported)
        if abs(gap - self.unresolved) > TOL:
            raise ValueError("unresolved must equal delta minus mix, within and unsupported")
        if self.alternatives[0] == self.alternatives[1]:
            raise ValueError("the two alternative explanations must differ")
        return self


def build(
    d: Decomposition,
    root_change: str,
    alternatives: list[str],
    next_test: str,
    strongest_claim: str,
    contradictions: list[str] | None = None,
    data_gaps: list[str] | None = None,
    pitch_choice_conditioned: bool = False,
) -> Explanation:
    """Record a decomposition. Unresolved is whatever the parts leave of the change.

    Raises:
        ValueError: On a missing field, one alternative twice, or a count other than two.
    """
    return Explanation(
        root_change=root_change,
        delta=d.delta,
        mix=d.mix,
        within=d.within,
        unsupported=d.unsupported,
        unresolved=d.delta - (d.mix + d.within + d.unsupported),
        contradictions=contradictions or [],
        data_gaps=data_gaps or [],
        alternatives=alternatives,
        next_test=next_test,
        strongest_claim=strongest_claim,
        pitch_choice_conditioned=pitch_choice_conditioned,
    )
