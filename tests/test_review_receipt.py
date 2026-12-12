"""A card ships only with a SHIP receipt on its exact bytes."""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from padres_analytics.export import ExportError, export_story
from padres_analytics.render import review_receipt as rr
from tests.test_site_export import _seed

pytestmark = pytest.mark.review_gate


@pytest.fixture(autouse=True)
def _receipts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PAD_REVIEW_DIR", str(tmp_path / "receipts"))


def _card(tmp_path: Path) -> Path:
    card = tmp_path / "card.png"
    card.write_bytes(b"\x89PNG\r\n\x1a\n one")
    return card


def test_no_receipt_blocks(tmp_path: Path) -> None:
    with pytest.raises(rr.ReviewError, match="no design review"):
        rr.require_ship(_card(tmp_path))


def test_ship_with_taste_read_passes_and_none_card_passes(tmp_path: Path) -> None:
    card = _card(tmp_path)
    rr.record(card, "SHIP", taste_read=True)
    rr.require_ship(card)
    rr.require_ship(None)


def test_revise_and_unread_taste_block(tmp_path: Path) -> None:
    card = _card(tmp_path)
    rr.record(card, "REVISE", taste_read=True)
    with pytest.raises(rr.ReviewError, match="REVISE"):
        rr.require_ship(card)
    rr.record(card, "SHIP", taste_read=False)
    with pytest.raises(rr.ReviewError, match="taste"):
        rr.require_ship(card)


def test_a_re_render_needs_a_new_review(tmp_path: Path) -> None:
    card = _card(tmp_path)
    rr.record(card, "SHIP", taste_read=True)
    card.write_bytes(card.read_bytes() + b"x")
    with pytest.raises(rr.ReviewError, match="no design review"):
        rr.require_ship(card)


def test_export_story_is_gated(padres_db: duckdb.DuckDBPyConnection, tmp_path: Path) -> None:
    _seed(padres_db, tmp_path, "Tatis barrels 18.2%, 4th in MLB in the Statcast era.")
    with pytest.raises(ExportError, match="no design review"):
        export_story(padres_db, "c1", tmp_path / "out")
    rr.record(tmp_path / "src.png", "SHIP", taste_read=True)
    assert export_story(padres_db, "c1", tmp_path / "out").is_file()
