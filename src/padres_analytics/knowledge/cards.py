"""Metric cards: what a metric is, where that comes from and how far it has been tested.

A card is a claim about a metric with a source for the definition. `evidence_level` says
how far it has been checked: `definition_sourced` (a primary source states it),
`measured` (the repo's own data gave its persistence or reliability) or `held_out_validated`
(a predictive relationship beat its baseline on unseen years). A card never moves up a level
without the matching record.
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from padres_analytics.detect.relations import Definition, Library, Relationship, RelType
from padres_analytics.learn.lab import Record, Text

HITTING = Path(__file__).with_name("hitting.toml")
Level = Literal["definition_sourced", "measured", "held_out_validated"]
Direction = Literal["higher_is_better", "lower_is_better", "context_dependent", "descriptive"]


class Source(Record):
    """A primary or reference page and what it was used to support."""

    url: Text
    accessed: Text
    supports: Text


class Link(Record):
    """A claimed relationship to another card, with how it would be shown false."""

    target: Text
    kind: RelType
    falsifier: Text


class Card(Record):
    """One metric at one provider and grain."""

    id: Text
    name: Text
    domain: Text
    provider: Text
    vintage: Text
    grain: Text
    definition: Text
    formula: Text
    numerator: Text
    denominator: Text
    unit: Text
    inputs: list[Text]
    direction: Direction
    applies_from: int
    sample_limits: Text
    contextual_influences: list[Text]
    competing_explanations: list[Text]
    failure_conditions: list[Text]
    sources: list[Source] = Field(min_length=1)
    evidence_level: Level
    family: Text | None = None
    park_adjusted: bool | None = None
    location_based: bool = False
    measured: dict[Text, float | int | str | list[float]] = Field(default_factory=dict)
    links: list[Link] = Field(default_factory=list)

    @model_validator(mode="after")
    def _earned(self) -> Card:
        if self.evidence_level != "definition_sourced" and not self.measured:
            raise ValueError(f"{self.id}: level {self.evidence_level} needs measured results")
        return self


def load_cards(path: Path = HITTING) -> dict[str, Card]:
    """Read cards from a TOML file of `[[card]]` tables.

    Raises:
        ValueError: On a repeated id, a link to an unknown card, or an invalid card.
    """
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    cards: dict[str, Card] = {}
    for item in raw.get("card", []):
        card = Card.model_validate(item)
        if card.id in cards:
            raise ValueError(f"repeated card {card.id}")
        cards[card.id] = card
    for card in cards.values():
        for link in card.links:
            if link.target not in cards:
                raise ValueError(f"{card.id} links to unknown card {link.target}")
    return cards


def to_library(cards: dict[str, Card]) -> Library:
    """Seed the relations library from cards, so its checks run on sourced definitions."""
    lib = Library()
    for c in cards.values():
        lib.add(
            Definition(
                id=c.id,
                provider=c.provider,
                vintage=c.vintage,
                grain=c.grain,
                numerator=c.numerator,
                denominator=c.denominator,
                unit=c.unit,
                inputs=frozenset(c.inputs),
                family=c.family,
                park_adjusted=c.park_adjusted,
                location_based=c.location_based,
            )
        )
    for c in cards.values():
        for link in c.links:
            lib.relate(Relationship(c.id, link.target, link.kind, link.falsifier))
    return lib
