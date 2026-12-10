from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from itertools import pairwise
from pathlib import Path

import pytest

from padres_analytics.render import mlb_assets
from padres_analytics.render.cards import RenderError
from padres_analytics.render.start_card import render_start_card, start_card_html


@pytest.fixture(autouse=True)
def _fake_logos(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mlb_assets, "team_logo_uri", lambda i: f"data:image/svg+xml;base64,TEAM{i}")


def _facts(baseline: bool = True, finding: bool = True) -> dict:
    facts = {
        "game_pk": 777001,
        "game_date": "2026-06-21",
        "pitcher_id": 592001,
        "pitcher_name": "Test Pitcher",
        "opponent": "LAD",
        "opponent_id": 119,
        "home_away": "home",
        "is_postseason": True,
        "is_starter": True,
        "short_outing": True,
        "line": {
            "ip": "4.1",
            "h": 6,
            "r": 4,
            "er": 4,
            "bb": 2,
            "k": 5,
            "pitches": 88,
            "decision": "L",
        },
        "pitches": [
            {
                "pitch_type": "FF",
                "count": 40,
                "share_pct": 45.5,
                "avg_mph": 94.1,
                "baseline_mph": 93.7 if baseline else None,
                "baseline_starts": 5 if baseline else 0,
                "delta_mph": 0.4 if baseline else None,
                "swings": 14,
                "whiffs": 3,
            },
            {
                "pitch_type": "SL",
                "count": 30,
                "share_pct": 34.1,
                "avg_mph": 85.2,
                "baseline_mph": 86.0 if baseline else None,
                "baseline_starts": 5 if baseline else 0,
                "delta_mph": -0.8 if baseline else None,
                "swings": 12,
                "whiffs": 6,
            },
        ],
        "baseline_note": "Baseline: 5 earlier starts" if baseline else "First start",
        "swings": [
            {"x": 0.2, "z": 2.5, "whiff": True, "pitch_type": "SL"},
            {"x": -0.9, "z": 1.2, "whiff": False, "pitch_type": "FF"},
            {"x": 1.4, "z": 3.9, "whiff": True, "pitch_type": "SL"},
        ],
        "zone": {
            "sz_top": 3.4,
            "sz_bot": 1.6,
            "half_width": 0.83,
            "plate_half_width": 0.71,
        },
        "region_counts": {
            "in_zone_whiffs": 4,
            "chase_whiffs": 5,
            "in_zone_swings": 17,
            "chase_swings": 9,
        },
        "axis": {"x_min": -2.0, "x_max": 2.0, "z_min": 0.5, "z_max": 4.5},
    }
    if finding:
        facts["finding"] = {
            "pitches_compared": 2,
            "faster_than_baseline": 1,
            "all_faster": False,
            "fastest_gain_pitch": "FF",
            "fastest_gain_mph": 0.4,
            "all_slower": False,
            "biggest_change_pitch": "FF",
            "biggest_change_mph": 0.4,
            "whiffs_on_chases": 1,
            "chases": 9,
        }
    return facts


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.skip = False
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        self.skip = tag in {"style", "script"}

    def handle_endtag(self, tag: str) -> None:
        self.skip = False

    def handle_data(self, data: str) -> None:
        if not self.skip:
            self.parts.append(data)


def _visible_text(html: str) -> str:
    p = _Text()
    p.feed(html)
    return " ".join(p.parts)


@pytest.mark.parametrize("finding", [True, False])
@pytest.mark.parametrize("baseline", [True, False])
def test_every_digit_comes_from_facts(baseline: bool, finding: bool) -> None:
    facts = _facts(baseline, finding)
    if finding and baseline:
        facts["finding"]["all_faster"] = True
    blob = json.dumps(facts)
    text = _visible_text(start_card_html(facts))
    nums = re.findall(r"\d+(?:\.\d+)?", text)
    assert nums
    missing = [n for n in nums if n not in blob]
    assert not missing, missing
    assert "Short outing" in text and "Postseason" in text
    assert "Loss" in text and "Four-seam" in text
    assert "3/14" in text and "Missed / swings" in text
    assert "whiffs on" not in text
    assert "IN THE ZONE" not in text
    assert ("earned runs in 4.1 IP" in text) == finding


def test_renders_png(tmp_path: Path) -> None:
    out = tmp_path / "start.png"
    try:
        render_start_card(_facts(), out)
    except RenderError as exc:
        pytest.skip(f"Playwright cannot launch here (HTML tested only): {exc}")
    assert out.read_bytes()[:4] == b"\x89PNG"


def _extra(code: str, n: int) -> dict:
    return {
        "pitch_type": code, "count": 1, "share_pct": 1.5, "avg_mph": 80.1,
        "baseline_mph": None, "baseline_starts": 0, "delta_mph": None,
        "swings": 1, "whiffs": 0,
    }  # fmt: skip


def test_seven_types_all_rows_present() -> None:
    facts = _facts()
    facts["pitches"] += [_extra(c, i) for i, c in enumerate(["CH", "FC", "CU", "FS", "SI"])]
    text = _visible_text(start_card_html(facts))
    for name in ["Four-seam", "Slider", "Changeup", "Cutter", "Curveball", "Splitter", "Sinker"]:
        assert name in text
    assert "1 (1.5%)" not in text and "%" not in text
    assert "1 pitches" not in text


def test_no_baseline_note_printed_once() -> None:
    facts = _facts(baseline=False)
    text = _visible_text(start_card_html(facts))
    assert text.count(facts["baseline_note"]) == 1
    assert "vs his earlier starts" not in text.replace("Change vs his earlier starts", "")


def test_code_labels_never_overprint() -> None:
    facts = _facts()
    facts["swings"] = [
        {"x": 0.0, "z": 2.0, "whiff": True, "pitch_type": "FF"},
        {"x": 0.02, "z": 2.0, "whiff": True, "pitch_type": "SL"},
        {"x": 0.04, "z": 2.0, "whiff": True, "pitch_type": "FF"},
    ]
    html = start_card_html(facts)
    labels = re.findall(r'text-anchor="\w+" font-size="11"[^>]*>(FF|SL)</text>', html)
    assert len(labels) < 3


def test_zero_swings_and_header_once() -> None:
    facts = _facts()
    facts["pitches"][1]["swings"] = 0
    facts["pitches"][1]["whiffs"] = 0
    text = _visible_text(start_card_html(facts))
    assert "no swings" in text
    assert "0 swing-and-misses on 0 swings" not in text
    assert text.count("vs his 5 earlier starts") == 1
    assert "+0.4 mph" in text and "-0.8 mph" in text


def test_no_baseline_swing_readout_and_no_bars() -> None:
    facts = _facts(baseline=False)
    text = _visible_text(start_card_html(facts))
    assert "Missed / swings" in text
    assert "3/14" in text and "Share of swings missed" in text
    assert " mph vs" not in text and "Change vs" not in text


def test_zone_looks_like_zone_over_plate() -> None:
    html = start_card_html(_facts())
    assert 'class="plate"' in html
    assert html.count('class="zgrid"') == 4
    assert 'class="shadow"' in html and 'class="zbox"' in html
    assert "avg batter" in _visible_text(html)
    text = _visible_text(html)
    assert text.count("vs his 5 earlier starts") == 1
    assert "Source: MLB Stats API · Statcast" in text


def test_zone_is_taller_than_wide_with_true_plate() -> None:
    facts = _facts()
    facts["zone"].update({"sz_top": 3.21, "sz_bot": 1.62})
    html = start_card_html(facts)
    m = re.search(
        r'class="zbox" d="M ([\d.-]+) ([\d.-]+) L ([\d.-]+) ([\d.-]+) '
        r"L ([\d.-]+) ([\d.-]+)",
        html,
    )
    assert m
    x0, _, x1, y1, _, y2 = (float(v) for v in m.groups())
    assert (x1 - x0) / (y2 - y1) < 1
    poly = re.search(r'class="plate"[^>]*points="([^"]+)"', html)
    assert poly
    pts = [tuple(float(v) for v in q.split(",")) for q in poly.group(1).split()]
    assert len(pts) == 5
    assert pts[0][1] == pts[1][1] and all(p[1] > pts[0][1] for p in pts[2:])
    box = re.search(
        r'class="plotbox" x="([\d.]+)" y="([\d.]+)" width="([\d.]+)" height="([\d.]+)"',
        html,
    )
    assert box
    bx, by, bw, bh = (float(v) for v in box.groups())
    assert all(bx <= x <= bx + bw and by <= y <= by + bh for x, y in pts)
    assert html.count('class="zgrid"') == 4


def test_paper_grain_layers_present() -> None:
    html = start_card_html(_facts())
    assert html.count("paper_grain.jpg") == 5
    for cls in ("paper2", "paper3", "vig", "tex-ink", "tex-fleck"):
        assert f'class="{cls}"' in html
    css = html.split("</style>")[0]
    assert css.count("contrast(3)") >= 3 and "contrast(5)" not in css
    assert "opacity: 0.25" in css and "opacity: 0.04" in css
    assert "multiply" in css.split("\n.tex-ink {")[1].split("}")[0]
    assert "screen" in css.split("\n.tex-fleck {")[1].split("}")[0]
    assert 'id="ink"' in html and "feDisplacementMap" in html and 'scale="0.6"' in html
    assert html.count("filter: url(#ink)") == 1 and html.count(" ink") >= 5


def test_creases_present_and_deterministic() -> None:
    a, b = start_card_html(_facts()), start_card_html(_facts())
    assert 'class="crease crease-m"' in a and 'class="crease crease-s"' in a
    assert a.count('class="crease ') == 2
    assert a.index('class="crease crease-m"') < a.index('class="tex-ink"')
    assert [m for m in re.findall(r"<svg class=\"crease.*?</svg>", a, re.S)] == [
        m for m in re.findall(r"<svg class=\"crease.*?</svg>", b, re.S)
    ]


def test_few_swings_line_and_filled_labels() -> None:
    facts = _facts()
    text = _visible_text(start_card_html(facts))
    assert "3 swings, too few to read" in text
    assert "box = avg batter's zone" in text
    assert "Four-seam" in text
    big = _facts()
    big["swings"] = big["swings"] * 3
    assert "too few to read" not in _visible_text(start_card_html(big))
    html = start_card_html(facts)
    assert "<text" in html and ">SL</text>" in html


def test_highlighter_on_exactly_two_elements() -> None:
    facts = _facts()
    facts["finding"]["all_faster"] = True
    html = start_card_html(facts)
    assert len(re.findall(r'class="hl[" ]', html)) == 2
    bgs = re.findall(r"background-image: (url\(.*?\));", html.replace("&#34;", '"'))
    assert len({b for b in bgs if "data:image/svg+xml" in b}) == 2
    text = _visible_text(html)
    assert "with every pitch faster than his earlier starts" in text
    assert "#141110" in html and "#3F434A" in html
    plain = start_card_html(_facts(baseline=False))
    assert len(re.findall(r'class="hl[" ]', plain)) == 0


def _radii(html: str) -> dict[str, set[float]]:
    out: dict[str, set[float]] = {}
    for cls, r in re.findall(r'<circle class="(hol|fil|chase)"[^>]* r="([\d.]+)"', html):
        out.setdefault(cls, set()).add(float(r))
    return out


def _dense(n: int) -> dict:
    facts = _facts()
    facts["swings"] = [
        {"x": 0.01 * i, "z": 2.0 + 0.01 * i, "whiff": i % 2 == 0, "pitch_type": "FF"}
        for i in range(n)
    ] + [{"x": 9.0, "z": -3.0, "whiff": True, "pitch_type": "SL"}]
    return facts


def test_html_is_deterministic_and_marks_not_moved() -> None:
    assert start_card_html(_facts()) == start_card_html(_facts())
    facts = _facts()
    html = start_card_html(facts)
    filled = re.findall(r'class="(?:fil|chase)" cx="([\d.]+)" cy="([\d.]+)"', html)
    assert len(filled) == sum(1 for s in facts["swings"] if s["whiff"])


@pytest.mark.parametrize("facts", [_facts(), _facts(False, False), _dense(30), _dense(120)])
def test_marker_sizes_are_constant_and_small(facts: dict) -> None:
    sizes = _radii(start_card_html(facts))
    assert sizes["hol"] == {3.5} and sizes["fil"] == {5.8}
    assert sizes.get("chase", {5.8}) == {5.8}
    assert max(r for v in sizes.values() for r in v) <= 7.5


def test_offchart_swings_clamped_to_frame_and_counted() -> None:
    html = start_card_html(_dense(10))
    assert "1 off chart" in _visible_text(html)
    assert "off the chart" not in _visible_text(start_card_html(_facts()))
    box = re.search(
        r'class="plotbox" x="([\d.]+)" y="([\d.]+)" width="([\d.]+)" height="([\d.]+)"', html
    )
    assert box
    bx, by, bw, bh = (float(v) for v in box.groups())
    for cx, cy in re.findall(r'class="(?:hol|fil)" cx="([\d.]+)" cy="([\d.]+)"', html):
        assert bx <= float(cx) <= bx + bw and by <= float(cy) <= by + bh


def test_frame_is_identical_across_cards() -> None:
    boxes = set()
    for f in (_facts(), _facts(False, False), _dense(40)):
        m = re.search(
            r'class="plotbox" x="([\d.]+)" y="([\d.]+)" width="([\d.]+)" height="([\d.]+)"',
            start_card_html(f),
        )
        assert m
        boxes.add(m.groups())
    assert len(boxes) == 1


def test_gold_move_is_said_once_in_the_pen_note_not_in_the_legend() -> None:
    html = start_card_html(_dense(20))
    assert "his biggest" not in html and "gold bar =" not in html
    assert html.count("the most speed") == 1
    assert 'fill="#C99A2E"' not in html.split('class="col legend"')[1]
    nofast = _dense(20)
    nofast["finding"]["fastest_gain_pitch"] = None
    nofast["finding"]["biggest_change_pitch"] = None
    assert "the most speed" not in start_card_html(nofast)


def test_cluster_codes_merge_and_creases_clipped() -> None:
    facts = _facts()
    facts["swings"] = [
        {"x": 0.0, "z": 2.0, "whiff": True, "pitch_type": "FF"},
        {"x": 0.02, "z": 2.0, "whiff": True, "pitch_type": "SL"},
    ]
    html = start_card_html(facts)
    assert re.findall(r">(FF·SL|FF)</text>", html) in (["FF·SL"], [])
    assert "clip-path: path(evenodd" in html
    assert "too few to read" in html


def test_legend_is_two_plain_lines() -> None:
    html = start_card_html(_facts())
    css = html.split("</style>")[0]
    lg = css.split(".legend .lg {")[1].split("}")[0]
    assert "display: flex" in lg and "align-items: center" in lg
    rows = re.findall(r'<div class="lg"><span[^>]*>([^<]+)</span></div>', html)
    assert rows == ["every swing, catcher's view", "filled dot = a miss"]
    assert "chased (outside own zone)" not in html.split('class="col legend"')[1]


def test_chased_misses_are_labelled_and_y_ticks_carry_units() -> None:
    facts = _facts()
    facts["swings"] = [{"x": -1.2, "z": 3.9, "whiff": True, "pitch_type": "FF"}]
    html = start_card_html(facts)
    assert re.findall(r">(FF chased)</text>", html) == ["FF chased"]
    text = _visible_text(html)
    assert "3 ft" in text and "4 ft" in text


def test_logos_present_and_degrade_cleanly(monkeypatch: pytest.MonkeyPatch) -> None:
    html = start_card_html(_facts())
    assert html.count('<div class="logos">') == 1
    assert "TEAM135" in html and "TEAM119" in html
    assert html == start_card_html(_facts())
    monkeypatch.setattr(mlb_assets, "team_logo_uri", lambda i: None)
    bare = start_card_html(_facts())
    assert "vs LAD" in bare and '<img class="logo-img"' in bare
    assert "Test Pitcher" in bare and "TEAM" not in bare
    monkeypatch.setattr(mlb_assets, "team_logo_uri", lambda i: f"data:image/svg+xml;base64,TEAM{i}")
    facts = _facts()
    del facts["opponent_id"]
    assert "TEAM135" in start_card_html(facts) and "TEAM119" not in start_card_html(facts)


def test_gold_label_starts_clear_of_bar() -> None:
    html = start_card_html(_facts())
    bar = re.search(r'class="b" style="left: ([\d.]+)px; width: ([\d.]+)px;[^"]*outline', html)
    lab = re.search(r'class="l" style="[^"]*left: ([\d.]+)px[^"]*">\s*<span class="hl', html)
    assert bar and lab
    assert float(lab.group(1)) - (float(bar.group(1)) + float(bar.group(2))) >= 7


def _band_boxes(html: str) -> dict[str, tuple[int, int]]:
    out: dict[str, tuple[int, int]] = {}
    for cls, top, h in re.findall(
        r'<div class="band (header|hero|table|footer)[^"]*" '
        r'style="top: (\d+)px; height: (\d+)px"',
        html,
    ):
        out[cls] = (int(top), int(h))
    return out


def _plot_box(html: str) -> tuple[str, ...]:
    m = re.search(
        r'class="plotbox" x="([\d.]+)" y="([\d.]+)" width="([\d.]+)" height="([\d.]+)"', html
    )
    assert m
    return m.groups()


def _fixtures() -> list[dict]:
    seven = _facts()
    seven["pitches"] += [_extra(c, i) for i, c in enumerate(["CH", "FC", "CU", "FS", "SI"])]
    short = _facts()
    short["swings"] = short["swings"][:2]
    short["pitches"] = short["pitches"][:2]
    return [_facts(), seven, _facts(False, False), short, _dense(40)]


def test_band_map_matches_spatial_spec() -> None:
    spec = {
        "header": (24, 96),
        "hero": (136, 248),
        "table": (400, 200),
        "footer": (632, 20),
    }
    plots = set()
    for f in _fixtures():
        html = start_card_html(f)
        assert _band_boxes(html) == spec
        plots.add(_plot_box(html))
    assert plots == {("46.0", "0.0", "248.0", "248.0")}
    labels = {
        re.search(
            r"""<text x="([\d.]+)" y="([\d.]+)"[^>]*>box = avg batter's zone""", start_card_html(f)
        ).groups()  # type: ignore[union-attr]
        for f in _fixtures()
    }
    assert len(labels) == 1
    ends = [t + h for t, h in list(spec.values())[:-1]]
    gaps = [spec[k][0] - e for k, e in zip(list(spec)[1:], ends, strict=True)]
    assert gaps == [16, 16, 32]


def test_table_rows_and_failures_are_loud() -> None:
    from padres_analytics.render.cards import RenderError

    f = _facts()
    f["pitches"] += [_extra(c, i) for i, c in enumerate(["CH", "FC", "CU", "FS", "SI"])]
    assert "height: 25px" in start_card_html(f)
    f["pitches"] += [_extra("KN", 9)]
    with pytest.raises(RenderError):
        start_card_html(f)
    long = _facts()
    long["line"]["er"] = 10
    long["finding"]["all_faster"] = True
    long["line"]["ip"] = "10.1" + "x" * 30
    with pytest.raises(RenderError):
        start_card_html(long)


def _circles(html: str) -> list[tuple[float, float, float]]:
    out = []
    for cls, cx, cy, r in re.findall(
        r'<circle class="(hol|fil|chase)" cx="([\d.]+)" cy="([\d.]+)"[^>]* r="([\d.]+)"', html
    ):
        out.append((float(cx), float(cy), float(r) + (0.8 if cls != "fil" else 0.6)))
    return out


def _code_boxes(html: str) -> list[tuple[float, float, float, float]]:
    boxes = []
    for x, y, anc, code in re.findall(
        r'<text x="([\d.]+)" y="([\d.]+)" text-anchor="(\w+)" font-size="13"[^>]*>([^<]+)</text>',
        html,
    ):
        x, y, w = float(x), float(y), 8.0 * len(code)
        x0 = {"start": x, "end": x - w}.get(anc, x - w / 2)
        boxes.append((x0, y - 10, x0 + w, y + 2))
    return boxes


@pytest.mark.parametrize("facts", [_facts(), _dense(30), _dense(80)])
def test_no_code_box_touches_any_marker_and_codes_draw_first(facts: dict) -> None:
    html = start_card_html(facts)
    circles = _circles(html)
    boxes = _code_boxes(html)
    assert boxes or len(facts["swings"]) > 60
    for x0, y0, x1, y1 in boxes:
        for cx, cy, r in circles:
            dx = max(x0 - cx, 0.0, cx - x1)
            dy = max(y0 - cy, 0.0, cy - y1)
            assert (dx * dx + dy * dy) ** 0.5 >= r + 3, ((x0, y0, x1, y1), (cx, cy, r))
    if boxes:
        assert html.index('font-size="13" font-weight="700"') < html.index('class="hol"')


def mark_counts(html: str) -> dict[str, int]:
    """Mark classes as drawn: hollow, plain filled, ringed filled."""
    fil = len(re.findall(r'class="fil"', html))
    ring = len(re.findall(r'class="chase"', html))
    return {"hollow": len(re.findall(r'class="hol"', html)), "in_zone": fil, "chased": ring}


def test_marks_match_numerals_including_edge_swings() -> None:
    facts = _dense(12)
    zone = facts["zone"]
    edge = [
        {"x": 0.0, "z": zone["sz_top"], "whiff": True, "pitch_type": "FF"},
        {"x": zone["half_width"], "z": zone["sz_bot"], "whiff": True, "pitch_type": "SI"},
        {"x": 0.0, "z": zone["sz_top"] + 0.01, "whiff": True, "pitch_type": "SL"},
    ]
    facts["swings"] += edge
    rc = {"in_zone_whiffs": 0, "chase_whiffs": 0, "in_zone_swings": 0, "chase_swings": 0}
    for sw in facts["swings"]:
        inz = abs(sw["x"]) <= zone["half_width"] and zone["sz_bot"] <= sw["z"] <= zone["sz_top"]
        rc["in_zone_swings" if inz else "chase_swings"] += 1
        if sw["whiff"]:
            rc["in_zone_whiffs" if inz else "chase_whiffs"] += 1
    facts["region_counts"] = rc
    html = start_card_html(facts)
    got = mark_counts(html)
    assert got["chased"] == rc["chase_whiffs"] and got["in_zone"] == rc["in_zone_whiffs"]
    assert got["hollow"] + got["in_zone"] + got["chased"] == len(facts["swings"])
    text = _visible_text(html)
    assert f"{rc['chase_whiffs']} of {rc['chase_swings']}" in text


def test_offchart_note_inside_plot_corner_clear_of_zone_label() -> None:
    html = start_card_html(_dense(10))
    m = re.search(r'<text class="offchart" x="([\d.]+)" y="([\d.]+)"[^>]*>([^<]+)<', html)
    assert m
    x, y, txt = float(m.group(1)), float(m.group(2)), m.group(3)
    box = (x, y - 8, x + 5.5 * len(txt), y + 2)
    z = re.search(r'<text x="([\d.]+)" y="[\d.]+"[^>]*text-anchor="end"[^>]*>box = avg', html)
    assert z
    zone_left = float(z.group(1)) - 6.5 * len("box = avg batter's zone")
    assert box[2] <= zone_left - 8
    assert box[0] >= 46 and box[1] >= 0 and box[3] <= 248
    assert html.index('class="offchart"') < html.index('class="hol"')


def test_gold_follows_the_biggest_move_either_way() -> None:
    facts = _dense(20)
    for p in facts["pitches"]:
        if p["delta_mph"] is not None:
            p["delta_mph"] = -abs(p["delta_mph"])
    facts["finding"]["biggest_change_pitch"] = "FF"
    html = start_card_html(facts)
    assert "Four-seam lost the most speed" in html
    facts["finding"]["biggest_change_pitch"] = None
    facts["finding"]["fastest_gain_pitch"] = None
    html = start_card_html(facts)
    assert "his biggest" not in html and "hl ib" not in html and "outline: 1px" not in html


def test_all_slower_headline_and_readable_negative_bars() -> None:
    from padres_analytics.render.start_card import _bars

    facts = _facts()
    facts["finding"]["all_slower"] = True
    text = _visible_text(start_card_html(facts))
    assert "with every pitch slower than his earlier starts" in text
    bars = _bars([{"delta_mph": -0.4}, {"delta_mph": -1.3}])
    assert bars["k"] * 0.4 >= 30 and bars["zero"] > bars["k"] * 1.3


def _outline_segments(html: str) -> list[tuple[tuple[float, ...], tuple[float, ...]]]:
    pts = re.search(r'class="plate"[^>]*points="([^"]+)"', html)
    zb = re.search(
        r'class="zbox" d="M ([\d.-]+) ([\d.-]+) L ([\d.-]+) ([\d.-]+) L ([\d.-]+) ([\d.-]+)', html
    )
    assert pts and zb
    ring = [tuple(float(v) for v in q.split(",")) for q in pts.group(1).split()]
    x0, y0, x1, _, _, y2 = (float(v) for v in zb.groups())
    corners = [(x0, y0), (x1, y0), (x1, y2), (x0, y2)]
    return [
        *zip(ring, [*ring[1:], ring[0]], strict=True),
        *zip(corners, [*corners[1:], corners[0]], strict=True),
    ]


@pytest.mark.parametrize("facts", [_facts(), _dense(30), _dense(80)])
def test_codes_not_crossed_by_outlines_and_near_their_dot(facts: dict) -> None:
    html = start_card_html(facts)
    segs = _outline_segments(html)
    dots = [c for c in _circles(html)]
    for x0, y0, x1, y1 in _code_boxes(html):
        for a, b in segs:
            for i in range(41):
                px = a[0] + (b[0] - a[0]) * i / 40
                py = a[1] + (b[1] - a[1]) * i / 40
                assert not (x0 <= px <= x1 and y0 <= py <= y1), ((x0, y0, x1, y1), a, b)
        near = min(
            max(
                (max(x0 - cx, 0, cx - x1) ** 2 + max(y0 - cy, 0, cy - y1) ** 2) ** 0.5 - r,
                0,
            )
            for cx, cy, r in dots
        )
        assert near <= 15


def test_overlapping_pinned_marks_are_spread_along_their_edge() -> None:
    facts = _facts()
    facts["swings"] = [
        {"x": 0.0, "z": -3.0, "whiff": True, "pitch_type": "FS"} for _ in range(3)
    ] + [{"x": 0.3, "z": 2.0, "whiff": False, "pitch_type": "FF"}]
    html = start_card_html(facts)
    xs = sorted(float(v) for v in re.findall(r'class="chase" cx="([\d.]+)"', html))
    assert len(xs) == 3 and all(b - a >= 16 for a, b in pairwise(xs))
    ys = set(re.findall(r'class="chase" cx="[\d.]+" cy="([\d.]+)"', html))
    assert len(ys) == 1
    hol = re.search(r'class="hol" cx="([\d.]+)" cy="([\d.]+)"', html)
    assert hol and float(hol.group(1)) == round(46 + (0.3 + 2) * 62, 1)
