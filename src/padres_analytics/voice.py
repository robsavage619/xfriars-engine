"""The one voice source: reads ``VOICE.md`` so prompts and audits cannot drift from it."""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

VOICE_PATH = Path(__file__).resolve().parents[2] / "VOICE.md"

_QUOTED = re.compile(r'"([^"]+)"')


def _section(text: str, heading: str) -> str:
    """Body under a heading, up to the next heading of the same or higher level."""
    level = len(heading) - len(heading.lstrip("#"))
    lines = text.splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.strip() == heading) + 1
    body: list[str] = []
    for ln in lines[start:]:
        hashes = len(ln) - len(ln.lstrip("#"))
        if ln.startswith("#") and 0 < hashes <= level:
            break
        body.append(ln)
    return "\n".join(body).strip()


def read() -> str:
    """Full text of ``VOICE.md``."""
    return VOICE_PATH.read_text(encoding="utf-8")


def block(register: str = "tweet") -> str:
    """Shared rules plus one register's section, ready to drop into a prompt.

    Args:
        register: ``"tweet"`` or ``"long-form"``.

    Raises:
        ValueError: If the register is not one of the two.
    """
    heading = {"tweet": "## Tweets", "long-form": "## Long-form"}.get(register)
    if heading is None:
        raise ValueError(f"unknown voice register: {register!r}")
    text = read()
    shared = _section(text, "## Shared rules")
    return f"VOICE\n{shared}\n\n{_section(text, heading)}"


@lru_cache(maxsize=1)
def banned_phrases() -> tuple[str, ...]:
    """Matchable phrases from the banned-tells list, lowercased.

    Quoted patterns with a placeholder ("it's not just X ...") cannot be matched
    and are skipped; a trailing ``?`` or ``...`` is dropped.
    """
    body = _section(read(), "### Banned tells")
    phrases: list[str] = []
    for raw in _QUOTED.findall(body):
        if " X " in raw or " Y" in raw:
            continue
        phrase = raw.rstrip("?. ").lower().replace(chr(0x2019), "'")
        if phrase:
            phrases.append(phrase)
    return tuple(phrases)
