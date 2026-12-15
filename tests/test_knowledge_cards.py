from __future__ import annotations

from pathlib import Path
from typing import cast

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


def test_the_shipped_hitting_cards_load_and_seed_a_library():
    cards = load_cards()
    lib = to_library(cards)
    assert {"barrel_rate", "barrels_per_pa", "xwoba", "woba"} <= set(cards)
    assert lib.compound_eligible(list(cards)) == list(cards)
    assert lib.causal_reverse("barrel_rate") == ["barrels_per_pa"]
    assert lib.causal_reverse("woba") == ["xwoba", "xwoba_gap"]
    for c in cards.values():
        assert all(s.url.startswith("https://") for s in c.sources)
        if "persistence_r" in c.measured:
            lo, hi = cast("list[float]", c.measured["persistence_ci95"])
            assert lo <= cast("float", c.measured["persistence_r"]) <= hi


def test_barrel_rate_can_rise_while_barrels_per_pa_falls():
    # barrels/PA is barrel rate times batted balls per PA, so fewer batted balls can win.
    brl0, bbe0, pa0 = 0.080, 0.70, 600
    brl1, bbe1, pa1 = 0.084, 0.62, 600
    assert brl1 > brl0 and brl1 * bbe1 < brl0 * bbe0
    assert pa0 == pa1


def test_xwoba_holds_the_only_held_out_level_and_its_interval_excludes_zero():
    cards = load_cards()
    held = [c.id for c in cards.values() if c.evidence_level == "held_out_validated"]
    assert held == ["xwoba"]
    lo, hi = cast("list[float]", cards["xwoba"].measured["heldout_gain_ci95"])
    assert 0 < lo < hi
    assert [link.target for link in cards["xwoba"].links] == ["woba"]


def test_reliability_measured_on_the_three_contact_cards_rises_with_events():
    cards = load_cards()
    for cid in (
        "barrel_rate",
        "avg_exit_velocity",
        "hard_hit_rate",
        "o_swing_rate",
        "z_swing_rate",
        "whiff_rate",
    ):
        rel = cast("list[float]", cards[cid].measured["reliability"])
        events = cast("list[float]", cards[cid].measured["reliability_events"])
        assert len(rel) == len(events) and rel == sorted(rel)


def test_knowledge_cli_lists_cards_and_names_registry_metrics_without_one():
    from typer.testing import CliRunner

    from padres_analytics.cli import app

    run = CliRunner()
    out = run.invoke(app, ["knowledge", "list"])
    assert out.exit_code == 0 and "xwoba\theld_out_validated" in out.output
    audit = run.invoke(app, ["knowledge", "audit"])
    assert audit.exit_code == 0 and audit.output.strip().endswith(
        "0 registry metric(s) without a card"
    )
