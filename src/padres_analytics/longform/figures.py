"""Render chart figures to premium PNGs, reusing the card engine.

Charts are hand-drawn D3 SVG on the paper-card stock — the same Jinja2 →
Playwright → PNG pipeline the X cards use — so articles share one visual
language with the cards. Baking to PNG (not live JS) means the charts survive
Medium's importer, which re-hosts ``<img>`` sources and strips scripts.

Figure titles and captions are *not* burned into the PNG; the article template
renders them as real HTML text so they stay selectable and SEO-readable after
the Medium import.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from padres_analytics.render import tokens
from padres_analytics.render.cards import RenderError, html_to_png
from padres_analytics.render.story_infographic import xfriars_logo_uri

from .models import Figure

logger = logging.getLogger(__name__)

_TEMPLATES_DIR = Path(__file__).parent / "templates"
_JINJA_ENV = Environment(
    loader=FileSystemLoader(str(_TEMPLATES_DIR)),
    autoescape=select_autoescape(["html", "j2"]),
)

# Wide editorial figure — 16:9-ish, rendered at 2x for retina-crisp output.
FIG_VIEWPORT_W = 1040
FIG_VIEWPORT_H = 560

# Row charts grow with their rows. Narrow on purpose so type survives on a phone.
BAR_W = 760
BAR_ROW = 56
BAR_TOP = 104
BAR_FOOT = 76
# Link previews crop to this width/height ratio, so a row chart gets a padded copy.
SHARE_RATIO = 1.91

_CHART_TEMPLATES: dict[str, str] = {
    "bar": "fig_bar.html.j2",
    "dumbbell": "fig_dumbbell.html.j2",
    "line": "fig_line.html.j2",
    "scatter": "fig_scatter.html.j2",
}

CHART_KINDS = frozenset(_CHART_TEMPLATES)
ROW_KINDS = frozenset({"bar", "dumbbell"})


# Readability gate: no text may touch other text or a data mark, or leave the canvas.
LAYOUT_CHECK = """() => {
  const items = [...document.querySelectorAll("svg text, svg image, svg .mark")].map(el => ({
    text: el.tagName !== "image" && !el.classList.contains("mark"),
    mark: el.classList.contains("mark"),
    name: el.textContent || el.tagName,
    box: el.getBoundingClientRect(),
  }));
  const hit = (a, b) => a.left < b.right - 1 && b.left < a.right - 1 &&
                        a.top < b.bottom - 1 && b.top < a.bottom - 1;
  const out = [];
  items.forEach((a, i) => {
    if (a.text && (a.box.left < 0 || a.box.right > innerWidth || a.box.bottom > innerHeight))
      out.push(`"${a.name}" runs off the chart`);
    items.slice(i + 1).forEach(b => {
      if (!(a.mark && b.mark) && hit(a.box, b.box)) out.push(`"${a.name}" overlaps "${b.name}"`);
    });
  });
  return out;
}"""


class FigureRenderError(RuntimeError):
    """Raised when a chart figure cannot be rendered. Never silently swallowed."""


def _figure_tokens() -> dict[str, str]:
    """The palette/font subset the figure templates need, as file:// resolvable paths."""
    return {
        "paper": tokens.PAPER,
        "paper_panel": tokens.PAPER_PANEL,
        "ink": tokens.INK,
        "ink_soft": tokens.INK_SOFT,
        "brown": tokens.BROWN,
        "brown_dim": tokens.BROWN_DIM,
        "gold": tokens.GOLD,
        "hot": tokens.HOT,
        "slate": tokens.SLATE,
        "text_muted": tokens.TEXT_MUTED,
        "hairline": tokens.HAIRLINE,
        "positive": tokens.POSITIVE,
        "negative": tokens.NEGATIVE,
        "d3_js": str(tokens.D3_JS),
        "space_grotesk_ttf": str(tokens.SPACE_GROTESK_TTF),
        "big_shoulders_ttf": str(tokens.BIG_SHOULDERS_TTF),
    }


def figure_html(spec: Figure, *, share: bool = False) -> tuple[str, int, int]:
    """Build a chart figure's HTML and the viewport it is drawn for.

    Args:
        spec: A figure whose ``kind`` is one of :data:`CHART_KINDS`.
        share: Center a row chart on a wider canvas for link previews.

    Returns:
        The HTML, viewport width and viewport height.
    """
    if spec.kind in ROW_KINDS:
        width, height = BAR_W, BAR_TOP + len(spec.x) * BAR_ROW + BAR_FOOT
        page_w = round(height * SHARE_RATIO) if share else width
        extra: dict[str, str | int] = {
            "logo": xfriars_logo_uri(),
            "row": BAR_ROW,
            "top": BAR_TOP,
            "page_w": page_w,
        }
    else:
        width, height, extra = FIG_VIEWPORT_W, FIG_VIEWPORT_H, {}
    html = _JINJA_ENV.get_template(_CHART_TEMPLATES[spec.kind]).render(
        spec=json.dumps(spec.model_dump(mode="json"), default=str),
        width=width,
        height=height,
        **extra,
        **_figure_tokens(),
    )
    return html, int(extra.get("page_w", width)), height


def share_path(chart_path: Path) -> Path:
    """Where the link-preview copy of a row chart is written."""
    return chart_path.with_name(f"{chart_path.stem}_share.png")


def render_chart(spec: Figure, out_path: Path) -> Path:
    """Render a chart figure (bar/line/scatter) to ``out_path`` as a PNG.

    Args:
        spec: A figure whose ``kind`` is one of :data:`CHART_KINDS`.
        out_path: Destination ``.png`` path; parent dirs are created.

    Returns:
        ``out_path``.

    Raises:
        FigureRenderError: If the figure kind is not a chart kind.
        RenderError: If Playwright rendering fails.
    """
    if spec.kind not in CHART_KINDS:
        raise FigureRenderError(f"{spec.kind!r} is not a chart kind (figure {spec.id!r})")

    html, width, height = figure_html(spec)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        html_to_png(html, out_path, width, height, LAYOUT_CHECK)
        if spec.kind in ROW_KINDS:
            html, width, height = figure_html(spec, share=True)
            html_to_png(html, share_path(out_path), width, height)
    except RenderError as exc:
        raise FigureRenderError(f"figure {spec.id!r} failed to render: {exc}") from exc
    return out_path
