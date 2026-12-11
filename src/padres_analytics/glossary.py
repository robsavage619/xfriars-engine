"""Plain-language glossary — make sabermetrics approachable for casual fans.

Every number the engine surfaces (xwOBA, FIP, xwOBACON, Barrel%) is a wall to a
fan who doesn't already speak the language. This module is the single source of
truth that turns any stat into *what it means* plus *where this value ranks*, so
accessibility is enforced by construction rather than re-improvised per card.

The benchmark anchors are standard sabermetric rules of thumb (FanGraphs-style
reference scales), not tuned thresholds — they describe the league, not the
account's taste. Where the engine has a live league value (e.g. league xwOBA), a
caller should prefer that; these are the static fallbacks a casual gloss needs.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Term:
    """One stat, explained for someone who has never heard of it.

    Attributes:
        name: Display name (e.g. "xwOBA").
        plain: One sentence a casual fan understands — no jargon inside it.
        average: League-average reference value.
        elite: Roughly the value that reads as elite.
        higher_is_better: Direction of "good".
        scale: How the value is written ("rate3" = .371, "pct" = 12%, "runs" = 3.20,
            "speed" = 29.1 ft/s, "gap" = +.025).
        ranked: False for a stat where neither direction is good, such as a luck gap.
        show_average: False when the league value comes from the data, so the typed
            ``average`` only sorts tiers and is never printed.
    """

    name: str
    plain: str
    average: float
    elite: float
    higher_is_better: bool
    scale: str = "rate3"
    ranked: bool = True
    show_average: bool = True


# Keyed by a stable metric slug. Anchors are league rules of thumb, not gates.
GLOSSARY: dict[str, Term] = {
    "woba": Term(
        "wOBA",
        "one number for everything a hitter does at the plate, weighted by how much "
        "each outcome actually helps a team score",
        0.320,
        0.370,
        True,
        show_average=False,
    ),
    "xwoba": Term(
        "xwOBA",
        "what a hitter's contact *should* be worth based on how hard and at what angle "
        "he hits the ball — stripping out luck and where the fielders happened to stand",
        0.320,
        0.370,
        True,
        show_average=False,
    ),
    "xwobacon": Term(
        "xwOBA on contact",
        "the same expected value, but only counting balls he put in play — a read on "
        "how well he's squaring the ball up, ignoring walks and strikeouts",
        0.370,
        0.450,
        True,
    ),
    "obp": Term(
        "on-base percentage",
        "how often he reaches base — hits, walks, and hit-by-pitches all count",
        0.320,
        0.370,
        True,
    ),
    "era": Term(
        "ERA",
        "earned runs a pitcher allows per nine innings — the classic run-prevention number",
        4.20,
        3.20,
        False,
        scale="runs",
    ),
    "fip": Term(
        "FIP",
        "what a pitcher's ERA *should* be if you judge only what he controls — strikeouts, "
        "walks, and home runs — and take luck and his defense out of it",
        4.20,
        3.20,
        False,
        scale="runs",
    ),
    "barrel_pct": Term(
        "Barrel%",
        "how often he hits a ball in the perfect speed-and-angle window that almost always "
        "goes for extra bases",
        8.0,
        14.0,
        True,
        scale="pct",
    ),
    "hard_hit_pct": Term(
        "Hard-Hit%",
        "the share of his batted balls hit at 95 mph or harder",
        40.0,
        50.0,
        True,
        scale="pct",
    ),
    "chase_pct": Term(
        "chase rate",
        "how often he swings at pitches outside the strike zone — lower is more disciplined",
        28.0,
        22.0,
        False,
        scale="pct",
    ),
    "k_pct": Term(
        "strikeout rate",
        "the share of his plate appearances that end in a strikeout — lower is better",
        22.0,
        16.0,
        False,
        scale="pct",
    ),
    "ops": Term(
        "OPS",
        "on-base percentage plus slugging, a quick read on how often a hitter reaches "
        "base and how much power comes with it",
        0.720,
        0.900,
        True,
    ),
    "sprint_speed": Term(
        "sprint speed",
        "how fast a player runs at full effort, in feet per second",
        27.0,
        30.0,
        True,
        scale="speed",
    ),
    "xwoba_gap": Term(
        "xwOBA-wOBA gap",
        "expected wOBA minus actual wOBA. Above zero, the results have been worse than "
        "the contact deserved; below zero, better",
        0.0,
        0.0,
        True,
        scale="gap",
        ranked=False,
    ),
}
# The scan registry calls Barrel% "barrel_rate".
GLOSSARY["barrel_rate"] = GLOSSARY["barrel_pct"]


def _fmt(value: float, scale: str) -> str:
    if scale == "rate3":
        return f"{value:.3f}".lstrip("0") or "0"
    if scale == "pct":
        return f"{value:.0f}%"
    if scale == "speed":
        return f"{value:.1f} ft/s"
    if scale == "gap":
        return f"{value:+.3f}".replace("0.", ".", 1)
    return f"{value:.2f}"  # runs


def tier(metric: str, value: float) -> str | None:
    """Where a value sits on the league scale: elite / above / below average / poor.

    Returns ``None`` for an unknown or unranked metric. Direction-aware (lower is better for
    ERA, FIP, chase, K%).
    """
    term = GLOSSARY.get(metric)
    if term is None or not term.ranked:
        return None
    midpoint = (term.average + term.elite) / 2
    if term.higher_is_better:
        if value >= term.elite:
            return "elite"
        if value >= midpoint:
            return "above average"
        if value >= term.average:
            return "roughly average"
        return "below average"
    if value <= term.elite:
        return "elite"
    if value <= midpoint:
        return "above average"
    if value <= term.average:
        return "roughly average"
    return "below average"


def explain(metric: str, value: float | None = None) -> str | None:
    """A casual-fan gloss: what the stat means, and where this value ranks.

    With ``value`` omitted, returns just the plain definition. Returns ``None`` for
    an unknown metric so callers can fall back to the raw label.
    """
    term = GLOSSARY.get(metric)
    if term is None:
        return None
    if value is None:
        return f"{term.name} is {term.plain}."
    if not term.ranked:
        return f"{term.name} is {term.plain}. Here it is {_fmt(value, term.scale)}."
    rank = tier(metric, value)
    if not term.show_average:
        return f"{term.name} is {term.plain}. At {_fmt(value, term.scale)} that's {rank}."
    avg = _fmt(term.average, term.scale)
    return (
        f"{term.name} is {term.plain}. At {_fmt(value, term.scale)} that's {rank} "
        f"(league average is about {avg})."
    )


# One-line glosses for card row labels, most jargon first. No digits: card text is digit-audited.
SHORT_GLOSS: dict[str, str] = {
    "xwOBA": "what the contact should be worth, luck removed",
    "xSLG": "expected power, from the quality of contact",
    "Barrel %": "share of balls hit at the ideal speed and angle",
    "Whiff %": "share of swings that miss",
    "Chase %": "share of swings at pitches outside the zone",
    "Hard Hit %": "share of balls hit very hard",
}


def short_glosses(labels: list[str], limit: int = 2) -> list[str]:
    """Return up to ``limit`` "label: gloss" lines for the jargon among ``labels``."""
    shown = [f"{k}: {v}" for k, v in SHORT_GLOSS.items() if k in labels]
    return shown[:limit]
