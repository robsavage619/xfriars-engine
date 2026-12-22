"""The daily briefing — the engine's heartbeat.

One run that strings the pieces into a routine instead of a kit: grade any
predictions that have come due, discover today's strongest defensible story,
verify every number against source, render the card, draft a caption a casual fan
can follow, log the call as a falsifiable prediction, and queue it on the Board for
a one-tap human approval. Nothing posts — the human gate stays.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from padres_analytics.board import add_card
from padres_analytics.caption import build_caption, caption_audit, first_reply
from padres_analytics.detect.angles import NOISE_TESTED, StoryAngle, _stat_tokens, discover
from padres_analytics.detect.reconcile import ReconcileError, check_coherence, verify_angle
from padres_analytics.ingest.runs import record_run
from padres_analytics.predict import (
    gradable_spec,
    grade_predictions,
    log_predictions,
    scorecard,
)
from padres_analytics.render.story_infographic import card_stem, render_angle
from padres_analytics.storage.coverage import gate_lenses
from padres_analytics.tweets.verify import digit_audit

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    import duckdb

RenderFn = Callable[[StoryAngle, Path, str], Path]


@dataclass(frozen=True)
class Briefing:
    """The result of one daily run — what to show the human."""

    story: StoryAngle | None
    caption: str | None  # the main post (hook + reply-driving question)
    reply: str | None  # the author's first reply (gloss + where the link goes)
    image_path: str | None
    logged: int  # predictions logged this run
    graded: dict[str, int]  # matured predictions resolved this run
    scorecard: dict[str, object]
    warnings: list[str] = field(default_factory=list)  # caption_audit on the post
    notes: list[str] = field(default_factory=list)
    skipped: dict[str, int] = field(default_factory=dict)  # calls not logged, by reason


def _run_hypothesis_cycle(conn: duckdb.DuckDBPyConnection, today: date) -> list[str]:
    """Drain yesterday's queued hypotheses, then stage tomorrow's context pack.

    The proposal step stays agent-mediated — Claude reads the pack in a session
    and enqueues specs — so this runs the two ends the engine owns: scanning
    whatever is queued, and leaving the next pack ready. Without both halves
    running daily the machinery is complete and never fires, which is exactly
    what it did for its first months.

    Failures are reported, never raised: discovery is additive to the briefing,
    and a bad spec must not cost the day its story.
    """
    notes: list[str] = []

    try:
        # Detectors register as an import side-effect, and nothing else on the
        # daily path imports this one — without the import it is simply absent.
        import padres_analytics.detect.hypothesis.detector  # noqa: F401
        from padres_analytics.detect.base import emit, get_detector

        detector = get_detector("hypothesis")
        candidates = detector.run(conn, today)
        if candidates:
            emit(conn, candidates)
            notes.append(f"Hypothesis scan: {len(candidates)} candidate(s) from queued proposals.")
    except Exception as exc:
        logger.warning("daily: hypothesis scan failed: %s", exc)
        notes.append(f"Hypothesis scan failed: {exc}")

    try:
        from padres_analytics.detect.hypothesis.context import build_context_pack

        pack = build_context_pack(conn, today)
        research = pack.get("research", {})
        if research.get("status"):
            notes.append(research["status"])
        notes.extend(research.get("alerts", []))
        if research.get("challenge"):
            notes.append(f"Challenge this week: {research['challenge']['id']}")
        out = Path("inbox") / f"hypothesis_context_{today.isoformat()}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(pack, indent=2, default=str), encoding="utf-8")
        explored = len(pack.get("explored", []) or [])
        notes.append(
            f"Context pack for tomorrow written to {out} "
            f"({explored} explored spec(s) on the ledger)."
        )
    except Exception as exc:
        logger.warning("daily: context pack failed: %s", exc)
        notes.append(f"Context pack failed: {exc}")

    return notes


_MLBAM_ID = re.compile(r"\b(\d{6})\b")


def _readable_subject(
    conn: duckdb.DuckDBPyConnection, subject: str | None, facts: dict[str, Any]
) -> str:
    """Turn an engine subject key into something a human reads.

    Scan and conjunction candidates key on machine strings like
    ``SDP|CONJUNCTION|665487|2026``. Shown raw, the Board's Leads lane reads as
    a database dump, and the lane is the one place a human decides what to work
    on. This resolves the embedded MLBAM id to a player name; it renames, it
    never derives a number.
    """
    if not subject:
        return ""
    if "|" not in subject:
        return subject

    for key in ("player", "player_name", "subject_name"):
        value = facts.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()

    match = _MLBAM_ID.search(subject)
    if match:
        for table, id_col, name_col in (
            ("team_rosters", "player_id", "player_name"),
            ("statcast_batting_expected", "player_id", "player_name"),
            ("player_season_stats", "player_id", "player_name"),
        ):
            try:
                row = conn.execute(
                    f"SELECT {name_col} FROM {table} WHERE {id_col} = ? "
                    f"AND {name_col} IS NOT NULL LIMIT 1",
                    [int(match.group(1))],
                ).fetchone()
            except Exception:  # a table that doesn't exist yet is just another miss
                continue
            if row and row[0]:
                return str(row[0])
    return subject


def _queue_leads(conn: duckdb.DuckDBPyConnection, season: int, today: date) -> list[str]:
    """Put the scout's leads, engine candidates included, on the Board."""
    from padres_analytics.board import add_leads
    from padres_analytics.detect.leads import scout

    try:
        add_leads(conn, [], lane="candidates")  # rows the old per-detector writer left
        n = add_leads(conn, scout(conn, season, as_of=today))
    except Exception as exc:
        logger.warning("daily: leads unavailable: %s", exc)
        return [f"Could not queue leads on the Board: {exc}"]
    return [f"Queued {n} lead(s) on the Board."] if n else []


def _refresh_cutting_room(conn: duckdb.DuckDBPyConnection, site_dir: Path | None) -> list[str]:
    """Rewrite the site's cutting-room data; a failure is reported, never silent or fatal."""
    if site_dir is None:
        return []
    if not site_dir.is_dir():
        return [f"Cutting room not refreshed: {site_dir} does not exist"]
    from padres_analytics.export import ExportError
    from padres_analytics.export.cutting_room import export_cutting_room

    try:
        export_cutting_room(conn, site_dir)
    except ExportError as exc:
        return [f"Cutting room not refreshed: {exc}"]
    return ["Cutting room page data refreshed."]


def _log_calls(
    conn: duckdb.DuckDBPyConnection, angles: list[StoryAngle], season: int, today: date
) -> tuple[int, list[str], dict[str, int]]:
    """Log every verified falsifiable call, not only the story that gets a card."""
    notes: list[str] = []
    skipped: dict[str, int] = {}
    verified: list[StoryAngle] = []
    for angle in angles:
        if gradable_spec(angle.key) is None:
            continue
        try:
            verify_angle(conn, angle)
        except ReconcileError as exc:
            notes.append(f"Prediction not logged ({angle.key}): {exc}")
            skipped["unverified"] = skipped.get("unverified", 0) + 1
            continue
        verified.append(angle)
    if not verified and not skipped:
        skipped["no_luck_angle"] = 1
    logged = log_predictions(conn, verified, season, as_of=today, skipped=skipped)
    if skipped.get("season_over"):
        notes.append(f"Predictions not logged: the {season} season is over.")
    notes.append(f"Logged {logged} new prediction(s).")
    return logged, notes, skipped


def _roster_note(conn: duckdb.DuckDBPyConnection, now: datetime | None = None) -> list[str]:
    """A note when the newest roster snapshot is missing or older than the packet limit."""
    import duckdb

    from padres_analytics.ingest import roster_snapshots
    from padres_analytics.study.bullpen import ROSTER_MAX_AGE_HOURS

    try:
        age = roster_snapshots.age_hours(conn, now)
    except duckdb.Error as exc:
        return [f"Roster snapshots unavailable: {exc}"]
    if age is None:
        return ["Roster snapshot: none captured, so live bullpen packets cannot name pitchers."]
    if age > ROSTER_MAX_AGE_HOURS:
        return [f"Roster snapshot stale: {age:.0f} hours old, limit {ROSTER_MAX_AGE_HOURS}."]
    return []


def run_briefing(
    conn: duckdb.DuckDBPyConnection,
    season: int,
    *,
    as_of: date | None = None,
    out_dir: Path,
    render_fn: RenderFn = render_angle,
    site_dir: Path | None = None,
) -> Briefing:
    """Run the daily routine and return what's ready for approval.

    Leaves one ``daily/briefing`` row in ``ingest_runs``: what was logged, graded
    and queued, or an incomplete row if the routine raised. Without it the
    heartbeat could stop and nothing recorded would show it.
    """
    today = as_of or date.today()
    with record_run(conn, "daily/briefing", note=today.isoformat()) as run:
        briefing = _briefing(
            conn, season, as_of=today, out_dir=out_dir, render_fn=render_fn, site_dir=site_dir
        )
        run["rows_written"] = 1 if briefing.story is not None else 0
        run["coverage_through"] = today
        run["counts"] = {
            "predictions_logged": briefing.logged,
            "predictions_skipped": briefing.skipped,
            "predictions_graded": sum(briefing.graded.values()),
            "story_queued": briefing.story is not None,
            "warnings": len(briefing.warnings),
            "notes": len(briefing.notes),
        }
    return briefing


def _briefing(
    conn: duckdb.DuckDBPyConnection,
    season: int,
    *,
    as_of: date | None = None,
    out_dir: Path,
    render_fn: RenderFn = render_angle,
    site_dir: Path | None = None,
) -> Briefing:
    """Run the daily routine and return what's ready for approval.

    Grading and the scorecard always run. A story is rendered and queued only when
    one clears the gates *and* its numbers verify against source — otherwise the
    briefing reports the quiet day honestly rather than forcing a card.
    """
    today = as_of or date.today()
    notes: list[str] = []

    graded = grade_predictions(conn, as_of=today)
    card = scorecard(conn)

    # Recompute priors before discovery so today's ranking reflects yesterday's
    # verdicts. Cheap (pure SQL) and stateless, so it's safe to run every day.
    try:
        from padres_analytics.learn.run import learn

        learned = learn(conn, today)
        moved = len(learned.informative())
        if moved:
            notes.append(f"Priors updated from {learned.observations} verdict(s); {moved} moved.")
        elif learned.notes:
            notes.append(learned.notes[0])
    except Exception as exc:  # a learning failure must never block the briefing
        logger.warning("daily: learning pass failed: %s", exc)
        notes.append(f"Learning pass failed (ranking unchanged): {exc}")

    try:
        from padres_analytics.learn.lab import monthly

        end = today.replace(day=1) - timedelta(days=1)
        path = Path("inbox") / f"intelligence_{end:%Y-%m}.json"
        if today == date.today() and not path.exists():
            summary = monthly(conn, end)
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix(".tmp")
            temporary.write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
            temporary.replace(path)
            notes.append(f"Research month closed through {end}: {path}")
    except Exception as exc:
        logger.warning("daily: intelligence report failed: %s", exc)
        notes.append(f"Intelligence report failed: {exc}")

    if today == date.today():
        notes.extend(_roster_note(conn))
    notes.extend(_run_hypothesis_cycle(conn, today))
    notes.extend(_queue_leads(conn, season, today))
    notes.extend(_refresh_cutting_room(conn, site_dir))

    angles, refused = gate_lenses(conn, discover(conn, season, as_of=today), season, today)
    notes.extend(refused)
    logged, log_notes, skips = _log_calls(conn, angles, season, today)
    notes.extend(log_notes)
    card = scorecard(conn)  # again, so today's calls count as open
    if not angles:
        notes.append("No story cleared the significance gates today.")
        return Briefing(None, None, None, None, logged, graded, card, [], notes, skips)

    held = [a for a in angles if a.key not in NOISE_TESTED]
    if held:
        names = ", ".join(f"{a.key} ({a.subject})" for a in held)
        notes.append(f"Held, no noise test passed: {names}. 'pad discover' lists them.")
    ready = [a for a in angles if a.key in NOISE_TESTED]
    if not ready:
        return Briefing(None, None, None, None, logged, graded, card, [], notes, skips)

    chosen = ready[0]
    try:
        verify_angle(conn, chosen)
    except ReconcileError as exc:
        notes.append(f"Top story ({chosen.key}) failed source verification: {exc}")
        return Briefing(None, None, None, None, logged, graded, card, [], notes, skips)

    # verify_angle proves each claim against source one at a time; it cannot see
    # two individually-correct claims that contradict each other across
    # aggregation levels. Surfaced rather than blocking: an incoherent pair is a
    # reason for the human to look, and killing the whole briefing over it would
    # trade a visible warning for a silent empty day.
    for complaint in check_coherence(conn, angles, season):
        notes.append(f"Coherence: {complaint}")

    caption = build_caption(chosen)
    # Stats and caveats only: auditing against the angle's own prose would pass anything.
    facts = {
        # Keyed by stat so the audit can bind each number to the claim it states.
        "stats": [{s.key: sorted(_stat_tokens(s))} for s in chosen.stats],
        "caveats": chosen.caveats,
        "supports": chosen.supports,  # the claim kinds the detector's own test licenses
    }
    offenders = digit_audit(caption, facts)
    if offenders:
        notes.append(f"Top story ({chosen.key}) failed the caption digit audit: {offenders}")
        return Briefing(None, None, None, None, logged, graded, card, [], notes, skips)

    image = render_fn(chosen, out_dir, card_stem("daily", chosen, season))
    reply = first_reply(chosen)
    warnings = caption_audit(caption)
    add_card(conn, chosen, str(image), kind="season_story", reconciled=True, caption=caption)
    notes.append(f"Queued {chosen.key} on the Board for approval.")
    return Briefing(
        chosen, caption, reply, str(image), logged, graded, card, warnings, notes, skips
    )
