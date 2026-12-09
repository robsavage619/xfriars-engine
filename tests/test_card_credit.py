"""The data and image credit in a card footer must never be cut off."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import pytest

from padres_analytics.detect.candidates import ChartDataset, Column, StoryBlock, StoryCard
from padres_analytics.render import cards, mlb_assets

_TEMPLATES = Path(cards.__file__).parent / "templates"
# The body may hold Jinja ``{{ color }}`` braces, which must not end the match.
_SOURCE_RULE = re.compile(r"^\.source\s*\{((?:\{\{.*?\}\}|[^{}])*)\}", re.MULTILINE)
_LONG_SOURCE = "MLB Stats API / Baseball Reference · Baseball Savant · " * 2


@pytest.mark.parametrize(
    "template",
    sorted(p for p in _TEMPLATES.glob("*.j2") if not p.name.startswith("_")),
    ids=lambda p: p.name,
)
def test_source_credit_is_not_truncated(template: Path) -> None:
    rule = _SOURCE_RULE.search(template.read_text())
    assert rule, "template has no .source credit style"
    for clipping in ("ellipsis", "nowrap", "overflow: hidden"):
        assert clipping not in rule.group(1)


def _chart() -> ChartDataset:
    return ChartDataset(
        title="Fernando Tatis Jr.",
        subtitle="2024",
        as_of=date(2024, 6, 9),
        columns=[
            Column(key="metric", label="Metric", role="dimension"),
            Column(key="percentile", label="Percentile", role="measure", domain=(0.0, 100.0)),
        ],
        rows=[["Barrel %", 88]],
        hero={"value": "18.2%", "label": "Barrel Rate", "context": "4th in MLB"},
        source=_LONG_SOURCE,
        headline="Tatis barrel rate",
        claim_scope="since_2015",
        facts={"padre_value": 18.2},
    )


def _story() -> StoryCard:
    return StoryCard(
        title="Funk",
        as_of=date(2024, 6, 9),
        blocks=[StoryBlock(label="Tatis", metric="xwOBA", value="88th", player_id=665487)],
        source=_LONG_SOURCE,
        headline="Tatis",
        claim_scope="since_2015",
    )


_KINDS = ["hero", "slider", "conjunction", "story"]


def _card_html(kind: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """The HTML a headshot card would screenshot, without launching a browser."""
    photo = tmp_path / "photo.png"
    pages: list[str] = []

    def capture(
        html: str,
        out_path: Path,
        width: int,
        height: int,
        check: str | None = None,
        after_layout: object = None,
    ) -> None:
        pages.append(html)

    monkeypatch.setattr(cards, "_resolve_headshot", lambda _: str(photo))
    monkeypatch.setattr(mlb_assets, "player_photo_path", lambda _: photo)
    monkeypatch.setattr(cards, "_html_to_png", capture)
    if kind == "story":
        cards._render_story(_story(), tmp_path / "card.png")
    else:
        cards._render_dataset(_chart(), tmp_path / "card.png", card=kind)
    return pages[0]


@pytest.mark.parametrize("kind", _KINDS)
def test_headshot_card_credits_mlb(
    kind: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    html = _card_html(kind, tmp_path, monkeypatch)
    assert re.search(r'class="source">.*?Headshots?: MLB', html, re.S)


@pytest.mark.parametrize("kind", _KINDS)
def test_long_credit_stays_on_the_card(
    kind: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Needs Chromium: a wrapped credit must not run off the card."""
    page_file = tmp_path / "card.html"
    page_file.write_text(_card_html(kind, tmp_path, monkeypatch))
    with cards._get_browser() as browser:
        page = browser.new_page(
            viewport={"width": cards.CARD_VIEWPORT_W, "height": cards.CARD_VIEWPORT_H}
        )
        page.goto(page_file.as_uri())
        fits = page.eval_on_selector(
            ".source",
            "e => e.scrollWidth <= e.clientWidth"
            " && e.getBoundingClientRect().bottom <= window.innerHeight",
        )
    assert fits
