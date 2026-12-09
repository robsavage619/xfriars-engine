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
