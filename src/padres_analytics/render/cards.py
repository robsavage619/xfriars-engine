"""Card renderer — Jinja2 → Playwright for tables and role-typed datasets."""

from __future__ import annotations

import contextlib
import json
import logging
import tempfile
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

from padres_analytics.detect.candidates import (
    ChartDataset,
    SeriesPayload,
    SpatialDataset,
    StoryCard,
    TablePayload,
)
from padres_analytics.render.framing import face_box, fit_pos_y, measure
from padres_analytics.render.poster import breakaway_spec, poster_spec
from padres_analytics.render.select import IMPLEMENTED_CARDS, select_card
from padres_analytics.render.tokens import (
    ASSETS_DIR,
    BARLOW_BOLD_TTF,
    BARLOW_REGULAR_TTF,
    BARLOW_SEMIBOLD_TTF,
    BASEBALL_JS,
    BG_DEEP,
    BG_PANEL,
    BIG_SHOULDERS_TTF,
    BROWN,
    BROWN_DIM,
    CARD_VIEWPORT_H,
    CARD_VIEWPORT_W,
    CAVEAT_TTF,
    D3_JS,
    DENSITY_RAMP,
    DEVICE_SCALE,
    DM_SANS_TTF,
    GOLD,
    GOLD_DIM,
    HAIRLINE,
    HIGHLIGHT_BG,
    HIGHLIGHT_EDGE,
    HIT_FILL,
    HOT,
    HR_FILL,
    INK,
    INK_SOFT,
    INTER_TTF,
    NEGATIVE,
    OUT_FILL,
    PAPER,
    PAPER_PANEL,
    PLOT_JS,
    POSITIVE,
    ROCK_SALT_TTF,
    ROUGH_JS,
    ROUGHJS,
    ROW_ALT,
    SLATE,
    SPACE_GROTESK_TTF,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    VIEWPORT_H,
    VIEWPORT_W,
    XBH_FILL,
    XFRIARS_LOGO_CARD_PNG,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from playwright.sync_api import Browser

logger = logging.getLogger(__name__)

_TEMPLATES_DIR = Path(__file__).parent / "templates"

_JINJA_ENV = Environment(
    loader=FileSystemLoader(str(_TEMPLATES_DIR)),
    autoescape=select_autoescape(["html", "j2"]),
)


class RenderError(RuntimeError):
    """Raised when card rendering fails. Never silently swallowed."""


@contextmanager
def _get_browser() -> Iterator[Browser]:
    """Launch a short-lived Chromium browser for one render call.

    A fresh browser is created per call so sync_playwright stays on the calling
    thread — avoids greenlet conflicts when called from FastAPI's threadpool.

    Yields:
        A Playwright Browser instance.

    Raises:
        RenderError: If Playwright/Chromium is not installed or fails to launch.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RenderError(
            "playwright not installed. Run: uv run playwright install chromium"
        ) from exc

    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                yield browser
            finally:
                browser.close()
    except RenderError:
        raise
    except Exception as exc:
        raise RenderError(
            f"Failed to launch Chromium. Run: uv run playwright install chromium\n{exc}"
        ) from exc


_VISUALS = ("table", "bars")


_SUFFIX_MULTIPLIERS = {"K": 1e3, "M": 1e6, "B": 1e9}


def _parse_numeric(raw: str) -> float:
    """Parse display-formatted numbers like '$4.25M', '47.1', '2,345' to float."""
    s = raw.strip().replace("$", "").replace("%", "").replace(",", "")
    if s and s[-1].upper() in _SUFFIX_MULTIPLIERS:
        try:
            return float(s[:-1]) * _SUFFIX_MULTIPLIERS[s[-1].upper()]
        except ValueError:
            pass
    try:
        return float(s)
    except ValueError:
        return 0.0


def _bar_rows(payload: TablePayload) -> list[dict[str, str | float]]:
    """Shape table rows into bar-chart rows, scaled to the max numeric final column."""
    from padres_analytics.render.mlb_assets import team_logo_path

    values = [_parse_numeric(str(r[-1])) for r in payload.rows]
    max_v = max(values) if values else 1.0
    if max_v <= 0:
        max_v = 1.0
    rows = []
    for r, v in zip(payload.rows, values, strict=True):
        sub = " · ".join(str(c) for c in r[2:-1]) if len(r) > 3 else ""
        label = str(r[1])
        logo = team_logo_path(label)
        rows.append(
            {
                "rank": str(r[0]),
                "label": label,
                "sub": sub,
                "value": str(r[-1]),
                "pct": round(max(v / max_v * 100, 3.0), 1),
                "logo": str(logo) if logo else "",
            }
        )
    return rows


def _token_kwargs() -> dict[str, object]:
    return {
        "bg_deep": BG_DEEP,
        "bg_panel": BG_PANEL,
        "paper": PAPER,
        "paper_panel": PAPER_PANEL,
        "ink": INK,
        "ink_soft": INK_SOFT,
        "brown": BROWN,
        "brown_dim": BROWN_DIM,
        "hairline": HAIRLINE,
        "hot": HOT,
        "slate": SLATE,
        "out_fill": OUT_FILL,
        "hit_fill": HIT_FILL,
        "xbh_fill": XBH_FILL,
        "hr_fill": HR_FILL,
        "density_ramp": list(DENSITY_RAMP),
        "baseball_js": str(BASEBALL_JS),
        "text_muted": TEXT_MUTED,
        "gold": GOLD,
        "gold_dim": GOLD_DIM,
        "text_primary": TEXT_PRIMARY,
        "text_secondary": TEXT_SECONDARY,
        "row_alt": ROW_ALT,
        "highlight_bg": HIGHLIGHT_BG,
        "highlight_edge": HIGHLIGHT_EDGE,
        "positive": POSITIVE,
        "negative": NEGATIVE,
        "inter_ttf": str(INTER_TTF),
        "barlow_regular_ttf": str(BARLOW_REGULAR_TTF),
        "barlow_semibold_ttf": str(BARLOW_SEMIBOLD_TTF),
        "barlow_bold_ttf": str(BARLOW_BOLD_TTF),
        "xfriars_logo": str(XFRIARS_LOGO_CARD_PNG),
        "paper_grain": str(ASSETS_DIR / "paper_grain.jpg"),
        "d3_js": str(D3_JS),
        "plot_js": str(PLOT_JS),
        "rough_js": str(ROUGH_JS),
        "roughjs": str(ROUGHJS),
        "caveat_ttf": str(CAVEAT_TTF),
        "rock_salt_ttf": str(ROCK_SALT_TTF),
        "dm_sans_ttf": str(DM_SANS_TTF),
        "big_shoulders_ttf": str(BIG_SHOULDERS_TTF),
        "space_grotesk_ttf": str(SPACE_GROTESK_TTF),
    }


def _render_table(
    payload: TablePayload,
    out_path: Path,
    visual: str = "table",
) -> None:
    """Render a TablePayload to a PNG via Playwright.

    Args:
        payload: The validated table payload.
        out_path: Destination PNG path.
        visual: "table" (default) or "bars".

    Raises:
        RenderError: On any Playwright or rendering failure, or unknown visual.
    """
    if visual not in _VISUALS:
        raise RenderError(f"Unknown visual {visual!r}. Available: {', '.join(_VISUALS)}")

    if visual == "bars":
        template = _JINJA_ENV.get_template("bar_card.html.j2")
        extra: dict[str, object] = {"bar_rows": _bar_rows(payload)}
    else:
        template = _JINJA_ENV.get_template("table_card.html.j2")
        extra = {
            "columns": payload.columns,
            "rows": payload.rows,
            "is_projection": False,
        }

    html = template.render(
        title=payload.title,
        subtitle=payload.subtitle,
        as_of=str(payload.as_of),
        highlight_row=payload.highlight_row,
        source=payload.source,
        **extra,
        **_token_kwargs(),
    )

    _html_to_png(html, out_path, VIEWPORT_W, VIEWPORT_H)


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


# Poster gate: the ranked list must end above the footer and start below the title band.
TICKER_CHECK = """() => {
  const t = document.getElementById("ticker"), f = document.querySelector(".footer"),
        b = document.querySelector(".band");
  if (!t || !t.children.length) return [];
  const tb = t.getBoundingClientRect(), out = [];
  if (tb.bottom > f.getBoundingClientRect().top + 1) out.push("ranked list runs into the footer");
  if (tb.top < b.getBoundingClientRect().bottom - 1) out.push("ranked list runs into the title");
  return out;
}"""


# Unit-chart gate: every drawn plate sits on its slot, and no name leaves its plate or the canvas.
NAMEPLATE_CHECK = """() => {
  const out = [];
  document.querySelectorAll("[data-box]").forEach(g => {
    const [x, y, w, h] = g.dataset.box.split(",").map(Number), b = g.getBBox();
    const d = Math.max(Math.abs(b.x - x), Math.abs(b.y - y),
                       Math.abs(b.x + b.width - x - w), Math.abs(b.y + b.height - y - h));
    if (d > 3) out.push(`plate at ${x.toFixed(0)},${y.toFixed(0)} drifted ${d.toFixed(1)}px`);
  });
  document.querySelectorAll("text[data-fit]").forEach(t => {
    const [x, w] = t.dataset.fit.split(",").map(Number), b = t.getBBox();
    if (b.x < x - 0.5 || b.x + b.width > x + w + 0.5)
      out.push(`"${t.textContent}" overflows its plate`);
  });
  const years = document.querySelectorAll("[data-year]").length;
  const want = Number(document.querySelector("svg").dataset.years);
  if (years !== want) out.push(`drew ${years} of ${want} years`);
  document.querySelectorAll("[data-year]").forEach(g => {
    const n = g.querySelectorAll("[data-box]").length;
    if (n !== Number(g.dataset.count))
      out.push(`${g.dataset.year}: ${n} plates for ${g.dataset.count}`);
  });
  return out.slice(0, 5);
}"""


# Accuracy gate for hand-drawn charts: pen wobble must never move a mark off its data position.
# Dots carry data-expect="cx,cy" (tolerance 1.5px); bars carry data-box="x,y,w,h" (3px, edges bow).
DRIFT_CHECK = """() => {
  const out = [];
  document.querySelectorAll("[data-expect]").forEach(g => {
    const [cx, cy] = g.dataset.expect.split(",").map(Number), b = g.getBBox();
    const d = Math.hypot(b.x + b.width / 2 - cx, b.y + b.height / 2 - cy);
    if (d > 1.5) out.push(`dot at ${cx.toFixed(0)},${cy.toFixed(0)} drifted ${d.toFixed(1)}px`);
  });
  document.querySelectorAll("[data-box]").forEach(g => {
    const [x, y, w, h] = g.dataset.box.split(",").map(Number), b = g.getBBox();
    const d = Math.max(Math.abs(b.x - x), Math.abs(b.y - y),
                       Math.abs(b.x + b.width - x - w), Math.abs(b.y + b.height - y - h));
    if (d > 3) out.push(`bar at ${x.toFixed(0)},${y.toFixed(0)} drifted ${d.toFixed(1)}px`);
  });
  return out.slice(0, 5);
}"""


def html_to_png(
    html: str, out_path: Path, viewport_w: int, viewport_h: int, check: str | None = None
) -> None:
    """Public alias of :func:`_html_to_png` for reuse by other renderers."""
    _html_to_png(html, out_path, viewport_w, viewport_h, check)


_PANEL_PROBE = """() => {
  const f = document.querySelector(".face"), i = f && f.querySelector("img");
  if (!i) return null;
  const r = f.getBoundingClientRect(), pos = getComputedStyle(i).objectPosition.split(" ");
  return {pw: r.width, ph: r.height, x: pos[0], y: parseFloat(pos[1]), pct: pos[1].endsWith("%")};
}"""


def _frame_photo(page: Any, photo: str | None) -> list[str]:
    """Judge the headshot's crop in its drawn panel; refit it once if it fails.

    The panel's size is only known after layout, so the crop is judged here, from the
    real panel box. A crop that fails is refitted from the face box. Anything still
    failing after the refit is returned as a problem and blocks the screenshot.
    """
    from PIL import Image

    if not photo or not (probe := page.evaluate(_PANEL_PROBE)) or not probe["pct"]:
        return []
    box = face_box(Path(photo))
    if box is None:
        logger.warning("framing not judged, no face found in %s", Path(photo).name)
        return []
    with Image.open(photo) as im:
        size = im.size
    panel = (probe["pw"], probe["ph"])
    if measure(box, size, panel, probe["y"] / 100).ok:
        return []
    pos = fit_pos_y(box, size, panel)
    page.evaluate(
        "([x, y]) => { const i = document.querySelector('.face img');"
        " i.style.objectPosition = x + ' ' + y + '%'; }",
        [probe["x"], pos * 100],
    )
    return [f"photo framing: {i}" for i in measure(box, size, panel, pos).issues]


def _html_to_png(
    html: str,
    out_path: Path,
    viewport_w: int,
    viewport_h: int,
    check: str | None = None,
    after_layout: Callable[[Any], list[str]] | None = None,
) -> None:
    """Screenshot a rendered HTML string to a PNG via headless Chromium.

    The HTML is written to a temp file and loaded over ``file://`` so vendored
    fonts/JS resolve. Templates using D3/Plot signal completion via the
    ``#chart-ready`` sentinel; CSS-only cards simply have no sentinel.

    Args:
        html: Fully rendered HTML.
        out_path: Destination PNG path.
        viewport_w: CSS-pixel viewport width (PNG width = this x DEVICE_SCALE).
        viewport_h: CSS-pixel viewport height.
        check: Optional JS function run on the drawn page. It returns a list of
            layout problems, and any problem blocks the screenshot.
        after_layout: Optional Python check run on the page after ``check``. It may
            adjust the page, and any problem it returns blocks the screenshot.

    Raises:
        RenderError: On any Playwright failure or a failed ``check``.
    """
    with tempfile.NamedTemporaryFile(
        suffix=".html", delete=False, mode="w", encoding="utf-8"
    ) as tmp:
        tmp.write(html)
        tmp_path = tmp.name

    try:
        with _get_browser() as browser:
            page = browser.new_page(
                viewport={"width": viewport_w, "height": viewport_h},
                device_scale_factor=DEVICE_SCALE,
            )
            page.goto(f"file://{tmp_path}", wait_until="domcontentloaded")
            # D3/Plot-rendered templates signal completion via #chart-ready sentinel
            with contextlib.suppress(Exception):
                page.wait_for_selector("#chart-ready", timeout=3000)
            if check:
                page.evaluate("() => document.fonts.ready.then(() => true)")
                if problems := page.evaluate(check):
                    raise RenderError(f"layout check failed: {'; '.join(problems)}")
            if after_layout and (problems := after_layout(page)):
                raise RenderError(f"layout check failed: {'; '.join(problems)}")
            page.screenshot(path=str(out_path), full_page=False)
            page.close()
    except RenderError:
        raise
    except Exception as exc:
        raise RenderError(f"Playwright rendering failed: {exc}") from exc
    finally:
        Path(tmp_path).unlink(missing_ok=True)


_CARD_TEMPLATES: dict[str, str] = {
    "hero": "card_hero.html.j2",
    "slider": "card_slider.html.j2",
    "scatter": "card_scatter.html.j2",
    "conjunction": "card_conjunction.html.j2",
    "poster": "card_poster.html.j2",
    "nameplates": "card_nameplates.html.j2",
    "pricefan": "card_pricefan.html.j2",
    "bump": "card_bump.html.j2",
    "breakaway": "card_breakaway.html.j2",
}

# Number-and-name cards share one poster layout, fed by render/poster.py.
# Bottom edge of the poster photo: "torn", "halftone", "pinstripe" or "slash".
POSTER_EDGE = "torn2"

_POSTER_CARDS = frozenset({"poster", "hero", "bar", "slider", "conjunction"})

# Spatial (event-level) cards — each carries the rigor harness. Grows per phase.
_SPATIAL_TEMPLATES: dict[str, str] = {
    "spray": "card_spray.html.j2",
    "hr": "card_hr.html.j2",
    "launch": "card_launch.html.j2",
    "movement": "card_movement.html.j2",
    "zone": "card_zone.html.j2",
    "hotcold": "card_hotcold.html.j2",
    "release": "card_release.html.j2",
    "rolling": "card_rolling.html.j2",
    "swingtake": "card_swingtake.html.j2",
    "batspeed": "card_batspeed.html.j2",
}


_PLAYER_ID_KEYS = ("padre_player_id", "player_id", "subject_id")


def _padres_logo() -> str | None:
    """Absolute path of the Padres logo, the poster's stand-in when there is no headshot."""
    from padres_analytics.render.mlb_assets import team_logo_path

    path = team_logo_path("SDP")
    return str(path) if path else None


def _player_photo(player_id: int | None) -> str | None:
    """Absolute headshot path for an MLBAM id, or None when absent or a stand-in."""
    from padres_analytics.render.mlb_assets import player_photo_path

    if player_id is None:
        return None
    path = player_photo_path(player_id)
    return str(path) if path else None


def _resolve_headshot(dataset: ChartDataset) -> str | None:
    """Resolve an absolute headshot path from the dataset's audited player id.

    Looks through the dataset's flat ``facts`` for a known player-id key and
    downloads/caches the MLB headshot. Returns None when no id is present or the
    fetch fails — the templates degrade gracefully to no photo.

    Args:
        dataset: The dataset being rendered.

    Returns:
        Absolute filesystem path to the headshot PNG, or None.
    """
    from padres_analytics.render.mlb_assets import player_photo_path

    facts = dataset.facts or {}
    for key in _PLAYER_ID_KEYS:
        raw = facts.get(key)
        if raw is None:
            continue
        try:
            path = player_photo_path(int(raw))
        except (ValueError, TypeError):
            return None
        return str(path) if path else None
    return None


def _render_dataset(
    dataset: ChartDataset,
    out_path: Path,
    card: str | None = None,
) -> str:
    """Render a ChartDataset to a portrait PNG, picking the card from data shape.

    Args:
        dataset: The validated, role-typed dataset.
        out_path: Destination PNG path.
        card: Explicit card-type override; defaults to the selector's choice.

    Returns:
        The card type that was rendered.

    Raises:
        RenderError: If the chosen card has no template yet, or rendering fails.
    """
    chosen = card or select_card(dataset)
    if chosen not in IMPLEMENTED_CARDS or chosen not in _CARD_TEMPLATES:
        raise RenderError(
            f"Card type {chosen!r} not renderable yet. "
            f"Implemented: {', '.join(sorted(_CARD_TEMPLATES))}"
        )

    # Resolve the protagonist's headshot from the audited player id, if any.
    photo = _resolve_headshot(dataset)
    hero = dict(dataset.hero) if dataset.hero else None
    if hero is not None and photo and not hero.get("photo"):
        hero["photo"] = photo

    template = _JINJA_ENV.get_template(
        _CARD_TEMPLATES["poster"] if chosen in _POSTER_CARDS else _CARD_TEMPLATES[chosen]
    )
    if chosen == "breakaway":
        poster = json.dumps(breakaway_spec(dataset), default=str)
    elif chosen in _POSTER_CARDS:
        poster = json.dumps(poster_spec(dataset, chosen), default=str)
    else:
        poster = "null"
    html = template.render(
        poster=poster,
        edge=POSTER_EDGE,
        team_logo=_padres_logo() if chosen in _POSTER_CARDS else None,
        title=dataset.title,
        subtitle=dataset.subtitle,
        as_of=str(dataset.as_of),
        source=dataset.source,
        hero=hero,
        photo=photo,
        framing=dataset.framing,
        population_label=dataset.population_label,
        n=dataset.n,
        dataset=json.dumps(dataset.model_dump(mode="json"), default=str),
        **_token_kwargs(),
    )

    # ponytail: only the redesigned cards are gated; add each as it is redrawn.
    check = LAYOUT_CHECK if chosen in {"slider", "hero"} else None
    if chosen in _POSTER_CARDS:
        check = f"() => [...({check or '() => []'})(), ...({TICKER_CHECK})()]"
    if chosen == "nameplates":
        check = NAMEPLATE_CHECK
    if chosen == "breakaway":
        check = DRIFT_CHECK
    if chosen in {"pricefan", "bump"}:
        check = LAYOUT_CHECK
    framing = (lambda page: _frame_photo(page, photo)) if chosen in _POSTER_CARDS else None
    _html_to_png(html, out_path, CARD_VIEWPORT_W, CARD_VIEWPORT_H, check, framing)
    return chosen


def _render_spatial(dataset: SpatialDataset, out_path: Path) -> str:
    """Render a SpatialDataset (event-level card) to a portrait PNG.

    The rigor harness (n/coverage/handedness/park) is required on the model, so a
    card that cannot state its denominators never reaches this function.

    Args:
        dataset: The validated spatial dataset.
        out_path: Destination PNG path.

    Returns:
        The card type rendered.

    Raises:
        RenderError: If the card type has no template yet, or rendering fails.
    """
    if dataset.card not in _SPATIAL_TEMPLATES:
        raise RenderError(
            f"Spatial card {dataset.card!r} not renderable yet. "
            f"Implemented: {', '.join(sorted(_SPATIAL_TEMPLATES))}"
        )

    template = _JINJA_ENV.get_template(_SPATIAL_TEMPLATES[dataset.card])
    photo = _player_photo(dataset.player_id)
    points = json.dumps([p.model_dump(mode="json") for p in dataset.points], default=str)
    html = template.render(
        title=dataset.title,
        subtitle=dataset.subtitle,
        as_of=str(dataset.as_of),
        hero=dataset.hero,
        n=dataset.n,
        coverage=dataset.coverage,
        handedness=dataset.handedness,
        park=dataset.park,
        pov=dataset.pov,
        note=dataset.note,
        source=dataset.source,
        points=points,
        surface=json.dumps(dataset.surface),
        photo=photo,
        team_logo=None if photo else _padres_logo(),
        **_token_kwargs(),
    )
    check = DRIFT_CHECK
    _html_to_png(html, out_path, CARD_VIEWPORT_W, CARD_VIEWPORT_H, check)
    return dataset.card


def _render_story(card: StoryCard, out_path: Path) -> None:
    """Render a StoryCard infographic to a portrait PNG, resolving block headshots."""
    from padres_analytics.render.mlb_assets import player_photo_path

    blocks: list[dict[str, object]] = []
    for block in card.blocks:
        data = block.model_dump()
        photo = None
        if block.player_id is not None:
            try:
                resolved = player_photo_path(block.player_id)
            except (ValueError, TypeError):
                resolved = None
            photo = str(resolved) if resolved else None
        data["photo"] = photo
        blocks.append(data)

    template = _JINJA_ENV.get_template("card_story.html.j2")
    html = template.render(
        title=card.title,
        kicker=card.kicker,
        subtitle=card.subtitle,
        as_of=str(card.as_of),
        hero=card.hero,
        blocks=blocks,
        narrative=card.narrative,
        source=card.source,
        **_token_kwargs(),
    )
    _html_to_png(html, out_path, CARD_VIEWPORT_W, CARD_VIEWPORT_H)


def render(
    facts: TablePayload | SeriesPayload | ChartDataset | SpatialDataset | StoryCard,
    out_dir: Path,
    candidate_id: str,
    visual: str = "table",
    card: str | None = None,
) -> Path:
    """Render a facts payload to ``out_dir/<candidate_id>.png``.

    Same payload → same pixels (deterministic within a Chromium version).

    Args:
        facts: Validated payload object.
        out_dir: Output directory. Created if absent.
        candidate_id: Used as the output filename stem.
        visual: Legacy TablePayload card type — "table" or "bars".
        card: ChartDataset card-type override; defaults to the data-shape selector.

    Returns:
        Path to the rendered PNG.

    Raises:
        RenderError: On any rendering failure. Never returns a partial file.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{candidate_id}.png"

    if isinstance(facts, StoryCard):
        _render_story(facts, out_path)
    elif isinstance(facts, SpatialDataset):
        _render_spatial(facts, out_path)
    elif isinstance(facts, ChartDataset):
        _render_dataset(facts, out_path, card=card)
    elif isinstance(facts, TablePayload):
        _render_table(facts, out_path, visual=visual)
    elif isinstance(facts, SeriesPayload):
        raise RenderError("SeriesPayload rendering not yet implemented (Phase 4)")
    else:
        raise RenderError(f"Unknown payload type: {type(facts)}")

    if not out_path.exists():
        raise RenderError(f"Renderer completed but output file missing: {out_path}")

    logger.info("Rendered card: %s", out_path)
    return out_path
