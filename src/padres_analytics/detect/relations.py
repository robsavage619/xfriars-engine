"""Typed metric definitions and relationships for research inference.

A separate layer: it does not change `registry.py` or any public output. An
unclassified metric is ineligible for compound evidence, a derived metric that
reads the same primitive inputs as another counts as the same evidence, and an
exact calculation cannot depend on itself.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from padres_analytics.detect.registry import MetricSpec

TOL = 1e-10
RelType = Literal["identity", "shared_inputs", "context", "predictive", "mechanism", "intervention"]
EXACT = ("identity", "shared_inputs")
ERA_BOUNDARY = 2026  # plate_x/plate_z: front of plate through 2025, middle from 2026


class RelationError(ValueError):
    """A definition, relationship or comparison broke a rule."""


@dataclass(frozen=True)
class Definition:
    """One metric at one provider, vintage and grain."""

    id: str
    provider: str
    vintage: str
    grain: str
    numerator: str
    denominator: str
    unit: str
    inputs: frozenset[str]
    family: str | None = None
    park_adjusted: bool | None = None
    location_based: bool = False


@dataclass(frozen=True)
class Relationship:
    """A directed claim between two definitions."""

    source: str
    target: str
    kind: RelType
    falsifier: str


@dataclass
class Library:
    """Definitions plus relationships, with the checks that make them usable."""

    defs: dict[str, Definition] = field(default_factory=dict)
    rels: list[Relationship] = field(default_factory=list)

    def add(self, d: Definition) -> None:
        """Add a definition once. A repeated ID with different content is refused."""
        if d.id in self.defs and self.defs[d.id] != d:
            raise RelationError(f"{d.id} already defined differently")
        self.defs[d.id] = d

    def relate(self, r: Relationship) -> None:
        """Add a relationship between known definitions; exact ones must stay acyclic."""
        if r.source not in self.defs or r.target not in self.defs:
            raise RelationError("both ends must be defined")
        if not r.falsifier.strip():
            raise RelationError("a relationship needs a falsifier")
        if r.kind in EXACT and self._reaches(r.target, r.source):
            raise RelationError(f"{r.source} -> {r.target} closes an exact cycle")
        self.rels.append(r)

    def _reaches(self, start: str, goal: str) -> bool:
        seen: set[str] = set()
        stack = [start]
        while stack:
            cur = stack.pop()
            if cur == goal:
                return True
            if cur in seen:
                continue
            seen.add(cur)
            stack.extend(r.target for r in self.rels if r.kind in EXACT and r.source == cur)
        return False

    def causal_reverse(self, target: str) -> list[str]:
        """Sources that point at `target`. Looking up never reverses direction or kind."""
        return [r.source for r in self.rels if r.target == target]

    def compound_eligible(self, ids: list[str]) -> list[str]:
        """IDs that may support compound evidence. Unclassified or unknown ones may not."""
        return [i for i in ids if i in self.defs and self.defs[i].family]

    def evidence_units(self, ids: list[str]) -> int:
        """Independent evidence count: definitions on the same inputs count once."""
        return len({self.defs[i].inputs for i in ids})


def rate(numerator: float, denominator: float) -> float | None:
    """Pooled counts divided, or None when the denominator is zero."""
    return None if denominator == 0 else numerator / denominator


def comparable(a: Definition, year_a: int, b: Definition, year_b: int) -> None:
    """Refuse comparisons that mix definitions, park treatment or measurement eras.

    Raises:
        RelationError: On a different provider, vintage or park treatment, or on a
            location-based pair that straddles the 2025/2026 measurement change.
    """
    if (a.provider, a.vintage, a.grain) != (b.provider, b.vintage, b.grain):
        raise RelationError("different provider, vintage or grain")
    if a.park_adjusted != b.park_adjusted or a.park_adjusted is None:
        raise RelationError("park treatment differs or is unknown")
    if (a.location_based or b.location_based) and (
        (year_a >= ERA_BOUNDARY) != (year_b >= ERA_BOUNDARY)
    ):
        raise RelationError("location metrics straddle the plate_x/plate_z measurement change")


def check_join_grain(rows_before: int, rows_after: int) -> None:
    """Refuse a join that multiplied rows, such as PA rows repeated per pitch."""
    if rows_after != rows_before:
        raise RelationError(f"join changed the row count from {rows_before} to {rows_after}")


def identity_holds(lhs: float, rhs: float, half_unit_bounds: float = 0.0) -> bool:
    """True when two sides agree within 1e-10 plus any propagated rounding bound."""
    return abs(lhs - rhs) <= TOL + half_unit_bounds


def seed(metrics: list[MetricSpec]) -> Library:
    """One definition per registry metric, with everything the registry does not say unrecorded.

    Provider, vintage, numerator, denominator, family and park treatment are not
    stated by a `MetricSpec`, so they stay `unclassified` or `None`. Nothing is
    inferred, and every seeded metric is ineligible for compound evidence until
    a person classifies it.
    """
    lib = Library()
    for m in metrics:
        source = m.derived_expr or f"{m.table}.{m.value_col}"
        lib.add(
            Definition(
                id=m.id,
                provider="unclassified",
                vintage="unrecorded",
                grain=m.grain,
                numerator="unrecorded",
                denominator="unrecorded",
                unit=m.unit or "unrecorded",
                inputs=frozenset({source}),
                family=None,
                park_adjusted=None,
                location_based=False,
            )
        )
    return lib
