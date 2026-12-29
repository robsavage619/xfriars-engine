"""The explanatory visuals print only figures the repo's own docs state."""

from __future__ import annotations

from pathlib import Path

import pytest

from padres_analytics.render import readme_visuals as rv

ROOT = Path(__file__).resolve().parents[1]
EVALUATION = (ROOT / "docs" / "evaluation.md").read_text(encoding="utf-8")


def test_bits_are_in_the_evaluation_doc() -> None:
    flat = " ".join(EVALUATION.split())
    assert "3.3 bits" in flat and "36 family pairs" in flat and "5.2 bits" in flat
    assert (rv.BITS["found"], rv.BITS["search"], rv.BITS["pairs"]) == (3.3, 5.2, 36)


def test_coverage_windows_match_the_project_rules() -> None:
    claude = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
    for text in ("2010+", "2015+", "1871+", "1880 to 2009"):
        assert text in claude, text
    assert rv.WINDOWS == {
        "bwar": 1871,
        "retro_from": 1880,
        "retro_to": 2009,
        "api": 2010,
        "statcast": 2015,
    }


@pytest.mark.parametrize("name", list(rv.VISUALS))
def test_each_visual_is_well_formed_svg_that_prints_its_figures(name: str) -> None:
    compose, _ = rv.VISUALS[name]
    svg = compose()
    assert svg.startswith("<svg") and svg.endswith("</svg>")
    assert svg.count("<text") == svg.count("</text>")
    needles = {
        "coverage": ["1871", "1880 to 2009", "2010 on", "2015 on"],
        "interest_ledger": ["+3.3", "5.2", "36 family pairs"],
    }[name]
    for needle in needles:
        assert needle in svg, needle
