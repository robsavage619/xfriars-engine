"""Padres start summary card: swing map plus per-pitch-type velocity vs baseline.

Every number rendered is a facts value, formatted only. Pixel coordinates are
layout geometry and never appear as text.
"""

from __future__ import annotations

import math
import re
from itertools import pairwise
from pathlib import Path
from typing import Any

from padres_analytics.render import mlb_assets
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
from padres_analytics.render.tokens import CARD_VIEWPORT_H, CARD_VIEWPORT_W

_PLATE_FT = 0.45
_PLATE_GAP = 8.0
_FX0, _FX1, _FZ0, _FZ1 = -2.0, 2.0, 0.5, 4.5
# Spec: docs/CARD_SPATIAL_SPEC.md. Every y and height is CSS px on the 540 x 675 canvas.
LAYOUT = {
    "header": (24, 96),
    "hero": (136, 248),
    "table": (400, 200),
    "footer": (632, 20),
    "plot_x": 46,
    "plot": 248,
    "col_x": 310,
    "col_w": 200,
    "face": (438, 72, 96),
    "text_w": 368,
    "row_h_max": 44,
    "table_head": 14,
    "rows_top": 22,
    "bar_w": 154,
    "bar_pad": 4,
    "bar_label_w": 46,
    "bar_px_per_mph": 100,
}  # fmt: skip
_GOLD_BAR = "#C99A2E"
_MARK_INSET = 8.0
_ZL_W = 130.0
_R_HOLLOW, _R_FILLED = 4.3, 6.6
_CODE_W = 8.0
_BAR_COL_X = 236
_HALO, _OWN_CLEAR = 2.0, 3.0
_MAX_LABEL_GAP = 14.0
_MIN_PIN_GAP = 16.0
_PITCH_COLORS = {
    "FF": "#A3201B",
    "SI": "#2C6E7F",
    "ST": "#D98A00",
    "SL": "#6B3FA0",
    "CH": "#2F6B2F",
    "FC": "#B03A7A",
    "CU": "#1F4E9B",
    "KC": "#1F4E9B",
    "FS": "#0E8A8A",
    "KN": "#7A5206",
}
_FALLBACK_COLORS = ("#A3201B", "#2C6E7F", "#D98A00", "#6B3FA0", "#2F6B2F", "#1F4E9B")


_PITCH_NAMES = {
    "FF": "Four-seam",
    "SI": "Sinker",
    "ST": "Sweeper",
    "SL": "Slider",
    "CH": "Changeup",
    "FC": "Cutter",
    "CU": "Curveball",
    "KC": "Curveball",
    "FS": "Splitter",
    "KN": "Knuckleball",
    "SV": "Slurve",
    "CS": "Slow curve",
    "SC": "Screwball",
    "EP": "Eephus",
    "FO": "Forkball",
    "PO": "Pitchout",
    "FA": "Fastball",
    "UN": "Unknown",
}
_DECISIONS = {"W": "Win", "L": "Loss", "S": "Save"}


def _n(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


def _fmt(value: float | int | str) -> str:
    return str(value)


def _signed(value: float) -> str:
    s = str(value)
    return s if s.startswith("-") else f"+{s}"


def _crease_clip() -> str:
    """Even-odd clip path that keeps fold creases off the plot square and the table."""
    px, ph = LAYOUT["plot_x"], LAYOUT["plot"]
    hy = LAYOUT["hero"][0]
    ty, th = LAYOUT["table"]
    return (
        "path(evenodd, 'M0 0 H540 V675 H0 Z "
        f"M{px} {hy} h{ph} v{ph} h{-ph} Z M30 {ty} h480 v{th} h-480 Z')"
    )


def _seg_hits(
    a: tuple[float, float], b: tuple[float, float], box: tuple[float, float, float, float]
) -> bool:
    """True when the segment a-b, with a 2 px stroke allowance, touches the box."""
    n = max(int(math.hypot(b[0] - a[0], b[1] - a[1])), 1)
    for i in range(n + 1):
        x = a[0] + (b[0] - a[0]) * i / n
        y = a[1] + (b[1] - a[1]) * i / n
        if box[0] - 2 <= x <= box[2] + 2 and box[1] - 2 <= y <= box[3] + 2:
            return True
    return False


def _spread_pinned(
    marks: list[dict[str, Any]], lo: tuple[float, float], hi: tuple[float, float]
) -> None:
    """Spread overlapping clamped marks along the frame edge they are pinned to."""
    groups: dict[tuple[str, float], list[dict[str, Any]]] = {}
    for m in marks:
        if m["pin_z"] and not m["pin_x"]:
            groups.setdefault(("h", m["cy"]), []).append(m)
        elif m["pin_x"] and not m["pin_z"]:
            groups.setdefault(("v", m["cx"]), []).append(m)
    for (axis, _), g in groups.items():
        key = "cx" if axis == "h" else "cy"
        low, high = (lo[0], hi[0]) if axis == "h" else (lo[1], hi[1])
        g.sort(key=lambda m: m[key])
        for prev, cur in pairwise(g):
            cur[key] = round(max(cur[key], prev[key] + _MIN_PIN_GAP), 1)
        g[-1][key] = min(g[-1][key], high)
        for cur, nxt in reversed(list(pairwise(g))):
            cur[key] = round(min(cur[key], nxt[key] - _MIN_PIN_GAP), 1)
        for m in g:
            m[key] = max(m[key], low)


def _code_labels(
    marks: list[dict[str, Any]],
    zlabel: tuple[float, float, str],
    outlines: list[tuple[tuple[float, float], tuple[float, float]]],
    plot: tuple[float, float, float, float],
) -> list[dict[str, Any]]:
    """Pitch-code labels per cluster of filled marks, on a side clear within 14px."""
    filled = [m for m in marks if m["whiff"]]
    parent = list(range(len(filled)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, a in enumerate(filled):
        for j in range(i + 1, len(filled)):
            b = filled[j]
            if math.hypot(a["cx"] - b["cx"], a["cy"] - b["cy"]) < 12:
                parent[find(j)] = find(i)
    groups: dict[int, list[dict[str, Any]]] = {}
    for i, m in enumerate(filled):
        groups.setdefault(find(i), []).append(m)

    placed: list[tuple[float, float, float, float]] = []
    zx, zy, anchor = zlabel
    lo = {"middle": zx - _ZL_W / 2, "start": zx}.get(anchor, zx - _ZL_W)
    placed.append((lo, zy - 12, lo + _ZL_W, zy + 4))
    px0, py0, px1, py1 = plot
    tick_top = py1 - 14
    placed.append((px0, tick_top, px0 + 32, py1))
    placed.append((px1 - 26, tick_top, px1, py1))

    def radius(m: dict[str, Any]) -> float:
        return _R_FILLED if m["whiff"] else _R_HOLLOW

    def gap(box: tuple[float, float, float, float], m: dict[str, Any]) -> float:
        dx = max(box[0] - m["cx"], 0.0, m["cx"] - box[2])
        dy = max(box[1] - m["cy"], 0.0, m["cy"] - box[3])
        return math.hypot(dx, dy) - radius(m)

    out: list[dict[str, Any]] = []
    for g in groups.values():
        g.sort(key=lambda m: m["cx"])
        codes: list[str] = []
        for m in g:
            if m["code"] not in codes:
                codes.append(m["code"])
        base = "·".join(codes)
        texts = [f"{base} chased", base] if all(m["chase"] for m in g) else [base]
        xs, ys = [m["cx"] for m in g], [m["cy"] for m in g]
        d = 13.0
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)

        def fits(
            halo: tuple[float, float, float, float],
            box: tuple[float, float, float, float],
            g: list[dict[str, Any]] = g,
        ) -> bool:
            return (
                all(gap(halo, o) >= (_OWN_CLEAR if o in g else 0.0) for o in marks)
                and all(
                    not (
                        halo[0] < qx1 + 2
                        and halo[2] > qx0 - 2
                        and halo[1] < qy1 + 2
                        and halo[3] > qy0 - 2
                    )
                    for qx0, qy0, qx1, qy1 in placed
                )
                and halo[0] >= px0 + 1
                and halo[2] <= px1 - 1
                and halo[1] >= py0 + 1
                and halo[3] <= py1 - 1
                and not any(_seg_hits(a, b, halo) for a, b in outlines)
                and min(gap(box, o) for o in g) <= _MAX_LABEL_GAP
            )

        done = False
        for text in texts:
            w = _CODE_W * len(text)
            sides = [
                (max(xs) + d, my + 4, "start", (max(xs) + d, my - 7, max(xs) + d + w, my + 4)),
                (min(xs) - d, my + 4, "end", (min(xs) - d - w, my - 7, min(xs) - d, my + 4)),
                (mx, min(ys) - d - 2, "middle",
                 (mx - w / 2, min(ys) - d - 12, mx + w / 2, min(ys) - d - 1)),
                (mx, max(ys) + d + 12, "middle",
                 (mx - w / 2, max(ys) + d + 2, mx + w / 2, max(ys) + d + 13)),
            ]  # fmt: skip
            for tx, ty, anc, box in sides:
                halo = (box[0] - _HALO, box[1] - _HALO, box[2] + _HALO, box[3] + _HALO)
                if fits(halo, box):
                    placed.append(halo)
                    out.append({"x": round(tx, 1), "y": round(ty, 1), "anchor": anc, "code": text})
                    done = True
                    break
            if done:
                break
    return out


def _shadow(
    ox: float, oy: float, pw: float, ph: float, band: tuple[float, float, float, float]
) -> dict[str, float]:
    """Edge band around the rulebook zone, clipped to the plot box."""
    x0, y0 = max(ox, band[0]), max(oy, band[1])
    x1, y1 = min(ox + pw, band[2]), min(oy + ph, band[3])
    return {"x": round(x0, 1), "y": round(y0, 1), "w": round(x1 - x0, 1), "h": round(y1 - y0, 1)}


def _grid(
    zx0: float, zy0: float, zx1: float, zy1: float
) -> list[tuple[float, float, float, float]]:
    """Inner 3x3 grid lines of the zone box."""
    w, h = (zx1 - zx0) / 3, (zy1 - zy0) / 3
    return [
        *((round(zx0 + i * w, 1), zy0, round(zx0 + i * w, 1), zy1) for i in (1, 2)),
        *((zx0, round(zy0 + j * h, 1), zx1, round(zy0 + j * h, 1)) for j in (1, 2)),
    ]


def _plate(cx: float, band_bottom: float, phw: float, scale: float, floor: float) -> str:
    """Schematic home plate: true width, reduced depth, flat edge up, point down."""
    half = phw * scale
    top = band_bottom + _PLATE_GAP
    depth = min(_PLATE_FT * scale, max(floor - top - 2, 6.0))
    side = depth * 0.45
    pts = [
        (cx - half, top),
        (cx + half, top),
        (cx + half, top + side),
        (cx, top + depth),
        (cx - half, top + side),
    ]
    return " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)


def _bars(pitches: list[dict[str, Any]]) -> dict[str, Any]:
    """Zero line and px-per-mph for the change bars (layout geometry only).

    The scale is fixed at ``bar_px_per_mph`` so a 0.3 mph move never looks like a 1.3
    mph one across cards, and shrinks only when the largest moves would not fit.
    """
    deltas = [p["delta_mph"] for p in pitches if p.get("delta_mph") is not None]
    neg = max([-d for d in deltas if d < 0], default=0.0)
    pos = max([d for d in deltas if d > 0], default=0.0)
    pad = float(LAYOUT["bar_pad"])
    k = float(LAYOUT["bar_px_per_mph"])
    if neg + pos:
        k = min(k, (LAYOUT["bar_w"] - 2 * pad - LAYOUT["bar_label_w"]) / (neg + pos))
    return {"k": k, "zero": round(pad + neg * k, 1)}


def _of(miss: int, swings: int) -> tuple[str, str]:
    return f"{miss} of {swings}", f"{'swing' if swings == 1 else 'swings'} missed"


def _headline(facts: dict[str, Any]) -> tuple[str, str, str]:
    """Headline as (before, highlighted finding clause, after); empty without finding."""
    line = facts["line"]
    runs = f"{_n(line['er'], 'earned run', 'earned runs')} in {line['ip']} IP"
    fin = facts.get("finding")
    if not fin:
        return "", "", ""
    if fin.get("all_faster"):
        return f"{runs}, ", "with every pitch faster than his earlier starts", "."
    if fin.get("all_slower"):
        return f"{runs}, ", "with every pitch slower than his earlier starts", "."
    return f"{runs}.", "", ""


def _fit_headline(facts: dict[str, Any]) -> tuple[tuple[str, str, str], int]:
    """Headline parts and the font size (16, then 15) that fits two lines, else fail."""
    hl = _headline(facts)
    text = "".join(hl)
    for size in (16, 15):
        if len(text) <= 2 * int(LAYOUT["text_w"] / (0.55 * size)):
            return hl, size
    raise RenderError(f"headline over two lines at 15px: {text!r}")


def _note_top(row_h: int, n_rows: int) -> int:
    """Table-relative top of the pen note: just under the last row."""
    return int(LAYOUT["rows_top"] + row_h * n_rows + 4)


def _gold_note(facts: dict[str, Any]) -> str:
    """Pen note for the gold bar: who moved most, in words. Empty without a gold row."""
    fin = facts.get("finding") or {}
    code = fin.get("biggest_change_pitch") or fin.get("fastest_gain_pitch")
    row = next((p for p in facts["pitches"] if p["pitch_type"] == code), None)
    if not code or not row or row.get("delta_mph") is None or len(facts["swings"]) < 8:
        return ""
    verb = "gained" if row["delta_mph"] > 0 else "lost"
    return f"{_PITCH_NAMES.get(code, code)} {verb} the most speed"


def _view(facts: dict[str, Any]) -> dict[str, Any]:
    n_rows = len(facts["pitches"])
    if n_rows > 7:
        raise RenderError(f"{n_rows} pitch types; the table holds at most 7")
    zone = facts["zone"]
    any_delta = any(p.get("delta_mph") is not None for p in facts["pitches"])
    few = len(facts["swings"]) < 8
    _hl, head_size = _fit_headline(facts)
    note_h = 30 if _gold_note(facts) else 0
    row_h = min(LAYOUT["row_h_max"], (LAYOUT["table"][1] - LAYOUT["rows_top"] - note_h) // n_rows)
    ox, oy, plot = float(LAYOUT["plot_x"]), 0.0, float(LAYOUT["plot"])
    scale = plot / (_FX1 - _FX0)
    ph = pw = plot

    def px(x: float) -> float:
        return round(ox + (x - _FX0) * scale, 1)

    def pz(z: float) -> float:
        return round(oy + (_FZ1 - z) * scale, 1)

    def pin(v: float, lo: float, hi: float) -> float:
        return round(min(max(v, lo + _MARK_INSET), hi - _MARK_INSET), 1) if not lo <= v <= hi else v

    colors = {}
    for i, p in enumerate(facts["pitches"]):
        code = p["pitch_type"]
        colors[code] = _PITCH_COLORS.get(code, _FALLBACK_COLORS[i % 6])

    hw = zone["half_width"]

    def inside(s: dict[str, Any]) -> bool:
        """The same per-swing zone test the builder uses for the counts."""
        return abs(s["x"]) <= hw and zone["sz_bot"] <= s["z"] <= zone["sz_top"]

    marks = []
    for s in facts["swings"]:
        off = not (_FX0 <= s["x"] <= _FX1 and _FZ0 <= s["z"] <= _FZ1)
        cx, cy = px(s["x"]), pz(s["z"])
        pin_x = not _FX0 <= s["x"] <= _FX1
        pin_z = not _FZ0 <= s["z"] <= _FZ1
        if off:
            cx = round(min(max(cx, ox + _MARK_INSET), ox + pw - _MARK_INSET), 1)
            cy = round(min(max(cy, oy + _MARK_INSET), oy + ph - _MARK_INSET), 1)
        marks.append(
            {
                "cx": cx,
                "cy": cy,
                "clamped": off,
                "pin_x": pin_x,
                "pin_z": pin_z,
                "whiff": bool(s["whiff"]),
                "chase": bool(s["whiff"]) and not inside(s),
                "color": colors.get(s["pitch_type"], "#5A4636"),
                "code": s["pitch_type"],
            }
        )
    _spread_pinned(
        marks, (ox + _MARK_INSET, oy + _MARK_INSET), (ox + pw - _MARK_INSET, oy + ph - _MARK_INSET)
    )
    rc = facts["region_counts"]
    phw = zone.get("plate_half_width", hw)
    m = (hw - phw) * scale
    rule = (px(-phw), pz(zone["sz_top"]), px(phw), pz(zone["sz_bot"]))
    band = (px(-hw), pz(zone["sz_top"]) - m, px(hw), pz(zone["sz_bot"]) + m)
    zlabel = (round(ox + pw - 4, 1), oy + 14.0, "end")
    plate = _plate(px(0), band[3], phw, scale, oy + ph)
    ring = [(float(q.split(",")[0]), float(q.split(",")[1])) for q in plate.split()]
    outlines = [
        *zip(ring, [*ring[1:], ring[0]], strict=True),
        ((rule[0], rule[1]), (rule[2], rule[1])),
        ((rule[2], rule[1]), (rule[2], rule[3])),
        ((rule[2], rule[3]), (rule[0], rule[3])),
        ((rule[0], rule[3]), (rule[0], rule[1])),
    ]
    rows = []
    bars = _bars(facts["pitches"])
    fin = facts.get("finding") or {}
    big = fin.get("biggest_change_pitch") or fin.get("fastest_gain_pitch")
    for p in facts["pitches"]:
        d = p.get("delta_mph")
        bar = None
        if d is not None and p.get("baseline_mph") is not None:
            length = round(abs(d) * bars["k"], 1)
            neg = d < 0
            gold = p["pitch_type"] == big
            bar = {
                "x": round(bars["zero"] - length if neg else bars["zero"], 1),
                "w": max(length, 1.0),
                "label": f"{_signed(d)} mph",
                "label_left": round(bars["zero"] + (5 if neg else length + (8 if gold else 5)), 1),
                "color": _GOLD_BAR if gold else "#1C1714",
                "gold": gold,
            }
        swings = p["swings"]
        rows.append(
            {
                "name": _PITCH_NAMES.get(p["pitch_type"], p["pitch_type"]),
                "code": p["pitch_type"],
                "count": _fmt(p["count"]),
                "share": f"{_fmt(p['share_pct'])}%",
                "mph": _fmt(p["avg_mph"]),
                "bar": bar,
                "no_swings": swings == 0,
                "ratio": f"{p['whiffs']}/{swings}",
                "fill": round(100 * p["whiffs"] / swings, 1) if swings else 0,
                "faint": p["count"] < 5,
                "color": colors[p["pitch_type"]],
            }
        )
    has_gold = any(r["bar"] and r["bar"]["gold"] for r in rows)
    note = str(facts["baseline_note"])
    n_earlier = re.search(r"(\d+) earlier", note)
    if any_delta:
        bar_head = (
            f"vs his {n_earlier.group(1)} earlier starts" if n_earlier else "vs his earlier starts"
        )
    else:
        bar_head = "Share of swings missed"
    status = "" if (has_gold or (any_delta and n_earlier)) else note
    gold_row = next((r for r in rows if r["bar"] and r["bar"]["gold"]), None)
    note_x = (
        round(_BAR_COL_X + gold_row["bar"]["x"] + gold_row["bar"]["w"] / 2, 1) if gold_row else 0
    )
    pen = f"{len(facts['swings'])} swings, too few to read" if few else ""
    gold_note = _gold_note(facts) if gold_row else ""
    off_chart = sum(1 for x in marks if x["clamped"])
    return {
        "L": LAYOUT,
        "marks": marks,
        "rows": rows,
        "row_h": row_h,
        "head_size": head_size,
        "few": few,
        "crease_clip": _crease_clip(),
        "n_swings": len(facts["swings"]),
        "any_delta": any_delta,
        "bar_head": bar_head,
        "status": status,
        "zero": bars["zero"],
        "plot_x": ox,
        "plot_y": oy,
        "plot_w": pw,
        "plot_h": ph,
        "in_zone": _of(rc["in_zone_whiffs"], rc["in_zone_swings"]),
        "chased": _of(rc["chase_whiffs"], rc["chase_swings"]),
        "decision": _DECISIONS.get(str(facts["line"].get("decision")), ""),
        "zone_x": px(-phw),
        "zone_y": pz(zone["sz_top"]),
        "zone_w": round(2 * phw * scale, 1),
        "zone_h": round((zone["sz_top"] - zone["sz_bot"]) * scale, 1),
        "zlabel": zlabel,
        "shadow": _shadow(ox, oy, pw, ph, band),
        "grid": _grid(*rule),
        "plate": plate,
        "x_ticks": [
            (ox + 4, f"{_FX0:g} ft", "start"),
            (ox + pw - 4, f"{_FX1:g} ft", "end"),
        ],
        "tick_y": ph - 5,
        "off_y": oy + 14,
        "off_chart": off_chart,
        "off_x": ox + 4,
        "has_gold": has_gold,
        "pen": pen,
        "gold_note": gold_note,
        "note_x": note_x,
        "note_top": _note_top(row_h, n_rows),
        "codes": _code_labels(marks, zlabel, outlines, (ox, oy, ox + pw, oy + ph)),
        "z_ticks": [(pz(float(z)), f"{z} ft") for z in (1, 2, 3, 4)],
    }


def start_card_html(facts: dict[str, Any], photo: str | None = None) -> str:
    """Render the start card to an HTML string (no browser needed).

    Args:
        facts: The start facts dict (see module contract).
        photo: Absolute headshot path, or None for no photo.

    Returns:
        Fully rendered HTML.
    """
    line = facts["line"]
    seed = facts["game_pk"] * 1_000_003 + facts["pitcher_id"]
    template = _JINJA_ENV.get_template("card_start.html.j2")
    pad_logo = mlb_assets.team_logo_uri(135)
    opp_logo = mlb_assets.team_logo_uri(facts["opponent_id"]) if facts.get("opponent_id") else None
    logos_w = (
        12
        + (28 if pad_logo else 0)
        + (28 if opp_logo else 0)
        + (24 if pad_logo and opp_logo else 0)
    )
    name_size = next(
        (
            z
            for z in (32, 28)
            if len(facts["pitcher_name"]) * 0.52 * z + logos_w <= LAYOUT["text_w"]
        ),
        24,
    )
    return template.render(
        name_size=name_size,
        wob=lambda k, amp: round(wobble(seed * 131 + k, amp), 2),
        marker=lambda k: marker_bg(seed * 977 + k),
        f=facts,
        line=line,
        headline=_fit_headline(facts)[0],
        pad_logo=pad_logo,
        opp_logo=opp_logo,
        creases=crease_svg(facts["game_pk"] * 1_000_003 + facts["pitcher_id"]),
        photo=photo,
        site="vs" if facts["home_away"] == "home" else "at",
        **_view(facts),
        **_token_kwargs(),
    )


def render_start_card(facts: dict[str, Any], out_path: Path) -> Path:
    """Render a start summary card PNG.

    Args:
        facts: The start facts dict.
        out_path: Destination PNG path.

    Returns:
        ``out_path``.

    Raises:
        RenderError: If rendering fails.
    """
    out_path.parent.mkdir(parents=True, exist_ok=True)
    photo = _player_photo(facts.get("pitcher_id"))
    _html_to_png(
        start_card_html(facts, photo),
        out_path,
        CARD_VIEWPORT_W,
        CARD_VIEWPORT_H,
        after_layout=lambda page: _frame_photo(page, photo),
    )
    return out_path


__all__ = ["RenderError", "render_start_card", "start_card_html"]
