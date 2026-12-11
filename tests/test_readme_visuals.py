"""The README visuals print only figures the repo's own docs state."""

from __future__ import annotations

from pathlib import Path

import pytest

from padres_analytics.render import readme_visuals as rv

ROOT = Path(__file__).resolve().parents[1]
DECISIONS = (ROOT / "DECISIONS.md").read_text(encoding="utf-8")
EVALUATION = (ROOT / "docs" / "evaluation.md").read_text(encoding="utf-8")


def test_luck_figures_are_in_adr_012() -> None:
    for text in ("291 hitters", "210 (72%)", "+0.024", "75% improved", "+0.022", "+0.002", "0.010"):
        assert text in DECISIONS, text
    assert rv.LUCK["hitters"] == 291 and rv.LUCK["rose"] == 210
    assert rv.LUCK["gap"] == 0.024 and rv.LUCK["control"] == 0.022
    assert round(rv.LUCK["gap"] - rv.LUCK["control"], 3) == rv.LUCK["edge"]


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
        "gauntlet": ["38 detectors", "+.024 rebound", "Digit audit"],
        "luck_reversal": ["+.024", "+.022", "+.002", "291 hitters", "72%", "75%"],
        "coverage": ["1871", "1880 to 2009", "2010 on", "2015 on"],
        "interest_ledger": ["+3.3", "5.2", "36 family pairs"],
    }[name]
    for needle in needles:
        assert needle in svg, needle


def test_gauntlet_has_four_gates_and_ten_stations() -> None:
    assert len(rv._STAGES) == 10
    assert sum(1 for *_, gate in rv._STAGES if gate) == 4
