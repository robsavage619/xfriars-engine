"""Padres game card: run balls plus decision plates.

Every number rendered is a facts value, formatted only. Ball positions, sizes
and arrow paths are layout geometry and never appear as text.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import quote

from padres_analytics.render.cards import (
    _JINJA_ENV,
    RenderError,
    _frame_photo,
    _html_to_png,
    _player_photo,
    _token_kwargs,
)
from padres_analytics.render.creases import crease_svg
from padres_analytics.render.handmade import marker_bg, wobble
from padres_analytics.render.mlb_assets import team_logo_uri
from padres_analytics.render.tokens import CARD_VIEWPORT_H, CARD_VIEWPORT_W

# Spec: docs/CARD_SPATIAL_SPEC.md. (y, height) in CSS px on the 540 x 675 canvas.
BANDS: dict[str, tuple[int, int]] = {
    "header": (24, 96),
    "score": (136, 72),
    "balls": (224, 120),
    "plate": (376, 64),
    "label": (456, 20),
    "tiles": (480, 56),
    "other": (552, 48),
    "footer": (632, 20),
}
_BALL_X, _BALL_W = 78, 432
_ROW_H, _ROW_GAP = 52, 16
_MAX_PITCH = 48
_TILE_W, _TILE_GUTTER = 440 / 6, 8
_TILE_WORDS = {
    "IP": "Innings",
    "H": "Hits",
    "R": "Runs",
    "ER": "Earned runs",
    "BB": "Walks",
    "K": "Strikeouts",
}
_PADRES_ID = 135
SCORE_FLOOR_PX = 40  # spec shrink order: one line from the max down to 40, then stack
SCORE_TEXT_PX = 472  # 478 content width minus the 6 px marker overshoot
_PAD_SIDE = "padres"
_LINE_KEYS = (
    ("ip", "inningsPitched", "IP"),
    ("h", "hits", "H"),
    ("r", "runs", "R"),
    ("er", "earnedRuns", "ER"),
    ("bb", "baseOnBalls", "BB"),
    ("k", "strikeOuts", "K"),
)


def _pid(p: dict[str, Any] | None) -> int | None:
    if not p:
        return None
    return p.get("id", p.get("pitcher_id"))


def _tiles(starter: dict[str, Any] | None, seed: int) -> list[tuple[str, Any, str, float]]:
    line = (starter or {}).get("line") or {}
    out = []
    for short, long, label in _LINE_KEYS:
        v = line.get(short, line.get(long))
        if v is not None:
            i = len(out)
            out.append(
                (
                    _TILE_WORDS[label],
                    v,
                    f"transform:translate(0,{wobble(seed + 900 + i, 1):.2f}px) "
                    f"rotate({wobble(seed + 950 + i, 0.6):.2f}deg)",
                    round(30 + i * (_TILE_W + _TILE_GUTTER), 1),
                )
            )
    return out


def _pitch(pr: int, orr: int) -> int:
    """Ball pitch from the spec formula: the longer row fits 432 px, the shorter keeps a tail."""
    hi, lo = max(pr, orr), min(pr, orr)
    pitch = _MAX_PITCH
    if hi:
        pitch = min(pitch, _BALL_W // hi)
    if lo:
        pitch = min(pitch, 296 // lo)
    return max(pitch, 4)


def _row(
    kind: str, runs: int, pitch: int, d: float, seed: int, tail: bool, logo: str | None, abbr: str
) -> dict[str, Any]:
    balls = [
        {
            "x": round(i * pitch + (pitch - d) / 2, 1),
            "y": round((_ROW_H - d) / 2 + wobble(seed + i * 4 + 1, 1.5), 1),
            "rot": round(wobble(seed + i * 4, 14), 1),
            "sw": round(7 + wobble(seed + i * 4 + 2, 0.9), 1),
            "sw2": round(5 + wobble(seed + i * 4 + 3, 0.7), 1),
        }
        for i in range(runs)
    ]
    tail_x = runs * pitch + (16 if runs else 0)
    return {
        "kind": kind,
        "runs": runs,
        "balls": balls,
        "tail": tail,
        "tail_x": tail_x,
        "y": 0 if kind == "pad" else _ROW_H + _ROW_GAP,
        "logo": logo,
        "abbr": abbr,
    }


def _hl_style(seed: int, cream: bool = False) -> str:
    """Inline custom properties for one highlighter swipe (own seed, own tilt)."""
    bg = marker_bg(seed, cream=cream).replace('"', "'")
    return f"--mk:{bg};--rot:{wobble(seed + 5000, 0.8):.2f}deg"


def _hatch_bg(seed: int) -> str:
    """Irregular hatch: lines a little off parallel, uneven spacing and weight."""
    lines = []
    x, i = -130.0, 0
    while x < 490:
        j = seed * 31 + i
        x += 6.5 + wobble(j, 1.2)
        top = wobble(j + 1, 2.1)
        lines.append(
            f'<line x1="{x:.1f}" y1="130" x2="{x + 130 + top:.1f}" y2="0" '
            f'stroke="#1C1714" stroke-opacity="{0.07 + 0.04 * abs(wobble(j + 2, 1)):.2f}" '
            f'stroke-width="{1.2 + wobble(j + 3, 0.4):.2f}"/>'
        )
        i += 4
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 480 130" '
        f'preserveAspectRatio="xMidYMid slice">{"".join(lines)}</svg>'
    )
    return f"url('data:image/svg+xml;utf8,{quote(svg, safe='/:=,; ')}')"


def _plate(
    label: str, p: dict[str, Any], starter: dict[str, Any] | None, opp_name: str
) -> dict[str, Any]:
    padre = p.get("side") == _PAD_SIDE
    return {
        "label": label,
        "name": p.get("name"),
        "team": "Padres" if padre else opp_name,
        "padre": padre,
        "starter": starter is not None and _pid(p) == _pid(starter),
    }


def _dec(facts: dict[str, Any], key: str, long: str) -> dict[str, Any] | None:
    """Decision pitcher from either facts shape; None when the box has none."""
    if p := facts.get(long):
        return p
    d = (facts.get("decisions") or {}).get(key)
    if not d:
        return None
    return {
        "id": d.get("pitcher_id", d.get("id")),
        "name": d.get("name"),
        "side": _PAD_SIDE if d.get("is_padre") else "opponent",
    }


def _plates(
    facts: dict[str, Any], opp_name: str
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """The gold decision plate and the (up to two) paper plates below the tiles."""
    starter = facts.get("starter")
    loss = facts.get("turning_point") or _dec(facts, "L", "losing_pitcher")
    win = _dec(facts, "W", "winning_pitcher")
    won = facts.get("result") == "W"
    big_p, big_label = (win, "Winning pitcher") if won else (loss, "Losing pitcher")
    other_p, other_label = (loss, "Losing pitcher") if won else (win, "Winning pitcher")
    big = _plate(big_label, big_p, starter, opp_name) if big_p else None
    slims = [
        _plate(label, p, starter, opp_name)
        for label, p in ((other_label, other_p), ("Save", _dec(facts, "S", "save_pitcher")))
        if p
    ]
    return big, slims


def _record(rec: dict[str, Any], streak: str) -> str:
    if not rec:
        return ""
    text = f"{rec['w']}-{rec['l']} after game {rec['game_number']}"
    return f"{text} · {streak}" if streak else text


@lru_cache(maxsize=1)
def _score_font() -> Any:
    from PIL import ImageFont

    from padres_analytics.render.tokens import BIG_SHOULDERS_TTF

    font = ImageFont.truetype(str(BIG_SHOULDERS_TTF), 1000)
    font.set_variation_by_axes([800])
    return font


def score_width_em(text: str) -> float:
    """Width of the score line in em, from the real Big Shoulders 800 advances."""
    try:
        return _score_font().getlength(text.upper()) / 1000
    except (OSError, ValueError):
        return 0.42 * len(text)


def _streak(facts: dict[str, Any]) -> str:
    s = facts.get("streak_after") or {}
    n = s.get("length")
    if not n or n <= 1:
        return ""
    won = str(s.get("type", "")).upper().startswith("W")
    return f"{'won' if won else 'lost'} {n} in a row"


def _line_label(facts: dict[str, Any], big: dict[str, Any] | None) -> str:
    starter = facts.get("starter")
    return "His line" if starter and big and big["starter"] else ""


def _line_sep(facts: dict[str, Any], big: dict[str, Any] | None) -> dict[str, Any] | None:
    """Owner label for a line that is not the decision pitcher's: name him, flag ND."""
    starter = facts.get("starter")
    if not starter or (big and big["starter"]):
        return None
    return {"name": starter.get("name"), "nd": starter.get("decision") == "ND"}


def _view(facts: dict[str, Any]) -> dict[str, Any]:
    pr, orr = facts["padres_runs"], facts["opponent_runs"]
    opp = facts["opponent"]
    opp_name = opp.get("name") or opp.get("abbrev") or ""
    rec = facts.get("record_after") or {}
    seed = int(facts["game_pk"])
    big, slims = _plates(facts, opp_name)
    tiles = _tiles(facts.get("starter"), seed)
    pitch = _pitch(pr, orr)
    d = float(min(46, pitch - 2, _ROW_H - 6))
    pad_logo = team_logo_uri(_PADRES_ID)
    opp_logo = team_logo_uri(opp["id"]) if opp.get("id") is not None else None
    logos = bool(pad_logo and opp_logo)
    short_is_pad = pr < orr
    opp_abbr = opp.get("abbrev") or opp_name[:3].upper()
    rows = [
        _row("pad", pr, pitch, d, seed * 10 + 1, short_is_pad, pad_logo if logos else None, "SD"),
        _row(
            "opp",
            orr,
            pitch,
            d,
            seed * 10 + 2,
            not short_is_pad,
            opp_logo if logos else None,
            opp_abbr,
        ),
    ]
    for r, n in zip(rows, (710, 711), strict=True):
        r["logo_rot"] = round(wobble(seed + n, 0.8), 2)
    return {
        "B": BANDS,
        "score_floor": SCORE_FLOOR_PX,
        "kicker": "Final · Extra innings" if facts.get("extra_innings") else "Final",
        "rows": rows,
        "pitch": pitch,
        "ball_d": d,
        "logos": (pad_logo, opp_logo) if logos else None,
        "hl": {
            k: _hl_style(seed * 7 + n, cream=k == "name")
            for n, k in enumerate(("name", "score", "score2", "note", "shut"), 1)
        },
        "stamp_rot": round(wobble(seed + 700, 4), 1),
        "shut_rot": round(wobble(seed + 702, 0.9), 1),
        "reg": 0.8 if seed % 2 else -0.8,
        "rseed": 17 + seed % 997,
        "hatch_bg": _hatch_bg(seed),
        "hatch": bool(big and facts.get("result") == "L" and big["padre"]),
        "opp_name": opp_name,
        "record": _record(rec, _streak(facts)),
        "stack": score_width_em(f"Padres {pr}, {opp_name} {orr}") * SCORE_FLOOR_PX > SCORE_TEXT_PX,
        "shutout": facts.get("margin_class") == "shutout",
        "big": big,
        "slims": slims,
        "tiles": tiles,
        "line_label": _line_label(facts, big),
        "line_sep": _line_sep(facts, big),
    }


def game_card_html(facts: dict[str, Any], photo: str | None = None) -> str:
    """Render the game card to an HTML string (no browser needed).

    Args:
        facts: The game facts dict (see ``detect/game_card.py``).
        photo: Absolute headshot path for the Padres starter, or None for the
            no-face layout.

    Returns:
        Fully rendered HTML.
    """
    return _JINJA_ENV.get_template("card_game.html.j2").render(
        f=facts,
        photo=photo,
        creases=crease_svg(facts["game_pk"]),
        **_view(facts),
        **_token_kwargs(),
    )


def _usable_photo(pid: int | None) -> str | None:
    from padres_analytics.render.framing import face_box

    path = _player_photo(pid)
    return path if path and face_box(Path(path)) is not None else None


def render_game_card(facts: dict[str, Any], out_path: Path) -> Path:
    """Render a game card PNG.

    A headshot with no detectable face, or one that fails the framing gate,
    drops to the no-face layout; it is never cropped to fit.

    Args:
        facts: The game facts dict.
        out_path: Destination PNG path.

    Returns:
        ``out_path``.

    Raises:
        RenderError: If rendering fails.
    """
    out_path.parent.mkdir(parents=True, exist_ok=True)
    photo = _usable_photo(_pid(facts.get("starter")))
    for attempt in (photo, None):
        try:
            _html_to_png(
                game_card_html(facts, attempt),
                out_path,
                CARD_VIEWPORT_W,
                CARD_VIEWPORT_H,
                after_layout=lambda page, p=attempt: _frame_photo(page, p),
            )
            return out_path
        except RenderError as exc:
            if attempt is None or "photo framing" not in str(exc):
                raise
    return out_path


__all__ = ["RenderError", "game_card_html", "render_game_card"]
