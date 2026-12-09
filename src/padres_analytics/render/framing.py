"""Judge how a headshot sits in its panel: headroom, chin room and eye line.

A card's photo panel crops the source image (CSS ``object-fit: cover``). This maps a
detected face box through that crop and reports where the face lands, so a bad frame
fails a number instead of waiting for someone to notice it.

Conventions (portrait photography, not physics): the eye line sits in the upper half
of the frame, near the upper third; the chin never touches or leaves the frame.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path

# Haar frontal-face boxes run brow to chin; the eyes sit about 40% of the way down.
EYE_FRACTION = 0.40
EYE_LINE_RANGE = (0.30, 0.50)
MIN_CHIN_ROOM = 0.08


@dataclass(frozen=True)
class FramingReport:
    """Where a face lands in a panel, as fractions of the panel height."""

    eye_line: float
    chin_room: float
    face_height: float
    issues: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """True when nothing was flagged."""
        return not self.issues


def face_box(path: Path) -> tuple[int, int, int, int] | None:
    """Return the largest frontal face as ``(x, y, w, h)`` in source pixels, or None."""
    import cv2

    img = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    if img is None:
        return None
    cascade = cv2.CascadeClassifier(
        str(Path(cv2.__file__).parent / "data" / "haarcascade_frontalface_default.xml")
    )
    found = cascade.detectMultiScale(img, 1.1, 5, minSize=(40, 40))
    if len(found) == 0:
        return None
    x, y, w, h = max(found, key=lambda b: int(b[2]) * int(b[3]))
    return int(x), int(y), int(w), int(h)


def measure(
    face: tuple[int, int, int, int],
    image: tuple[int, int],
    panel: tuple[int, int],
    pos_y: float = 0.0,
) -> FramingReport:
    """Map a face box through ``object-fit: cover`` and judge the result.

    Args:
        face: ``(x, y, w, h)`` of the face in source pixels.
        image: ``(width, height)`` of the source image.
        panel: ``(width, height)`` of the panel it is drawn into.
        pos_y: CSS ``object-position`` y as a fraction (0 = top of the photo).

    Returns:
        The eye line and chin room as fractions of panel height, with any issues.
    """
    (iw, ih), (pw, ph) = image, panel
    _, fy, _, fh = face
    scale = max(pw / iw, ph / ih)
    top = (ph - ih * scale) * pos_y + fy * scale
    bottom = top + fh * scale
    eye_line = (top + EYE_FRACTION * fh * scale) / ph
    chin_room = (ph - bottom) / ph
    issues: list[str] = []
    if top < 0 or bottom > ph:
        issues.append("face runs off the panel")
    elif chin_room < MIN_CHIN_ROOM:
        issues.append(f"chin room {chin_room:.0%} is under {MIN_CHIN_ROOM:.0%}")
    if eye_line > EYE_LINE_RANGE[1]:
        issues.append(f"eye line at {eye_line:.0%}: too much headroom")
    elif eye_line < EYE_LINE_RANGE[0]:
        issues.append(f"eye line at {eye_line:.0%}: face crowds the top edge")
    return FramingReport(eye_line, chin_room, fh * scale / ph, issues)


def fit_pos_y(
    face: tuple[int, int, int, int],
    image: tuple[int, int],
    panel: tuple[int, int],
    target: float = 0.42,
) -> float:
    """Return the ``object-position`` y (0 to 1) that puts the eye line at ``target``."""
    (iw, ih), (pw, ph) = image, panel
    _, fy, _, fh = face
    scale = max(pw / iw, ph / ih)
    slack = ph - ih * scale
    if slack >= 0:
        return 0.0
    eye = (fy + EYE_FRACTION * fh) * scale
    return min(1.0, max(0.0, (target * ph - eye) / slack))


def main(argv: list[str]) -> int:
    """CLI: ``framing PHOTO PANEL_W PANEL_H [POS_Y]``. Exit 1 on any issue."""
    photo = Path(argv[0])
    pw, ph = int(argv[1]), int(argv[2])
    pos_y = float(argv[3]) if len(argv) > 3 else 0.0
    face = face_box(photo)
    if face is None:
        print(f"{photo.name}: no face found, cannot judge framing")
        return 2
    from PIL import Image

    with Image.open(photo) as im:
        rep = measure(face, im.size, (pw, ph), pos_y)
    print(f"eye line {rep.eye_line:.0%}, chin room {rep.chin_room:.0%}")
    for issue in rep.issues:
        print(f"FAIL: {issue}")
    return 0 if rep.ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
