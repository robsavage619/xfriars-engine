from __future__ import annotations

from padres_analytics.render.handmade import marker_bg, marker_svg, wobble


def test_marker_is_deterministic_and_unique_per_seed() -> None:
    assert marker_svg(4) == marker_svg(4)
    assert marker_svg(4) != marker_svg(5)


def test_marker_has_two_passes_and_dry_streaks() -> None:
    svg = marker_svg(1)
    assert svg.count("<polygon") == 2
    assert svg.count("<line") >= 4


def test_marker_bg_is_a_css_url_with_no_raw_angle_brackets() -> None:
    bg = marker_bg(2)
    assert bg.startswith('url("data:image/svg+xml;utf8,') and "<" not in bg


def test_wobble_stays_within_amplitude() -> None:
    assert all(abs(wobble(s, 1.5)) <= 1.5 for s in range(50))
    assert wobble(3, 1.0) == wobble(3, 1.0)


def test_cream_marker_is_opaque_paper_color_not_yellow() -> None:
    svg = marker_svg(1, cream=True)
    assert "#F7F3E8" in svg and "#FFE14D" not in svg
    assert marker_svg(1) != svg
