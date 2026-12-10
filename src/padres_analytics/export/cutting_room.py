"""The cutting room: candidates the engine declined to post, each with a plain reason.

Rejects come from the same scorer ``pad boring`` uses. The reason text is fixed copy
chosen per flag, so it carries no number. The headline is the candidate's own and
passes the digit audit and scope guard like any exported sentence.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import Field

from padres_analytics.detect.interest import score_candidate
from padres_analytics.export import ExportError, _fail_fields, _Strict
from padres_analytics.tweets.verify import check_scope_upgrade, digit_audit

if TYPE_CHECKING:
    import duckdb

FILENAME = "cutting-room.json"
MAX_ITEMS = 50

# First match wins and sets the lead reason. No digits in any sentence.
_REASONS: tuple[tuple[str, str], ...] = (
    (
        "unchanged since last emission",
        "Nothing about it has changed since the engine last flagged it.",
    ),
    (
        "no-denominator",
        "It calls something rare without saying how many players it was measured against.",
    ),
    ("crowded", "Too many players clear the same bar for it to be rare."),
    ("conjunction", "Most of the rarity comes from how many combinations the engine tried."),
    ("within normal drift", "The change sits inside the ordinary swing from week to week."),
    ("gap is only wider", "The gap is no bigger than most players' gaps."),
    ("no stated gap percentile", "It never says how big the gap is next to everyone else's."),
    ("shallow tail", "Being near the top of a list this long is common."),
    ("jargon", "It leans on a stat name most fans never say, with no plain way to put it."),
    ("three clauses", "It has too many conditions to say in one breath."),
    ("headline over", "It takes too many words to say."),
    ("no rarity shape", "The engine had no way to say how rare it is."),
)
_FALLBACK = "A fan would not repeat it or argue about it."


def plain_reasons(flags: list[str]) -> list[str]:
    """Map scorer flags to distinct plain sentences, strongest first, at most two."""
    out: list[str] = []
    for key, sentence in _REASONS:
        if any(key in f for f in flags) and sentence not in out:
            out.append(sentence)
    return (out or [_FALLBACK])[:2]


class CutItem(_Strict):
    """One declined candidate."""

    record_id: str
    headline: str
    subject: str | None = None
    reasons: list[str] = Field(min_length=1)
    coverage_window: str
    claim_scope: str
    through: date


class CuttingRoom(_Strict):
    """The page's data: the declined candidates and how many were held out entirely."""

    through: date
    items: list[CutItem]
    withheld: int = 0


def build_cutting_room(conn: duckdb.DuckDBPyConnection) -> CuttingRoom:
    """Score every new candidate and keep the ones the engine rates boring.

    A reject whose headline fails the digit audit or scope guard, or whose player is
    off the active roster, is left off the page and counted in ``withheld``.

    Raises:
        ExportError: When there are no candidates to take a through date from.
    """
    from padres_analytics.detect.sql import available_roster_ids

    rows = conn.execute(
        "SELECT candidate_id, detector, subject, as_of, facts_json, coverage_window, claim_scope"
        " FROM stat_candidates WHERE status = 'new' ORDER BY as_of, candidate_id"
    ).fetchall()
    if not rows:
        raise ExportError("no candidates on the board")
    active = set(available_roster_ids(conn))
    seen: set[tuple[str, str]] = set()
    scored: list[tuple[float, CutItem]] = []
    withheld = 0
    for cid, detector, subject, as_of, facts_raw, window, scope in rows:
        facts: dict[str, Any] = json.loads(facts_raw) if isinstance(facts_raw, str) else facts_raw
        headline = facts.get("headline") or facts.get("title") or ""
        key = (detector, str(subject) + headline)
        unchanged = key in seen
        seen.add(key)
        interest = score_candidate(detector, facts, unchanged=unchanged)
        if interest.verdict != "boring" or not interest.scored:
            continue
        evidence = {k: v for k, v in facts.items() if k not in ("headline", "title")}
        pid = (facts.get("facts") or {}).get("player_id")
        if (
            not headline
            or digit_audit(headline, evidence)
            or check_scope_upgrade(f"{facts.get('framing') or ''} {scope} {window}", headline)
            or (isinstance(pid, int) and active and pid not in active)
        ):
            withheld += 1
            continue
        scored.append(
            (
                interest.score,
                CutItem(
                    record_id=cid,
                    headline=headline,
                    subject=subject,
                    reasons=plain_reasons(interest.flags),
                    coverage_window=window,
                    claim_scope=scope,
                    through=as_of,
                ),
            )
        )
    scored.sort(key=lambda r: r[0], reverse=True)
    return CuttingRoom(
        through=max(r[3] for r in rows), items=[i for _, i in scored[:MAX_ITEMS]], withheld=withheld
    )


def export_cutting_room(conn: duckdb.DuckDBPyConnection, out_dir: Path) -> Path:
    """Write ``<out_dir>/cutting-room.json``, replacing the last run's page data."""
    page = build_cutting_room(conn)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / FILENAME
    path.write_text(page.model_dump_json(indent=2), encoding="utf-8")
    return path


def check_cutting_room(raw: dict[str, Any], where: str = FILENAME) -> CuttingRoom:
    """Validate the page data against its allow-list.

    Raises:
        ExportError: Naming every unknown or invalid field.
    """
    from pydantic import ValidationError

    try:
        return CuttingRoom.model_validate(raw)
    except ValidationError as exc:
        raise _fail_fields(exc, where) from exc
