from __future__ import annotations

from padres_analytics.render.creases import crease_svg


def test_same_seed_same_folds_different_seed_differs() -> None:
    assert crease_svg(7) == crease_svg(7)
    assert crease_svg(7) != crease_svg(8)


def test_two_overlays_with_blend_modes_and_no_pointer_capture() -> None:
    svg = crease_svg(1)
    assert svg.count("<svg") == 2
    assert "mix-blend-mode:multiply" in svg and "mix-blend-mode:screen" in svg
    assert svg.count("pointer-events:none") == 2


def test_fold_darkness_stays_subtle() -> None:
    import re

    opacities = [float(o) for o in re.findall(r'opacity="([0-9.]+)"', crease_svg(3))]
    dark = [o for o in opacities if o < 0.2]
    assert max(dark) <= 0.15
