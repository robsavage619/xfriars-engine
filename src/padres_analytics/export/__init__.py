"""Site exporter: the only door verified records leave the engine through.

The public site reads these JSON files and never computes a number. A record is a
Pydantic model with ``extra="forbid"``, so a field outside the allow-list fails the
export and the build (``python -m padres_analytics.export check <dir>``).
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from padres_analytics.config import likeness_off
from padres_analytics.tweets.alt_text import build_alt_text
from padres_analytics.tweets.verify import check_scope_upgrade, digit_audit

if TYPE_CHECKING:
    import duckdb

_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_EXPORTABLE = ("verified", "approved", "posted")


class ExportError(ValueError):
    """Raised when a record fails a gate or carries a field outside the allow-list."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Card(_Strict):
    """The rendered share card: a PNG beside the record, with alt text built from facts."""

    file: str = Field(pattern=r"^[A-Za-z0-9_.-]+\.png$")
    alt: str = Field(min_length=1)


class SiteRecord(_Strict):
    """The allow-list. Only these fields can leave the engine."""

    record_id: str
    kind: Literal["story"] = "story"
    headline: str
    subject: str | None = None
    caption: str
    framing: str
    claim_scope: str
    coverage_window: str
    sources: list[str] = Field(min_length=1)
    through: date
    facts: dict[str, str | int | float] = {}
    card: Card | None = None


def _fail_fields(exc: ValidationError, where: str) -> ExportError:
    parts = [f"{'.'.join(map(str, e['loc']))} ({e['type']})" for e in exc.errors()]
    return ExportError(f"{where}: {'; '.join(parts)}")


def validate_record(raw: dict[str, Any], where: str = "record") -> SiteRecord:
    """Parse a raw record against the allow-list.

    Raises:
        ExportError: Naming every unknown or invalid field.
    """
    try:
        return SiteRecord.model_validate(raw)
    except ValidationError as exc:
        raise _fail_fields(exc, where) from exc


def gate(record: SiteRecord, facts_json: dict[str, Any]) -> None:
    """Run the digit audit and scope guard on every sentence the record publishes.

    Raises:
        ExportError: On any offending number or scope upgrade.
    """
    texts = [record.headline, record.caption]
    if record.card:
        texts.append(record.card.alt)
    scope = f"{record.framing} {record.claim_scope} {record.coverage_window}"
    for text in texts:
        if offenders := digit_audit(text, facts_json):
            raise ExportError(f"{record.record_id}: digit audit failed on {offenders} in {text!r}")
        if violations := check_scope_upgrade(scope, text):
            raise ExportError(f"{record.record_id}: {'; '.join(violations)}")


def _rerender(facts_json: dict[str, Any], out: Path, render_fn: Callable[..., Path] | None) -> Path:
    if facts_json.get("kind") != "dataset":
        raise ExportError(
            "likeness flag is set and this card kind cannot be re-rendered without it"
        )
    from padres_analytics.detect.candidates import ChartDataset
    from padres_analytics.render.cards import render

    return (render_fn or render)(ChartDataset.model_validate(facts_json), out.parent, out.stem)


def export_story(
    conn: duckdb.DuckDBPyConnection,
    candidate_id: str,
    out_dir: Path,
    *,
    render_fn: Callable[..., Path] | None = None,
) -> Path:
    """Write ``<out_dir>/<candidate_id>.json`` and its card PNG, after every gate passes.

    The card is the one the engine rendered for the draft (renders raise on a failed
    layout check, so a PNG on disk has passed it). Drafts still ``pending`` or
    ``rejected`` are refused. With the likeness flag set the stored card is not reused:
    the dataset is re-rendered without headshots or logos.

    Raises:
        ExportError: Missing candidate, draft or card, or any failed gate.
    """
    cand = conn.execute(
        "SELECT subject, as_of, facts_json, coverage_window, claim_scope"
        " FROM stat_candidates WHERE candidate_id = ?",
        [candidate_id],
    ).fetchone()
    if cand is None:
        raise ExportError(f"candidate {candidate_id!r} not found")
    subject, as_of, facts_raw, coverage_window, claim_scope = cand
    facts_json = json.loads(facts_raw) if isinstance(facts_raw, str) else facts_raw

    marks = ",".join("?" * len(_EXPORTABLE))
    draft = conn.execute(
        f"SELECT text, media_path FROM tweet_drafts WHERE candidate_id = ? AND draft_kind = 'feed'"
        f" AND status IN ({marks}) ORDER BY created_at DESC LIMIT 1",
        [candidate_id, *_EXPORTABLE],
    ).fetchone()
    if draft is None:
        raise ExportError(f"{candidate_id}: no verified, approved or posted feed draft")
    caption, media_path = draft

    src = Path(media_path) if media_path else None
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / f"{candidate_id}.png"
    if likeness_off():
        src = _rerender(facts_json, dest, render_fn)
    if src is None or not src.is_file() or not src.read_bytes()[:8] == _PNG_MAGIC:
        raise ExportError(f"{candidate_id}: no rendered PNG card at {src}")

    flat = facts_json.get("facts", facts_json) if facts_json.get("kind") == "dataset" else {}
    record = validate_record(
        {
            "record_id": candidate_id,
            "headline": facts_json.get("headline") or facts_json.get("title") or "",
            "subject": subject,
            "caption": caption,
            "framing": facts_json.get("framing") or "",
            "claim_scope": claim_scope,
            "coverage_window": coverage_window,
            "sources": [s for s in [facts_json.get("source")] if s],
            "through": as_of,
            "facts": {k: v for k, v in flat.items() if isinstance(v, str | int | float)},
            "card": {"file": dest.name, "alt": build_alt_text(facts_json)},
        }
    )
    gate(record, facts_json)
    if src.resolve() != dest.resolve():
        shutil.copyfile(src, dest)
    path = out_dir / f"{candidate_id}.json"
    path.write_text(record.model_dump_json(indent=2), encoding="utf-8")
    return path


def check_dir(directory: Path) -> int:
    """Validate every record in a directory against the allow-list; the build gate.

    Returns:
        The number of records checked.

    Raises:
        ExportError: On a field outside the allow-list, bad JSON, or a missing card file.
    """
    files = sorted(directory.glob("*.json"))
    for f in files:
        try:
            raw = json.loads(f.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ExportError(f"{f.name}: not valid JSON: {exc}") from exc
        record = validate_record(raw, f.name)
        if record.card and not (directory / record.card.file).is_file():
            raise ExportError(f"{f.name}: card file {record.card.file} missing")
    return len(files)
