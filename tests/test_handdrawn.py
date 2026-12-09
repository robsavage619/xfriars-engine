"""The drift gate fails a render when a hand-drawn mark leaves its data position."""

from __future__ import annotations

from pathlib import Path

import pytest

from padres_analytics.render.cards import DRIFT_CHECK, RenderError, _html_to_png

_PAGE = """<html><body><svg width="100" height="100">
<g data-expect="{ex},{ey}"><circle cx="50" cy="50" r="4"/></g></svg>
<div id="chart-ready"></div></body></html>"""


def test_drift_gate_passes_a_mark_on_its_data_position(tmp_path: Path) -> None:
    _html_to_png(_PAGE.format(ex=50, ey=50), tmp_path / "ok.png", 100, 100, DRIFT_CHECK)


def test_drift_gate_blocks_a_mark_five_pixels_off(tmp_path: Path) -> None:
    with pytest.raises(RenderError, match="drifted"):
        _html_to_png(_PAGE.format(ex=55, ey=50), tmp_path / "bad.png", 100, 100, DRIFT_CHECK)
