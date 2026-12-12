"""Normalize any number-and-name dataset into the fields the poster card draws.

The poster never computes: every figure here is read from the dataset's rows, hero,
or facts and only reformatted (leading zero dropped on rates, ordinals spelled out).
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from padres_analytics.glossary import short_glosses

if TYPE_CHECKING:
    from padres_analytics.detect.candidates import ChartDataset

TICKER_ROWS = 5
ROAD_W = 450  # px a zero-based road spans on the breakaway card
DISK_R = 15  # px radius of one rider disk
LANE_GAP = 110  # px two disks in one lane must clear, so each name fits left of its own disk


def _ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def _num(value: float, fmt: str | None) -> str:
    """Format a number the way baseball prints it: .372, not 0.372."""
    if fmt == "d" or (fmt is None and float(value).is_integer()):
        return f"{round(value):,}"
    if fmt and fmt.startswith(".") and fmt.endswith("f") and fmt[1:-1].isdigit():
        digits = int(fmt[1:-1])
    else:
        digits = 3 if abs(value) < 1 else 1
    text = f"{value:.{digits}f}"
    if 0 < abs(value) < 1 and digits >= 2:
        text = text.replace("0.", ".", 1)
    return text


def _is_player(facts: dict[str, Any]) -> bool:
    return any(k in facts for k in ("padre_player_id", "player_id", "subject_id"))


def _empty(dataset: ChartDataset) -> dict[str, Any]:
    return {
        "kicker": dataset.title,
        "who": "",
        "big": "",
        "pill": None,
        "rival": None,
        "takeaway": dataset.subtitle or dataset.title,
        "ticker": [],
        "panel": None,
        "badge": "",
        "note": None,
        "gloss": [],
    }


def _from_gem(dataset: ChartDataset) -> dict[str, Any]:
    f = dataset.facts
    spec = _empty(dataset)
    stat = str(f.get("stat", ""))
    ahead = f.get("relation") == "ahead"
    ranks = str(f.get("row_ranks", "")).split(",")
    hot = {m.row_index for m in dataset.highlight}
    start = max(0, min((min(hot) if hot else 0) - 2, len(dataset.rows) - TICKER_ROWS))
    spec.update(
        badge=stat,
        who=f"{f['player_name']} · {f['place']}",
        big=str(f["career_total"]),
        takeaway=str(f["takeaway"]),
        ticker=[
            {"rank": ranks[i], "label": r[0], "value": str(r[1]), "hot": i in hot}
            for i, r in enumerate(dataset.rows)
            if start <= i < start + TICKER_ROWS
        ],
    )
    if "rival_name" in f:
        gap = f["gap"]
        spec["pill"] = f"Leads by {gap} {stat}" if ahead else f"{gap} {stat} behind"
        spec["rival"] = {
            "who": f"{f['rival_name']} · {f['rival_place']}",
            "big": str(f["rival_total"]),
        }
        spec["panel"] = {"n": str(gap), "u": f"{stat} lead" if ahead else f"{stat} to go"}
    return spec


def _from_hero(dataset: ChartDataset) -> dict[str, Any]:
    hero = dataset.hero or {}
    spec = _empty(dataset)
    scale = hero.get("scale") or {}
    ticker = [
        {"rank": "", "label": r["name"], "value": str(r["shown"]), "hot": bool(r.get("me"))}
        for r in scale.get("rows", [])
    ][-TICKER_ROWS:]
    spec.update(
        kicker=dataset.subtitle or dataset.title,
        who=dataset.title,
        big=re.sub(r"^(-?)0\.(\d{2,})", r"\1.\2", str(hero.get("value", ""))),
        pill=hero.get("label"),
        takeaway=str(hero.get("context") or dataset.subtitle or ""),
        ticker=ticker,
    )
    if scale.get("kind") == "percentile":
        spec["ticker"] = []
    return spec


def _from_bar(dataset: ChartDataset) -> dict[str, Any]:
    cols = dataset.columns
    value_idx = next(i for i, c in enumerate(cols) if c.role == "measure")
    name_idx = next((i for i, c in enumerate(cols) if c.role in ("dimension", "label")), 0)
    fmt = cols[value_idx].format
    spec = _empty(dataset)
    rows = [r for r in dataset.rows if r[value_idx] is not None]
    hot = {m.row_index for m in dataset.highlight}
    focus = min(hot) if hot and min(hot) < len(rows) else 0
    top = rows[focus] if rows else None
    if not hot and top is not None and dataset.headline:
        lead = str(top[name_idx]).split(" (")[0]
        if lead not in dataset.headline:
            raise ValueError(
                f"card would feature {lead!r}, who the claim never names: {dataset.headline!r}"
            )
    shown = len(rows) if dataset.facts.get("_show_all") else TICKER_ROWS
    start = max(0, min(focus - 2, len(rows) - shown))
    no_rank = bool(dataset.facts.get("_no_rank"))
    given = str(dataset.facts.get("row_ranks", "")).split(",")
    if hot and len(given) == len(rows):
        # Never split the highlighted row's tie: show the whole group (up to six rows fit).
        tie = [i for i, r in enumerate(given) if r == given[focus]]
        if len(tie) <= TICKER_ROWS + 1 and not (start <= tie[0] and tie[-1] < start + shown):
            shown = max(shown, len(tie))
            start = max(0, min(tie[0], len(rows) - shown))
    spec["ticker"] = [
        {
            "rank": ""
            if no_rank
            else given[i]
            if len(given) == len(rows)
            else str(1 + sum(float(o[value_idx]) > float(r[value_idx]) for o in rows)),  # type: ignore[arg-type]
            "label": str(r[name_idx]),
            "value": _num(float(r[value_idx]), fmt),  # type: ignore[arg-type]
            "hot": i == focus and bool(hot),
        }
        for i, r in enumerate(rows)
        if start <= i < start + shown
    ]
    spec.update(kicker=dataset.subtitle or dataset.title, takeaway=dataset.title)
    if top is not None:
        spec["who"] = str(top[name_idx])
        spec["big"] = _num(float(top[value_idx]), fmt)  # type: ignore[arg-type]
    return spec


def _from_percentiles(dataset: ChartDataset) -> dict[str, Any]:
    f = dataset.facts
    cols = dataset.columns
    pct_idx = next(i for i, c in enumerate(cols) if c.key == "percentile")
    name_idx = next(i for i, c in enumerate(cols) if c.role == "dimension")
    rows = sorted(
        (r for r in dataset.rows if r[pct_idx] is not None),
        key=lambda r: float(r[pct_idx]),  # type: ignore[arg-type]
        reverse=True,
    )
    spec = _empty(dataset)
    best = rows[0] if rows else None
    spec["ticker"] = [
        {
            "rank": "",
            "label": str(r[name_idx]),
            "value": _ordinal(int(r[pct_idx])),  # type: ignore[arg-type]
            "pct": int(r[pct_idx]),  # type: ignore[arg-type]
            "hot": i == 0,
        }
        for i, r in enumerate(rows)
    ]
    spec["pct"] = bool(rows)
    spec["gloss"] = short_glosses([str(r[name_idx]) for r in rows])
    spec.update(kicker=dataset.subtitle or dataset.title, who=dataset.title)
    if best is not None:
        spec["big"] = _ordinal(int(best[pct_idx]))  # type: ignore[arg-type]
        spec["pill"] = str(best[name_idx])
        # `tools_shown` is written with the counts the detector's takeaway cites, so a
        # card carrying it may use that line; an older candidate keeps the plain label.
        if "n_metrics" in f:
            spec["takeaway"] = dataset.headline or ""
        elif "tools_shown" in f and dataset.framing:
            spec["takeaway"] = dataset.framing
            if "top 10%" in dataset.framing:
                spec["note"] = "top 10%"
        else:
            spec["takeaway"] = f"Best mark: {f.get('best_metric', best[name_idx])}"
    return spec


def poster_spec(dataset: ChartDataset, card: str) -> dict[str, Any]:
    """Return the poster fields for a dataset about to render as ``card``.

    Args:
        dataset: The validated dataset.
        card: Resolved card type ("poster", "hero", "bar", "slider", "conjunction").

    Returns:
        A dict with kicker, who, big, pill, rival, takeaway, ticker, panel.
    """
    if card == "poster":
        return _from_gem(dataset)
    if card == "hero":
        return _from_hero(dataset)
    if card in ("slider", "conjunction"):
        return _from_percentiles(dataset)
    return _from_bar(dataset)


def breakaway_spec(dataset: ChartDataset) -> dict[str, Any]:
    """Place each leaderboard row on a zero-based road, stacking disks that would overlap.

    ``frac`` is value / max, so a disk's distance from the start is its total and nothing
    is zoomed. Players level on a total share one x and stack in lanes; so do near neighbors.

    Args:
        dataset: A franchise leaderboard dataset from ``detect/gems.py``.

    Returns:
        Rows with rank, label, value, frac, lane and hot, plus the gap slate and pen note.
    """
    f = dataset.facts
    rows = [r for r in dataset.rows if r[1] is not None]
    values = [float(r[1]) for r in rows]  # type: ignore[arg-type]
    top = max(values)
    ranks = str(f.get("row_ranks", "")).split(",")
    hot = {m.row_index for m in dataset.highlight}
    lane_x: list[list[float]] = []
    lanes = [0] * len(rows)
    for i in sorted(range(len(rows)), key=lambda k: -values[k]):
        x = values[i] / top * ROAD_W
        lane = next(
            (n for n, xs in enumerate(lane_x) if all(abs(x - o) >= LANE_GAP for o in xs)),
            len(lane_x),
        )
        if lane == len(lane_x):
            lane_x.append([])
        lane_x[lane].append(x)
        lanes[i] = lane
    spec: dict[str, Any] = {
        "rows": [
            {
                "rank": ranks[i] if len(ranks) == len(rows) else str(i + 1),
                "label": str(r[0]),
                "value": _num(values[i], "d"),
                "frac": values[i] / top,
                "lane": lanes[i],
                "hot": i in hot,
            }
            for i, r in enumerate(rows)
        ],
        "road": ROAD_W,
        "r": DISK_R,
        "stat": str(f.get("stat", "")),
        "slate": None,
        "note": None,
    }
    if "rival_name" in f and "gap" in f:
        ahead = f.get("relation") == "ahead"
        gap, rival = f["gap"], f["rival_name"]
        spec["slate"] = {
            "gap": str(gap),
            "ahead": ahead,
            "stat": str(f.get("stat", "")),
            "a": float(f["rival_total"]) / top,  # type: ignore[arg-type]
            "b": float(f["career_total"]) / top,  # type: ignore[arg-type]
        }
        spec["note"] = f"clear of {rival}" if ahead else f"behind {rival}"
    return spec
