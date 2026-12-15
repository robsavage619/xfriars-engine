from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from padres_analytics.detect.relations import RelationError
from padres_analytics.knowledge.cards import load_cards, to_library

CARD = """
[[card]]
id = "{id}"
name = "Barrel rate"
domain = "hitting"
provider = "Baseball Savant"
vintage = "2026"
grain = "player-season"
definition = "share of batted balls in the barrel zone"
formula = "barrels / batted ball events"
numerator = "barrels"
denominator = "batted ball events"
unit = "percent"
inputs = ["exit_velocity", "launch_angle"]
direction = "higher_is_better"
applies_from = 2015
sample_limits = "needs about 50 batted balls"
contextual_influences = ["park"]
competing_explanations = ["selection"]
failure_conditions = ["tracking outage"]
evidence_level = "{level}"
family = "contact_quality"
park_adjusted = false
{extra}
[[card.sources]]
url = "https://example.test/glossary"
accessed = "2026-12-15"
supports = "definition"
"""


def write(tmp_path: Path, *blocks: str) -> Path:
    p = tmp_path / "c.toml"
    p.write_text("\n".join(blocks))
    return p


def test_a_sourced_card_loads_and_seeds_the_relations_library(tmp_path):
    p = write(tmp_path, CARD.format(id="barrel_rate", level="definition_sourced", extra=""))
    cards = load_cards(p)
    lib = to_library(cards)
    d = lib.defs["barrel_rate"]
    assert d.provider == "Baseball Savant" and d.family == "contact_quality"
    assert lib.compound_eligible(["barrel_rate"]) == ["barrel_rate"]


def test_a_level_above_definition_needs_measured_results_and_a_source(tmp_path):
    bad = CARD.format(id="x", level="measured", extra="")
    with pytest.raises(ValidationError, match="needs measured"):
        load_cards(write(tmp_path, bad))
    nosrc = CARD.format(id="x", level="definition_sourced", extra="").split("[[card.sources]]")[0]
    with pytest.raises(ValidationError):
        load_cards(write(tmp_path, nosrc))


def test_repeated_ids_unknown_links_and_exact_cycles_are_refused(tmp_path):
    a = CARD.format(id="a", level="definition_sourced", extra="")
    with pytest.raises(ValueError, match="repeated"):
        load_cards(write(tmp_path, a, a))
    link = '[[card.links]]\ntarget = "ghost"\nkind = "predictive"\nfalsifier = "no gain"\n'
    with_link = CARD.format(id="a", level="definition_sourced", extra="").replace(
        "[[card.sources]]", link + "[[card.sources]]"
    )
    with pytest.raises(ValueError, match="unknown card"):
        load_cards(write(tmp_path, with_link))


def test_an_exact_cycle_between_cards_is_refused_when_the_library_is_seeded(tmp_path):
    def linked(i, other):
        link = f'[[card.links]]\ntarget = "{other}"\nkind = "identity"\nfalsifier = "mismatch"\n'
        return CARD.format(id=i, level="definition_sourced", extra="").replace(
            "[[card.sources]]", link + "[[card.sources]]"
        )

    cards = load_cards(write(tmp_path, linked("a", "b"), linked("b", "a")))
    with pytest.raises(RelationError, match="cycle"):
        to_library(cards)
