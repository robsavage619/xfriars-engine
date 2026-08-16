"""Alt text for the card — the numbers, for readers who can't see the PNG.

Every card ships as an image whose numbers exist nowhere else in the post. To a
screen-reader user, and to anyone whose client hasn't loaded the media, an
xFriars post is currently a caption gesturing at a chart that isn't there. That
is a distribution problem before it is a compliance one: analysis creates impact
only when it is translated into something the audience can actually receive
(``french-torres-ronda-2022-ch31-information-dissemination``), and
``pickering-2019-inclusive-design-patterns`` is the pattern source.

The text is generated from ``facts_json`` and nothing else, deterministically, so
it passes through the same ``digit_audit`` as the caption. That is the whole
design: alt text describing numbers the card doesn't show would be a second,
unaudited channel for exactly the errors the engine exists to prevent.

Written to be *read aloud*, which is a different register from either the caption
or the on-card labels: no ALL-CAPS titles (a screen reader spells those out), no
decorative punctuation, and the subject and headline number first, because a
listener cannot skim back.
"""

from __future__ import annotations

from typing import Any

# X truncates alt text past 1000 characters. Budget below it, because a
# mid-sentence cut is worse than a shorter description.
MAX_ALT_CHARS = 950

# Roles whose columns carry the comparison worth naming aloud.
_VALUE_ROLES = frozenset({"value", "measure", "magnitude"})


def _clean(text: str) -> str:
    """Normalise a rendered label for speech.

    Card titles are set in caps for the visual hierarchy; a screen reader may
    spell those letter by letter, so they are lowered back to sentence case.
    """
    stripped = " ".join(str(text).split())
    if stripped.isupper():
        return stripped.capitalize()
    return stripped


def _fmt(value: Any) -> str:
    """Render a cell without inventing precision the payload doesn't carry."""
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


def _rows_summary(dataset: dict[str, Any], limit: int = 4) -> str:
    """Name the top rows of the chart, so the ranking is audible.

    A listener gets the shape of the leaderboard — who is on it and where the
    subject sits — rather than "chart showing swing rate", which conveys nothing.
    """
    columns = dataset.get("columns") or []
    rows = dataset.get("rows") or []
    if not columns or not rows:
        return ""

    label_idx = next(
        (i for i, c in enumerate(columns) if c.get("role") in {"label", "category", "entity"}),
        0,
    )
    value_idx = next(
        (i for i, c in enumerate(columns) if c.get("role") in _VALUE_ROLES),
        1 if len(columns) > 1 else 0,
    )
    unit = (columns[value_idx].get("unit") or "") if value_idx < len(columns) else ""

    parts: list[str] = []
    for row in rows[:limit]:
        if value_idx >= len(row) or label_idx >= len(row):
            continue
        label, value = row[label_idx], row[value_idx]
        if label is None or value is None:
            continue
        parts.append(f"{_clean(str(label))} {_fmt(value)}{unit}")
    if not parts:
        return ""

    more = len(rows) - len(parts)
    tail = f", and {more} more" if more > 0 else ""
    return "; ".join(parts) + tail


def build_alt_text(facts_json: dict[str, Any]) -> str:
    """Describe the card in prose, using only numbers the payload already holds.

    Args:
        facts_json: The stored dataset payload — the same dict the digit audit
            checks the caption against.

    Returns:
        Alt text of at most :data:`MAX_ALT_CHARS` characters. Never empty: a card
        with no recognisable structure still gets its title and source, because
        silent alt text is indistinguishable from a missing image.
    """
    # facts_json *is* the ChartDataset dump — the same corpus the digit audit reads.
    dataset = facts_json
    facts = facts_json.get("facts") or {}

    sentences: list[str] = []

    title = _clean(dataset.get("title") or facts_json.get("headline") or "xFriars card")
    subtitle = dataset.get("subtitle")
    opener = f"Chart titled {title}"
    if subtitle:
        opener += f", {_clean(str(subtitle))}"
    sentences.append(opener + ".")

    # The hero number is the card's whole argument, so it leads.
    hero = dataset.get("hero") or {}
    if hero.get("value") is not None:
        hero_line = f"The headline figure is {_fmt(hero['value'])}"
        if hero.get("label"):
            hero_line += f" {_clean(str(hero['label']))}"
        if hero.get("context"):
            hero_line += f", {_clean(str(hero['context']))}"
        sentences.append(hero_line + ".")

    rows = _rows_summary(dataset)
    if rows:
        sentences.append(f"The chart shows {rows}.")

    # Population and sample size are what make the claim bounded rather than
    # absolute — a sighted reader gets them from the card footer.
    population = dataset.get("population_label")
    n = dataset.get("n")
    if population and n:
        sentences.append(f"Compared against {_clean(str(population))}, sample size {n}.")
    elif population:
        sentences.append(f"Compared against {_clean(str(population))}.")

    framing = dataset.get("framing") or facts_json.get("headline")
    if framing:
        sentences.append(_clean(str(framing)).rstrip(".") + ".")

    scope = dataset.get("claim_scope") or facts.get("claim_scope")
    source = dataset.get("source")
    if source and scope:
        sentences.append(f"Source {_clean(str(source))}, {_clean(str(scope))}.")
    elif source:
        sentences.append(f"Source {_clean(str(source))}.")

    alt = " ".join(sentences)
    if len(alt) <= MAX_ALT_CHARS:
        return alt

    # Drop whole sentences from the end rather than cutting mid-number: a
    # truncated figure is a wrong figure.
    trimmed: list[str] = []
    for sentence in sentences:
        if len(" ".join([*trimmed, sentence])) > MAX_ALT_CHARS:
            break
        trimmed.append(sentence)
    return " ".join(trimmed) if trimmed else title[:MAX_ALT_CHARS]
