from __future__ import annotations

import copy
import json
import re
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest

from padres_analytics.render import game_card as gc
from padres_analytics.render.cards import RenderError
from padres_analytics.render.game_card import (
    BANDS,
    _pitch,
    _view,
    game_card_html,
    render_game_card,
)
from padres_analytics.render.handmade import _CREAM


@pytest.fixture(autouse=True)
def _no_logos(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gc, "team_logo_uri", lambda _id: None)


def _fake_logos(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gc, "team_logo_uri", lambda _id: "data:image/svg+xml;base64,TEAMLOGO")


_LINE = {"ip": "6.0", "h": 4, "r": 2, "er": 2, "bb": 1, "k": 7, "pitches": 88}


def _facts(**over: Any) -> dict[str, Any]:
    facts: dict[str, Any] = {
        "game_pk": 777001,
        "game_date": "2026-06-21",
        "opponent": {"id": 137, "abbrev": "SF", "name": "Giants"},
        "venue": "Petco Park",
        "home_away": "home",
        "result": "W",
        "padres_runs": 5,
        "opponent_runs": 3,
        "extra_innings": None,
        "record_after": {"w": 41, "l": 33, "game_number": 74},
        "streak_after": {"type": "W", "length": 3},
        "margin": 2,
        "margin_class": "other",
        "max_runs_2026_scored": 17,
        "winning_pitcher": {"id": 592001, "name": "Test Starter", "side": "padres"},
        "losing_pitcher": {"id": 650001, "name": "Rival Arm", "side": "opponent"},
        "save_pitcher": {"id": 592009, "name": "Test Closer", "side": "padres"},
        "starter": {"id": 592001, "name": "Test Starter", "line": _LINE, "decision": "W"},
        "opposing_starter": {"id": 650002, "name": "Rival Starter"},
        "turning_point": {
            "rule": "losing_pitcher_of_record",
            "pitcher_id": 650001,
            "name": "Rival Arm",
            "side": "opponent",
            "role": "reliever",
            "margin": 2,
            "line": None,
        },
    }
    return facts | over


def _loss() -> dict[str, Any]:
    f = _facts(
        result="L",
        padres_runs=3,
        opponent_runs=5,
        margin=2,
        winning_pitcher={"id": 650001, "name": "Rival Arm", "side": "opponent"},
        losing_pitcher={"id": 592001, "name": "Test Starter", "side": "padres"},
        save_pitcher=None,
        streak_after={"type": "L", "length": 2},
        starter={"id": 592001, "name": "Test Starter", "line": _LINE, "decision": "L"},
    )
    f["turning_point"] = f["turning_point"] | {
        "pitcher_id": 592001,
        "name": "Test Starter",
        "side": "padres",
        "role": "starter",
    }
    return f


def _case(name: str) -> dict[str, Any]:
    f = _facts()
    match name:
        case "win":
            pass
        case "loss":
            f = _loss()
        case "shutout":
            f |= {"opponent_runs": 0, "margin": 5, "margin_class": "shutout"}
        case "one_run":
            f |= {"padres_runs": 4, "opponent_runs": 3, "margin": 1, "margin_class": "one_run"}
        case "extras":
            f |= {"extra_innings": 11}
        case "blowout":
            f |= {"padres_runs": 14, "opponent_runs": 2, "margin": 12, "margin_class": "blowout"}
        case "no_save":
            f |= {"save_pitcher": None}
        case "nd_starter":
            f |= {"starter": f["starter"] | {"id": 592777, "decision": "ND"}}
    return copy.deepcopy(f)


CASES = ["win", "loss", "shutout", "one_run", "extras", "blowout", "no_save", "nd_starter"]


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


def _text(html: str) -> str:
    p = _Text()
    p.feed(html)
    return " ".join(" ".join(p.parts).split())


def _worst() -> dict[str, Any]:
    f = _loss()
    f["opponent"] = f["opponent"] | {"name": "Diamondbacks"}
    f["padres_runs"], f["opponent_runs"] = 3, 19
    f["extra_innings"] = 12
    f["starter"] |= {"decision": "ND"}
    f["turning_point"] |= {"pitcher_id": 592555, "name": "Test Reliever", "role": "reliever"}
    f["losing_pitcher"] = {"id": 592555, "name": "Test Reliever", "side": "padres"}
    f["save_pitcher"] = {"id": 650009, "name": "Rival Closer", "side": "opponent"}
    return f


def _all() -> list[tuple[str, dict[str, Any]]]:
    nineteen = _case("win") | {"padres_runs": 19, "margin": 16, "margin_class": "blowout"}
    return [
        *[(c, _case(c)) for c in CASES],
        ("worst", _worst()),
        ("nineteen", nineteen),
        ("two_bottom", _case("win") | {"save_pitcher": _case("win")["save_pitcher"]}),
    ]


@pytest.mark.parametrize(("name", "facts"), _all())
def test_every_digit_comes_from_facts(name: str, facts: dict[str, Any]) -> None:
    nums = re.findall(r"\d+(?:\.\d+)?", _text(game_card_html(facts)))
    assert nums
    assert not [n for n in nums if n not in json.dumps(facts)], (name, nums)


SPEC = {
    "header": (24, 96),
    "score": (136, 72),
    "balls": (224, 120),
    "plate": (376, 64),
    "label": (456, 20),
    "tiles": (480, 56),
    "other": (552, 48),
    "footer": (632, 20),
}


@pytest.mark.parametrize(("name", "facts"), _all())
def test_band_map_matches_spec(name: str, facts: dict[str, Any]) -> None:
    html = game_card_html(facts)
    found = {
        b: (int(y), int(h))
        for b, y, h in re.findall(r'data-band="(\w+)" style="top:(\d+)px;height:(\d+)px"', html)
    }
    assert found == SPEC == BANDS, name
    ordered = sorted(SPEC.values())
    gaps = [ordered[i + 1][0] - (ordered[i][0] + ordered[i][1]) for i in range(len(ordered) - 1)]
    assert gaps == [16, 16, 32, 16, 4, 16, 32]
    assert 'data-band="stamp"' in html


@pytest.mark.parametrize(
    ("pad", "opp", "want"),
    [(5, 3, 48), (19, 3, 22), (14, 2, 30), (12, 10, 29), (5, 0, 48), (3, 8, 48), (2, 19, 22)],
)
def test_ball_pitch_formula(pad: int, opp: int, want: int) -> None:
    assert _pitch(pad, opp) == want


@pytest.mark.parametrize(("name", "facts"), _all())
def test_one_ball_per_run_inside_the_row(name: str, facts: dict[str, Any]) -> None:
    v = _view(facts)
    pad, opp = v["rows"]
    assert len(pad["balls"]) == facts["padres_runs"] and len(opp["balls"]) == facts["opponent_runs"]
    for r in v["rows"]:
        if r["balls"]:
            assert max(b["x"] for b in r["balls"]) + v["ball_d"] <= 432
    html = game_card_html(facts)
    assert html.count('href="#ball-pad"') == facts["padres_runs"]
    assert html.count('href="#ball-opp"') == facts["opponent_runs"]
    assert "this season" not in html and 'stroke-dasharray="2 3"' not in html


def test_nineteen_runs_shrink_pitch_not_overflow() -> None:
    v = _view(_all()[9][1])
    assert v["pitch"] == 22 and v["ball_d"] == 20.0
    assert max(b["x"] for b in v["rows"][0]["balls"]) + 20 <= 432


def test_caption_sits_once_in_the_shorter_row_tail() -> None:
    for name, facts in _all():
        html = game_card_html(facts)
        assert html.count("one ball = one run") == 1, name
        v = _view(facts)
        short = min(v["rows"], key=lambda r: (r["runs"], r["kind"] == "pad"))
        assert short["tail"] and sum(1 for r in v["rows"] if r["tail"]) == 1
        assert 432 - short["tail_x"] >= 136 or short["runs"] == 0


def test_shutout_zero_and_label_in_the_zero_row() -> None:
    html = game_card_html(_case("shutout"))
    assert re.search(r'<span class="zero">0</span>', html)
    assert "a shutout" in _text(html)
    assert "a shutout" not in _text(game_card_html(_case("win")))
    assert 'class="zero"' not in game_card_html(_case("win"))


def test_header_kicker_record_and_cuts() -> None:
    text = _text(game_card_html(_case("win")))
    assert "Petco Park · 2026-06-21" in text
    assert "41-33 after game 74 · won 3 in a row" in text
    assert "vs Giants" not in text and "ER = earned" not in text and "IP =" not in text
    assert "Final · Extra innings" in _text(game_card_html(_case("extras")))
    assert "Extra innings" not in text and "extra innings" not in text.lower()
    assert 'class="note' not in game_card_html(_case("extras"))


def test_tiles_full_words_on_the_grid() -> None:
    html = game_card_html(_case("win"))
    text = _text(html)
    for word in ("Innings", "Hits", "Runs", "Earned runs", "Walks", "Strikeouts"):
        assert word in text
    lefts = [float(x) for x in re.findall(r'class="tile" style="left:([\d.]+)px', html)]
    assert lefts == [30, 111.3, 192.7, 274, 355.3, 436.7]


def test_line_label_always_names_the_owner() -> None:
    assert "His line" in _text(game_card_html(_case("win")))
    nd = game_card_html(_case("nd_starter"))
    assert "Starter Test Starter · No decision" in _text(nd)
    assert "His line" not in _text(nd)
    f = _case("nd_starter")
    f["starter"]["decision"] = "L"
    text = _text(game_card_html(f))
    assert "Starter Test Starter" in text and "No decision" not in text
    assert nd.index('class="owner sep"') < nd.index('class="tile"')
    css = nd.split("</style>")[0]
    rule = next(ln for ln in css.splitlines() if ln.startswith(".owner.sep {"))
    assert "overflow: hidden" in rule
    owner = next(ln for ln in css.splitlines() if ln.startswith(".owner {"))
    assert "height: 20px" in owner and 'const sep = document.querySelector(".owner.sep")' in nd


def test_decision_plate_labels_and_other_plates() -> None:
    win = _view(_case("win"))
    assert win["big"]["label"] == "Winning pitcher" and win["big"]["starter"]
    assert [p["label"] for p in win["slims"]] == ["Losing pitcher", "Save"]
    loss = _view(_loss())
    assert loss["big"]["label"] == "Losing pitcher" and loss["hatch"]
    assert [p["label"] for p in loss["slims"]] == ["Winning pitcher"]
    two = game_card_html(_case("win"))
    assert two.count("width:232px") == 2 and "left:278px" in two
    one = game_card_html(_case("no_save"))
    assert one.count("width:480px") == 1 and "width:232px" not in one


def test_reliever_decision_starter_separate() -> None:
    f = _loss()
    f["turning_point"] |= {"pitcher_id": 592555, "name": "Test Reliever", "role": "reliever"}
    f["losing_pitcher"] = {"id": 592555, "name": "Test Reliever", "side": "padres"}
    f["starter"] |= {"decision": "ND"}
    v = _view(f)
    assert v["big"]["name"] == "Test Reliever" and not v["big"]["starter"]
    assert v["line_label"] == "" and v["line_sep"] == {"name": "Test Starter", "nd": True}
    assert v["hatch"]


def test_decisions_shape_and_none_guard() -> None:
    f = _case("nd_starter")
    for k in ("winning_pitcher", "losing_pitcher", "save_pitcher", "turning_point"):
        f.pop(k)
    f["decisions"] = {
        "W": {"pitcher_id": 1, "name": "Box Winner", "is_padre": True, "line": None},
        "L": None,
        "S": None,
    }
    text = _text(game_card_html(f))
    assert "Box Winner" in text and "Losing pitcher" not in text and "Save" not in text
    assert "None" not in text
    f["decisions"] = {"W": None, "L": None, "S": None}
    assert "None" not in _text(game_card_html(f))


def test_missing_name_prints_nothing_invented() -> None:
    f = _case("win")
    f["winning_pitcher"]["name"] = None
    f["starter"]["name"] = None
    assert "None" not in _text(game_card_html(f))


@pytest.mark.parametrize(
    ("name", "pad", "opp"),
    [
        ("D-backs", 9, 4),
        ("Dodgers", 0, 7),
        ("Diamondbacks", 10, 12),
        ("White Sox", 5, 3),
        ("Blue Jays", 5, 3),
        ("Tigers", 5, 3),
        ("Phillies", 5, 3),
    ],
)
def test_real_team_names_stay_on_one_line(name: str, pad: int, opp: int) -> None:
    f: dict[str, Any] = _case("win") | {"padres_runs": pad, "opponent_runs": opp}
    f["opponent"] = f["opponent"] | {"name": name}
    html = game_card_html(f)
    assert 'class="score stack"' not in html
    assert f"Padres {pad}, {name} {opp}" in _text(html)


def test_only_an_impossible_line_stacks() -> None:
    f = _case("win")
    f["opponent"] = f["opponent"] | {"name": "Extraordinarily Long Franchise Name Club"}
    assert 'class="score stack"' in game_card_html(f)


def _hl_texts(html: str) -> list[str]:
    return re.findall(r'<span class="hl[^"]*"[^>]*>(.*?)</span>', html)


def test_highlighter_only_on_name_winning_half_and_shutout_label() -> None:
    assert '<div class="hl"' not in game_card_html(_case("win"))
    assert _hl_texts(game_card_html(_case("win"))) == ["Padres 5,", "Padres 5", "Test Starter"]
    assert _hl_texts(game_card_html(_loss())) == ["Padres 3,", "Padres 3", "Test Starter"]
    assert "a shutout" in _hl_texts(game_card_html(_case("shutout")))


def test_plate_highlight_is_cream_behind_text_others_yellow() -> None:
    html = game_card_html(_case("win"))
    name = re.search(r'<span class="hl cream" style="([^"]*)"', html)
    assert name and f"%23{_CREAM[1:]}" in name.group(1) and "%23FFE14D" not in name.group(1)
    others = re.findall(r'<span class="hl" style="([^"]*)"', html)
    assert others and all("%23FFE14D" in o for o in others)
    css = html.split("</style>")[0]
    assert ".hl.cream { isolation: isolate; }" in css
    rule = next(ln for ln in css.splitlines() if ln.startswith(".hl.cream::before"))
    assert "z-index: -1" in rule and "mix-blend-mode: normal" in rule


def test_each_highlight_has_its_own_marker_seed() -> None:
    html = game_card_html(_case("shutout"))
    styles = re.findall(r'<span class="hl[^"]*" style="([^"]*)"', html)
    mk = [x.split(";--rot")[0] for x in styles]
    assert len(mk) == 4 and len(set(mk)) == 4
    rots = [float(m.group(1)) for x in styles if (m := re.search(r"--rot:(-?[\d.]+)deg", x))]
    assert all(abs(r) <= 0.8 for r in rots)


def test_text_colour_roles() -> None:
    css = game_card_html(_case("win")).split("</style>")[0]
    for sel in (".kicker", ".plab", ".source"):
        assert "#3F434A" in next(ln for ln in css.splitlines() if ln.startswith(sel + " {"))
    for sel in (".owner", ".tile span", ".rec", ".tail .cap"):
        assert "#141110" in next(ln for ln in css.splitlines() if ln.startswith(sel + " {"))


def test_logos_present_exactly_twice_and_text_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    plain = game_card_html(_case("win"))
    assert 'class="tlogo"' not in plain and ">SD<" in plain and ">SF<" in plain
    _fake_logos(monkeypatch)
    html = game_card_html(_case("win"))
    assert html.count("data:image/svg+xml;base64,TEAMLOGO") == 2
    assert html.count('class="tlogo"') == 2 and ">SD<" not in html
    monkeypatch.setattr(gc, "team_logo_uri", lambda i: "data:x" if i == 135 else None)
    assert 'class="tlogo"' not in game_card_html(_case("win"))
    for r in _view(_case("win"))["rows"]:
        assert abs(r["logo_rot"]) <= 0.8


def test_paper_grain_creases_and_overlays() -> None:
    html = game_card_html(_case("win"))
    css = html.split("</style>")[0]
    assert html.count("paper_grain.jpg") == 5
    for cls in ("paper", "paper2", "paper3", "ov ov-ink", "ov ov-fleck"):
        assert f'class="{cls}"' in html

    def rule(sel: str) -> str:
        return next(ln for ln in css.splitlines() if ln.startswith(sel + " {"))

    assert "mix-blend-mode: overlay" in rule(".paper, .paper2, .paper3")
    assert "contrast(3); opacity: 1" in rule(".paper")
    assert "brightness(1.6) contrast(3); opacity: 0.25" in rule(".ov-ink")
    assert 'id="ink"' in html and 'scale="0.6"' in html and "url(#ink)" in css
    assert html.index('class="paper3"') < html.index('class="crease crease-m"')
    assert html.index('class="crease crease-s"') < html.index('data-band="header"')


def test_wobble_deterministic_and_bounded() -> None:
    a = game_card_html(_case("win"))
    assert a == game_card_html(_case("win"))
    assert a != game_card_html(_case("win") | {"game_pk": 123456})
    rots = [float(r) for r in re.findall(r'transform="rotate\((-?[\d.]+) ', a)]
    assert len(rots) == 8 and all(abs(r) <= 14 for r in rots)
    m = re.search(r'stamp W" data-band="stamp" style="transform: rotate\((-?[\d.]+)deg', a)
    assert m and abs(float(m.group(1))) <= 4
    tiles = re.findall(r"translate\(0,(-?[\d.]+)px\) rotate\((-?[\d.]+)deg", a)
    assert tiles and all(abs(float(y)) <= 1 and abs(float(r)) <= 0.6 for y, r in tiles)


def test_hatch_lines_not_parallel() -> None:
    html = game_card_html(_loss())
    ends = re.findall(r"x1=%22(-?[\d.]+)%22 y1=%22130%22 x2=%22(-?[\d.]+)%22", html)
    assert len({round(float(b) - float(a), 1) for a, b in ends}) > 5


def test_face_only_with_photo() -> None:
    assert 'class="face"' not in game_card_html(_case("win")) and "initials" not in game_card_html(
        _case("win")
    )
    assert 'class="face"' in game_card_html(_case("win"), "/tmp/x.png")
    assert 'class="face"' not in game_card_html(_case("nd_starter"), "/tmp/x.png")


@pytest.mark.parametrize("case", ["win", "loss"])
def test_renders_png(case: str, tmp_path: Path) -> None:
    out = tmp_path / "game.png"
    try:
        render_game_card(_case(case), out)
    except RenderError as exc:
        pytest.skip(f"Playwright cannot launch here (HTML tested only): {exc}")
    assert out.read_bytes()[:4] == b"\x89PNG"
