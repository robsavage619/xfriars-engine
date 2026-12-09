"""The nameplate card draws one plate per player, and its gate blocks a card that does not."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from padres_analytics.detect.candidates import ChartDataset, Column, Mark
from padres_analytics.render.cards import (
    NAMEPLATE_CHECK,
    RenderError,
    _html_to_png,
    _render_dataset,
)

_PAGE = """<html><body><svg width="100" height="100" data-years="1">
<g data-year="2026" data-count="{count}"><g data-box="10,10,40,20"><rect x="10" y="10"
width="40" height="20"/></g></g></svg><div id="chart-ready"></div></body></html>"""


def _dataset() -> ChartDataset:
    return ChartDataset(
        title="2 DEADLINE ADDITIONS IN 2026",
        subtitle="Players acquired by trade on deadline day or in the 30 days before it",
        as_of=date(2026, 12, 9),
        columns=[
            Column(key="year", label="Year", role="dimension"),
            Column(key="adds", label="Players", role="measure", format="d"),
            Column(key="players", label="Acquired", role="label"),
            Column(key="deadline", label="Deadline", role="label"),
        ],
        rows=[
            ["2024", 0, "", "Jul 30"],
            ["2025", 3, "Freddy Fermin; Ramón Laureano; Fernando Tatis Jr.", "Jul 31"],
            ["2026", 2, "Casey Mize; Robbie Ray", "Aug 3"],
        ],
        highlight=[Mark(row_index=2, label="2026")],
        source="MLB Stats API transactions",
        headline="The Padres added 2 players at the 2026 deadline",
        claim_scope="since_2010",
        card_hint="nameplates",
    )


def test_nameplate_card_renders_through_its_gate(tmp_path: Path) -> None:
    out = tmp_path / "card.png"
    assert _render_dataset(_dataset(), out) == "nameplates"
    assert out.stat().st_size > 10_000


def test_gate_blocks_a_stack_that_does_not_match_its_count(tmp_path: Path) -> None:
    _html_to_png(_PAGE.format(count=1), tmp_path / "ok.png", 100, 100, NAMEPLATE_CHECK)
    with pytest.raises(RenderError, match="1 plates for 2"):
        _html_to_png(_PAGE.format(count=2), tmp_path / "bad.png", 100, 100, NAMEPLATE_CHECK)
