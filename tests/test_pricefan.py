"""The price-fan card plots every team at (WAR, payroll) and passes its layout gate."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from padres_analytics.detect.candidates import ChartDataset, Column, Mark
from padres_analytics.render.cards import RenderError, _render_dataset

_TEAMS = [
    ("MIA", 35.6, 40.7, 1.14),
    ("MIL", 52.8, 104.4, 1.98),
    ("SDP", 47.0, 193.7, 4.12),
    ("NYY", 53.2, 259.1, 4.87),
    ("NYM", 48.5, 314.3, 6.48),
]


def _dataset(rows: list[list[str | int | float | None]]) -> ChartDataset:
    return ChartDataset(
        title="$4.12M per WAR, 3rd of 5",
        subtitle="What the 2025 Padres paid in payroll for each WAR.",
        as_of=date(2026, 12, 9),
        columns=[
            Column(key="team", label="Team", role="dimension"),
            Column(key="war", label="WAR", role="spatial_x"),
            Column(key="payroll_m", label="Payroll", role="spatial_y", unit="$M"),
            Column(key="m_per_war", label="$/WAR", role="measure", format=".2f"),
        ],
        rows=rows,
        highlight=[Mark(row_index=2, label="Padres")],
        source="Payroll: Spotrac · WAR: Baseball Reference",
        headline="h",
        claim_scope="since_2015",
        population_label="2025 payroll",
        card_hint="pricefan",
    )


def test_price_fan_renders_every_team(tmp_path: Path) -> None:
    out = tmp_path / "fan.png"
    assert _render_dataset(_dataset([list(t) for t in _TEAMS]), out) == "pricefan"
    assert out.stat().st_size > 10_000


def test_price_fan_gate_refuses_labels_that_cannot_be_placed(tmp_path: Path) -> None:
    crowd = [[f"T{i:02d}", 47.0, 193.7, 4.12] for i in range(40)]
    with pytest.raises(RenderError, match="overlaps"):
        _render_dataset(_dataset(crowd), tmp_path / "crowd.png")
