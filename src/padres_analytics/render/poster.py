"""Normalise any number-and-name dataset into the fields the poster card draws.

The poster never computes: every figure here is read from the dataset's rows, hero,
or facts and only reformatted (leading zero dropped on rates, ordinals spelled out).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from padres_analytics.detect.candidates import ChartDataset

TICKER_ROWS = 5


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
        big=str(hero.get("value", "")),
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
    start = max(0, min(focus - 2, len(rows) - TICKER_ROWS))
    no_rank = bool(dataset.facts.get("_no_rank"))
    spec["ticker"] = [
        {
            "rank": ""
            if no_rank
            else str(1 + sum(float(o[value_idx]) > float(r[value_idx]) for o in rows)),  # type: ignore[arg-type]
            "label": str(r[name_idx]),
            "value": _num(float(r[value_idx]), fmt),  # type: ignore[arg-type]
            "hot": i == focus and bool(hot),
        }
        for i, r in enumerate(rows)
        if start <= i < start + TICKER_ROWS
    ]
    spec.update(kicker=dataset.subtitle or dataset.title, takeaway=dataset.title)
    if top is not None:
        spec["who"] = str(top[name_idx])
        spec["big"] = _num(float(top[value_idx]), fmt)  # type: ignore[arg-type]
        label = cols[value_idx].label
        if len(label) <= 4:
            spec["panel"] = {"n": label.upper(), "u": ""}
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
        {"rank": "", "label": str(r[name_idx]), "value": _ordinal(int(r[pct_idx])), "hot": i == 0}  # type: ignore[arg-type]
        for i, r in enumerate(rows[:TICKER_ROWS])
    ]
    spec.update(kicker=dataset.subtitle or dataset.title, who=dataset.title)
    if best is not None:
        spec["big"] = _ordinal(int(best[pct_idx]))  # type: ignore[arg-type]
        spec["pill"] = f"percentile · {best[name_idx]}"
        spec["takeaway"] = (
            dataset.subtitle or ""
            if "n_metrics" in f
            else f"Best mark: {f.get('best_metric', best[name_idx])}"
        )
        if len(str(best[name_idx])) <= 4:
            spec["panel"] = {"n": str(best[name_idx]), "u": ""}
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
