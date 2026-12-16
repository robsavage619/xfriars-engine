"""The editor's one-page memo: a blank template and the checks a filled one must pass.

The fields and rules come from docs/RESEARCH_LAB.md, "First month and editorial handoff".
The check reads the text only. It does not verify a number: run the number audit for that.
"""

from __future__ import annotations

import re

FIELDS = {
    "Question": "The fan's question, in their words.",
    "What changed": "The finding, with its limits.",
    "Strongest contrary evidence": "The best case against it.",
    "Who benefits": "Who gains if this is right.",
    "Denominator and dates": "Out of how many, and from what date to what date.",
    "Ask a reporter": "What only reporting can answer.",
    "Next check": "What gets looked at next, and when.",
    "Decision or question ID": "The one lab ID this memo is about.",
    "Reproduce": "The command or study ID that rebuilds the numbers.",
}
CAUSAL_DESIGN = "Causal design"  # optional: how selection and alternatives are addressed
MAX_WORDS = 500  # ponytail: "one page" as a word count; a rendered page check if it matters
# ponytail: a word list, so it misses paraphrases and can flag an innocent "led to"
CAUSAL = re.compile(
    r"\b(because|caus(?:e|es|ed|ing)|led to|leads to|due to|thanks to|result(?:ed|s) in"
    r"|drove|driven by)\b",
    re.IGNORECASE,
)


def template() -> str:
    """The blank memo, each field with its prompt in an HTML comment."""
    parts = [f"## {name}\n\n<!-- {prompt} -->\n" for name, prompt in FIELDS.items()]
    return "# Editor memo\n\n" + "\n".join(parts)


def check(text: str) -> list[str]:
    """Problems that send a memo back; an empty list means it passes.

    Args:
        text: The filled memo in the template's markdown.
    """
    body = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)
    sections: dict[str, str] = {}
    for chunk in re.split(r"^## ", body, flags=re.MULTILINE)[1:]:
        name, _, rest = chunk.partition("\n")
        sections[name.strip()] = rest.strip()
    problems = [f"missing or empty: {n}" for n in FIELDS if not sections.get(n)]
    dates = sections.get("Denominator and dates", "")
    if dates and not (
        re.search(r"\d{4}-\d{2}-\d{2}", dates)
        and re.search(r"\d", re.sub(r"\d{4}-\d{2}-\d{2}", "", dates))
    ):
        problems.append("Denominator and dates needs a count and a YYYY-MM-DD date")
    if not sections.get(CAUSAL_DESIGN):
        # The fan's question and the reporter's may ask why; only claims are held to it.
        claims = " ".join(
            sections.get(n, "") for n in ("What changed", "Who benefits", "Next check")
        )
        for word in sorted({m.lower() for m in CAUSAL.findall(claims)}):
            problems.append(f"causal wording '{word}' without a '{CAUSAL_DESIGN}' section")
    words = len(body.split())
    if words > MAX_WORDS:
        problems.append(f"{words} words; one page is {MAX_WORDS}")
    return problems
