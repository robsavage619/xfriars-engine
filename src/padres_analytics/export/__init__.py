"""Site exporter: the only door verified records leave the engine through.

The public site reads these JSON files and never computes a number. A record is a
Pydantic model with ``extra="forbid"``, so a field outside the allow-list fails the
export and the build (``python -m padres_analytics.export check <dir>``).
"""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from padres_analytics.config import likeness_off
from padres_analytics.glossary import GLOSSARY, explain
from padres_analytics.render import review_receipt
from padres_analytics.tweets.alt_text import build_alt_text
from padres_analytics.tweets.claims import check_claims, refusals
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

    file: str = Field(pattern=r"^(og/)?[A-Za-z0-9_.-]+\.png$")
    alt: str = Field(min_length=1)


class Gloss(_Strict):
    """What the stat means, and the league reference value from the glossary."""

    text: str = Field(min_length=1)
    league_average: str | None = None


class Proof(_Strict):
    """The stats-reader depth: sample, comparison population, source and query."""

    sample_size: int | None = None
    control: str | None = None
    source: str = Field(min_length=1)
    query: str | None = None


class SiteRecord(_Strict):
    """The allow-list. Only these fields can leave the engine."""

    record_id: str
    kind: Literal["story"] = "story"
    headline: str
    verdict: str = Field(min_length=1)
    gloss: Gloss | None = None
    proof: Proof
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


def gate(
    record: SiteRecord, facts_json: dict[str, Any], league_source: dict[str, Any] | None = None
) -> None:
    """Run the digit audit, claim check and scope guard on every sentence the record publishes.

    The gloss's league reference is audited against ``league_source``, the values it was
    built from (the engine's league value, season and PA floor, or the glossary anchor),
    since the candidate's facts never hold them.

    Raises:
        ExportError: On any offending number, claim the facts contradict, or scope upgrade.
    """
    if record.gloss and record.gloss.league_average:
        text = record.gloss.league_average
        if offenders := digit_audit(text, league_source or {}):
            raise ExportError(f"{record.record_id}: digit audit failed on {offenders} in {text!r}")
    texts = [record.headline, record.caption, record.verdict]
    if record.gloss:
        texts.append(record.gloss.text)
    if record.proof.control:
        texts.append(record.proof.control)
    if record.card:
        texts.append(record.card.alt)
    scope = f"{record.framing} {record.claim_scope} {record.coverage_window}"
    for text in texts:
        if offenders := digit_audit(text, facts_json):
            raise ExportError(f"{record.record_id}: digit audit failed on {offenders} in {text!r}")
        if violations := check_scope_upgrade(scope, text):
            raise ExportError(f"{record.record_id}: {'; '.join(violations)}")
        if refused := refusals(check_claims(text, facts_json)):
            raise ExportError(f"{record.record_id}: {'; '.join(refused)}")


_SAMPLE_KEYS = ("n", "population_size", "n_padres", "pa", "bip", "bf", "ip")


def _slug(label: str) -> str:
    return re.sub(r"\W+", "_", label.lower().replace("%", "_pct")).strip("_")


# League references drawn from pitchers; every other reference is a hitter cohort.
_PITCHER_REFS = frozenset({"era", "fip"})
_PITCHER_TABLE = re.compile(r"pitcher|pitching")


def build_depths(
    facts_json: dict[str, Any],
    provenance: list[dict[str, Any]],
    headline: str,
    league: dict[str, tuple[str, dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Verdict, gloss and proof for one candidate, lifted from its stored facts.

    Nothing is computed: the verdict restates the hero or framing, the gloss is the
    glossary's definition plus the engine's league reference from ``league`` keyed by slug
    (none when the engine has no value for it; the glossary's typed anchors never print), and the
    proof copies the sample size, population, source and first provenance query.
    ``league_source`` holds the values the league reference was built from, for the gate.
    A reference prints only beside a story from its own side: a candidate whose provenance
    names a pitcher table gets only pitcher references, any other only hitter ones.
    """
    hero = facts_json.get("hero") or {}
    if all(hero.get(k) for k in ("label", "value", "context")):
        verdict = f"{hero['label']} {hero['value']}, {hero['context']}"
    else:
        verdict = facts_json.get("framing") or headline
    inner = facts_json.get("facts")
    flat: dict[str, Any] = inner if isinstance(inner, dict) else {}
    labels = [facts_json.get(k) for k in ("metric", "metric_key", "stat", "stat_key")]
    labels += [hero.get("label")]
    labels += [c.get("label") for c in facts_json.get("columns", []) if c.get("role") == "measure"]
    pitcher = any(
        _PITCHER_TABLE.search(str(p.get("source_table") or p.get("sql") or "")) for p in provenance
    )
    gloss = None
    league_source: dict[str, Any] | None = None
    for label in labels:
        slug = _slug(label) if isinstance(label, str) else ""
        if slug in GLOSSARY and (text := explain(slug)):
            if (slug in _PITCHER_REFS) == pitcher:
                average, league_source = (league or {}).get(slug, (None, None))
            else:
                average, league_source = None, None
            gloss = {"text": text, "league_average": average}
            break
    sample = next(
        (v for k in _SAMPLE_KEYS if isinstance(v := facts_json.get(k, flat.get(k)), int)), None
    )
    first = provenance[0] if provenance else {}
    return {
        "verdict": verdict,
        "gloss": gloss,
        "league_source": league_source,
        "proof": {
            "sample_size": sample,
            "control": facts_json.get("population_label") or None,
            "source": facts_json.get("source") or "",
            "query": first.get("sql") or first.get("source_table"),
        },
    }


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
    card: Path | None = None,
) -> Path:
    """Write ``<out_dir>/<candidate_id>.json`` and its card ``<out_dir>/og/<candidate_id>.png``.

    The gates run first. The ``og/`` path matches the chase record, so one copy of
    ``out_dir`` onto the site (data into ``src/data/stories``, ``og/`` into ``public``) serves both.

    The card is the one the engine rendered for the draft (renders raise on a failed
    layout check, so a PNG on disk has passed it). Drafts still ``pending`` or
    ``rejected`` are refused. With the likeness flag set the stored card is not reused:
    the dataset is re-rendered without headshots or logos.

    Args:
        conn: Open connection.
        candidate_id: The candidate to export.
        out_dir: Directory for the record and ``og/`` card.
        render_fn: Card renderer, for the likeness re-render.
        card: The card PNG to use instead of the draft's stored ``media_path``, which is an
            absolute path on the machine that rendered it.

    Raises:
        ExportError: Missing candidate, draft or card, or any failed gate.
    """
    cand = conn.execute(
        "SELECT subject, as_of, facts_json, coverage_window, claim_scope, provenance_json"
        " FROM stat_candidates WHERE candidate_id = ?",
        [candidate_id],
    ).fetchone()
    if cand is None:
        raise ExportError(f"candidate {candidate_id!r} not found")
    subject, as_of, facts_raw, coverage_window, claim_scope, prov_raw = cand
    provenance = json.loads(prov_raw) if isinstance(prov_raw, str) else (prov_raw or [])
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

    src = card or (Path(media_path) if media_path else None)
    dest = out_dir / "og" / f"{candidate_id}.png"
    dest.parent.mkdir(parents=True, exist_ok=True)
    if likeness_off():
        src = _rerender(facts_json, dest, render_fn)
    if src is None or not src.is_file() or not src.read_bytes()[:8] == _PNG_MAGIC:
        raise ExportError(f"{candidate_id}: no rendered PNG card at {src}")
    try:
        review_receipt.require_ship(src)
    except review_receipt.ReviewError as exc:
        raise ExportError(f"{candidate_id}: {exc}") from exc

    flat = facts_json.get("facts", facts_json) if facts_json.get("kind") == "dataset" else {}
    headline = facts_json.get("headline") or facts_json.get("title") or ""
    from padres_analytics.export.league import league_references

    season = as_of.year if isinstance(as_of, date) else int(str(as_of)[:4])
    depths = build_depths(facts_json, provenance, headline, league_references(conn, season))
    league_source = depths.pop("league_source")
    record = validate_record(
        {
            "record_id": candidate_id,
            "headline": headline,
            **depths,
            "subject": subject,
            "caption": caption,
            "framing": facts_json.get("framing") or "",
            "claim_scope": claim_scope,
            "coverage_window": coverage_window,
            "sources": [s for s in [facts_json.get("source")] if s],
            "through": as_of,
            "facts": {k: v for k, v in flat.items() if isinstance(v, str | int | float)},
            "card": {"file": f"og/{dest.name}", "alt": build_alt_text(facts_json)},
        }
    )
    gate(record, facts_json, league_source)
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
        if f.name == "cutting-room.json":
            from padres_analytics.export.cutting_room import check_cutting_room

            check_cutting_room(raw)
            continue
        if raw.get("kind") == "chase":
            from padres_analytics.export.chase import ChaseStory

            try:
                record = ChaseStory.model_validate(raw)
            except ValidationError as exc:
                raise _fail_fields(exc, f.name) from exc
        else:
            record = validate_record(raw, f.name)
        if record.card and not (directory / record.card.file).is_file():
            raise ExportError(f"{f.name}: card file {record.card.file} missing")
    return len(files)
