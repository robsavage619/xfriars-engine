"""HypothesisSpec — the constrained MetricSpec that Claude is allowed to emit."""

from __future__ import annotations

import hashlib
import json
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from padres_analytics.detect.registry import MetricSpec

# Lenses a hypothesis may request — kept in sync with scanner._run_metric.
ALLOWED_LENSES: frozenset[str] = frozenset(
    {"rank", "extremeness", "percentile_elite", "milestone_proximity"}
)


class HypothesisWindow(BaseModel):
    """A rolling recency window (last-N-days) for a proposed metric."""

    model_config = ConfigDict(extra="forbid")

    days: int = Field(ge=1, le=120)


class Prediction(BaseModel):
    """A second column the proposed cause should also move, named before anything is scanned."""

    model_config = ConfigDict(extra="forbid")

    value_col: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    direction: Literal["higher", "lower"] = "higher"


class HypothesisSpec(BaseModel):
    """One LLM-proposed scannable metric.

    Mirrors a :class:`~padres_analytics.detect.registry.MetricSpec` but adds a
    free-text ``rationale`` (logged, never rendered) and an optional rolling
    ``window``. The structural fields are hashed into ``spec_hash`` so the
    explored-space ledger can suppress re-proposals; ``rationale`` is excluded
    from the hash so re-wording the same idea still dedups. Unknown fields are refused:
    a proposal that names a cause must not lose it without anyone being told.
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=64)
    rationale: str = Field(min_length=1, max_length=500)

    table: str = Field(min_length=1, max_length=64)
    value_col: str = Field(min_length=1, max_length=64)
    derived_expr: str | None = Field(default=None, max_length=200)
    filter_sql: str = Field(default="", max_length=200)

    metric_type: Literal["rate", "counting", "differential", "ordinal"] = "rate"
    direction: Literal["higher", "lower"] = "higher"
    distribution: Literal["empirical", "normal_ok"] = "empirical"
    value_format: str = Field(default=".3f", max_length=8)
    unit: str = Field(default="", max_length=8)
    coverage: str = Field(default="current MLB season", max_length=64)
    lenses: list[str] = Field(default_factory=lambda: ["rank", "extremeness"])
    milestones: list[float] = Field(default_factory=list, max_length=6)
    window: HypothesisWindow | None = None
    cause: str | None = Field(default=None, max_length=200)
    predicts: Prediction | None = None

    @model_validator(mode="after")
    def _a_cause_must_be_testable(self) -> Self:
        if self.cause and self.predicts is None:
            raise ValueError("a cause needs `predicts`: another column it should also move")
        if self.predicts and self.predicts.value_col.lower() == self.value_col.lower():
            raise ValueError("`predicts` must name a different column from value_col")
        return self

    def spec_hash(self) -> str:
        """Deterministic 16-char identity over the structural (non-prose) fields."""
        fields: dict[str, object] = {
            "table": self.table,
            "value_col": self.value_col,
            "derived_expr": self.derived_expr,
            "filter_sql": self.filter_sql,
            "metric_type": self.metric_type,
            "direction": self.direction,
            "window": self.window.days if self.window else None,
        }
        if self.predicts:  # absent before this field existed, so older hashes stay the same
            fields["predicts"] = [self.predicts.value_col, self.predicts.direction]
        payload = json.dumps(fields, sort_keys=True)
        return hashlib.sha256(payload.encode()).hexdigest()[:16]

    def to_metric_spec(self) -> MetricSpec:
        """Project onto the registry's MetricSpec so the scanner can run it.

        The rolling ``window`` is intentionally *not* projected here — windowing
        is handled by the detector, which gates it on date-column availability.
        """
        return MetricSpec(
            id=self.id,
            label=self.label,
            table=self.table,
            value_col=self.value_col,
            derived_expr=self.derived_expr,
            filter_sql=self.filter_sql,
            metric_type=self.metric_type,
            direction=self.direction,
            distribution=self.distribution,
            value_format=self.value_format,
            unit=self.unit,
            coverage=self.coverage,
            population="adhoc_hypothesis",
            lenses=[lens for lens in self.lenses if lens in ALLOWED_LENSES],
            milestones=self.milestones,
        )
