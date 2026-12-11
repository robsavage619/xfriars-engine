"""Flag every number a built page prints that no exported record holds.

A number is *known* when it is a numeric leaf of an exported record (or its percent form),
a date part of a record's date, or an entry in the page's allow file. The allow file maps the
printed text to the reason it is not in a record, such as an outside source or a count of
rows. Anything else is hand-typed or derived in the template and is reported.
"""

from __future__ import annotations

import html
import json
import re
import sys
from datetime import date
from pathlib import Path
from typing import Any

_NUM = re.compile(r"(?<![\w.])[-+]?(?:\d+(?:,\d{3})*(?:\.\d+)?|\.\d+)%?")
_HIDE = re.compile(r"<(script|style|head)\b.*?</\1>", re.S | re.I)
_ARIA = re.compile(r'aria-label="([^"]*)"')
_TAG = re.compile(r"<[^>]+>")


def _norm(token: str) -> float:
    return round(abs(float(token.lstrip("+-").rstrip("%").replace(",", ""))), 6)


def known_numbers(records: list[Any]) -> set[float]:
    """Every numeric leaf, its percent form, and the parts of any ISO date."""
    out: set[float] = set()

    def walk(v: Any) -> None:
        if isinstance(v, bool) or v is None:
            return
        if isinstance(v, (int, float)):
            x = abs(float(v))
            out.add(round(x, 6))
            if x < 1:
                out.update({round(x * 100, 6), round(x * 100, 1), round(x * 100, 0)})
        elif isinstance(v, str):
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
                d = date.fromisoformat(v)
                out.update({float(d.year), float(d.month), float(d.day)})
            else:
                out.update(_norm(m.group(0)) for m in _NUM.finditer(v))
        elif isinstance(v, dict):
            for w in v.values():
                walk(w)
        elif isinstance(v, list):
            for w in v:
                walk(w)

    for r in records:
        walk(r)
    return out


def printed_numbers(page: str) -> list[tuple[str, str]]:
    """(token, context) for each number in the visible text and aria labels."""
    body = _HIDE.sub(" ", page)
    labels = " ".join(_ARIA.findall(body))
    text = html.unescape(_TAG.sub(" ", body) + " " + labels)
    return [
        (m.group(0), text[max(0, m.start() - 28) : m.end() + 28].replace("\n", " "))
        for m in _NUM.finditer(text)
    ]


def audit(page: str, records: list[Any], allow: dict[str, str]) -> list[tuple[str, str]]:
    """Numbers printed on the page that are neither in a record nor allowed, with context."""
    have = known_numbers(records)
    allowed = {_norm(k) for k in allow}
    return [
        (tok, ctx)
        for tok, ctx in printed_numbers(page)
        if _norm(tok) not in have and _norm(tok) not in allowed
    ]


def main(argv: list[str]) -> int:
    """Usage: page_numbers.py PAGE.html RECORD.json [RECORD.json ...] [--allow ALLOW.json]."""
    args = list(argv)
    allow: dict[str, str] = {}
    if "--allow" in args:
        i = args.index("--allow")
        allow = json.loads(Path(args[i + 1]).read_text(encoding="utf-8"))
        del args[i : i + 2]
    page = Path(args[0]).read_text(encoding="utf-8")
    records = [json.loads(Path(p).read_text(encoding="utf-8")) for p in args[1:]]
    bad = audit(page, records, allow)
    for tok, ctx in bad:
        sys.stdout.write(f"UNBOUND {tok!r}: ...{ctx}...\n")
    sys.stdout.write(f"{len(bad)} unbound numbers\n")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
