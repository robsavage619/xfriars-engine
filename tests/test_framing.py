from __future__ import annotations

from pathlib import Path

import pytest

from padres_analytics.render.framing import face_box, measure

# Tatis's headshot (213x320) and the face box OpenCV finds in it.
IMAGE = (213, 320)
FACE = (32, 75, 151, 151)


def test_the_shipped_chin_crop_fails():
    rep = measure(FACE, IMAGE, (262, 252), 0.0)
    assert "face runs off the panel" in rep.issues


def test_too_much_headroom_fails():
    rep = measure(FACE, IMAGE, (262, 316), 0.0)
    assert any("too much headroom" in i for i in rep.issues)


def test_the_current_crop_passes():
    assert measure(FACE, IMAGE, (262, 316), 0.24).ok


def test_a_face_jammed_against_the_top_fails():
    rep = measure(FACE, IMAGE, (262, 316), 1.0)
    assert any("crowds the top" in i for i in rep.issues)


def test_no_face_means_none(tmp_path: Path):
    import cv2
    import numpy as np

    blank = tmp_path / "blank.png"
    cv2.imwrite(str(blank), np.full((200, 200), 128, dtype=np.uint8))
    assert face_box(blank) is None


@pytest.mark.skipif(
    not Path("data/mlb_assets/photos/665487.png").exists(), reason="photo not cached"
)
def test_the_detector_finds_tatis_where_the_constants_say():
    _, y, _, h = face_box(Path("data/mlb_assets/photos/665487.png")) or (0, 0, 0, 0)
    assert abs(y - FACE[1]) <= 6 and abs(h - FACE[3]) <= 12


PHOTO = Path("data/mlb_assets/photos/665487.png")
needs_photo = pytest.mark.skipif(not PHOTO.exists(), reason="photo not cached")


class _Page:
    """Stands in for a Playwright page: answers the panel probe, records the refit."""

    def __init__(self, pw: float, ph: float, y: float, probe: bool = True) -> None:
        self.probe = {"pw": pw, "ph": ph, "x": "50%", "y": y, "pct": True} if probe else None
        self.set: list[object] | None = None

    def evaluate(self, js: str, arg: list[object] | None = None):
        if arg is not None:
            self.set = arg
            return None
        return self.probe


@needs_photo
def test_the_gate_leaves_a_good_crop_alone():
    from padres_analytics.render.cards import _frame_photo

    page = _Page(262, 316, 24)
    assert _frame_photo(page, str(PHOTO)) == []
    assert page.set is None


@needs_photo
def test_the_gate_refits_a_bad_crop_and_passes_it():
    from padres_analytics.render.cards import _frame_photo

    page = _Page(262, 316, 0)
    assert _frame_photo(page, str(PHOTO)) == []
    assert page.set is not None and page.set[0] == "50%"
    assert 0 < float(page.set[1]) < 100  # type: ignore[arg-type]


@needs_photo
def test_the_gate_blocks_a_panel_the_face_cannot_fit():
    from padres_analytics.render.cards import _frame_photo

    problems = _frame_photo(_Page(262, 100, 0), str(PHOTO))
    assert problems and problems[0].startswith("photo framing:")


def test_the_gate_skips_a_card_with_no_photo():
    from padres_analytics.render.cards import _frame_photo

    assert _frame_photo(_Page(262, 316, 0), None) == []
    assert _frame_photo(_Page(262, 316, 0, probe=False), "x.png") == []
