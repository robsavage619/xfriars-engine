"""Engine chains the Studio can start as background jobs.

Everything here is engine code — SQL detectors, the registry scanner, the daily
briefing, the scout. No model is called anywhere in a chain: discovery produces
candidates and leads, and a human takes them to Claude through the prompt desk.

Each chain is a worker for :mod:`padres_analytics.app.jobs`, reporting one step
per stage so the UI shows which part of a run failed rather than one opaque
error.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING

import duckdb

from padres_analytics.app.jobs import Worker

if TYPE_CHECKING:
    from padres_analytics.app.jobs import JobReporter
    from padres_analytics.daily import Briefing

logger = logging.getLogger(__name__)


def _today() -> date:
    return datetime.now(UTC).astimezone().date()


def _coverage_preflight(conn: duckdb.DuckDBPyConnection) -> str:
    """Report stale/empty domains before we detect on top of them.

    Stale Statcast has silently blocked stories before: the detectors run
    clean, surface nothing, and nothing says why. Naming the gap up front
    makes an empty discovery run interpretable.
    """
    from padres_analytics.storage import coverage

    reports = coverage.audit(conn)
    degraded = [r for r in reports if r.status != "OK"]
    if not degraded:
        return f"all {len(reports)} domains current"
    worst = ", ".join(f"{r.domain} ({r.status.lower()})" for r in degraded[:4])
    more = f", +{len(degraded) - 4} more" if len(degraded) > 4 else ""
    return f"{len(degraded)}/{len(reports)} domains degraded: {worst}{more}"


def _run_detectors(conn: duckdb.DuckDBPyConnection, ref_date: date) -> str:
    """Run every standing detector. Mirrors ``pad detect run all``."""
    from padres_analytics.detect.inventory import run_standing

    outcomes = run_standing(conn, ref_date)
    note = f"{sum(o.new for o in outcomes)} new candidate(s) from {len(outcomes)} detector(s)"
    failed = [o.name for o in outcomes if o.error is not None]
    blind = [f"{o.name} ({o.status}: {o.reason})" for o in outcomes if o.blind]
    if blind:
        note += f"; could not look: {', '.join(blind)}"
    if failed:  # what did run is already written; the step must still read as failed
        raise RuntimeError(f"{note}; failed: {', '.join(failed)}")
    return note


def refresh_candidates(
    conn: duckdb.DuckDBPyConnection, season: int, ref_date: date, step: Callable[..., object]
) -> None:
    """Detectors then scanner, on fresh data only, before anything reads candidates.

    A claim is dated the day it is emitted, so running on stale data would pass
    last week's figures off as today's.
    """
    from padres_analytics.storage.coverage import require_fresh

    def _fresh(run: Callable[[duckdb.DuckDBPyConnection, date], str]) -> Callable[[], str]:
        def call() -> str:
            require_fresh(conn, season, ref_date)
            return run(conn, ref_date)

        return call

    step("detect", _fresh(_run_detectors))
    step("scan", _fresh(_run_scan))


def _run_scan(conn: duckdb.DuckDBPyConnection, ref_date: date) -> str:
    """Run the registry-driven scanner. Mirrors ``pad scan run``."""
    import padres_analytics.detect.scanner  # noqa: F401 - triggers registration
    from padres_analytics.detect.base import emit, get_detector
    from padres_analytics.detect.registry import load_registry

    reg = load_registry()
    candidates = get_detector("scan").run(conn, ref_date)
    if not candidates:
        return "no candidates surfaced"
    n = emit(conn, candidates[: reg.scan.top_k], detector="scan")
    return f"{len(candidates)} surfaced, {n} new (top {reg.scan.top_k})"


def _run_scout(conn: duckdb.DuckDBPyConnection, season: int, ref_date: date) -> str:
    """Refresh the Leads lane. Mirrors ``pad scout``."""
    from padres_analytics.board import add_leads
    from padres_analytics.detect.leads import scout

    leads = scout(conn, season, as_of=ref_date)
    n = add_leads(conn, leads)
    return f"{n} lead(s) on the board"


def _run_final_cards(conn: duckdb.DuckDBPyConnection, ref_date: date) -> str:
    """Queue the game and start cards for recent finals. Mirrors ``pad daily``."""
    from padres_analytics.final_cards import DAILY_LOOKBACK_DAYS, queue_final_cards

    fc = queue_final_cards(conn, ref_date - timedelta(days=DAILY_LOOKBACK_DAYS))
    if not fc.ok:
        failed = "; ".join(f"{f.kind} {f.game_pk}: {f.reason}" for f in fc.failures)
        raise RuntimeError(f"{fc.summary()} ({failed})")
    return fc.summary()


def discovery_worker(season: int) -> Worker:
    """Build the discovery chain worker for a season.

    The chain: coverage preflight → detectors → registry scan → daily briefing
    (which grades predictions, runs the hypothesis cycle, discovers and verifies
    the day's story, renders it, and queues it on the Board) → scout.
    """

    def worker(reporter: JobReporter) -> None:
        from padres_analytics.config import CARDS_DIR
        from padres_analytics.daily import run_briefing
        from padres_analytics.storage.coverage import require_fresh
        from padres_analytics.storage.db import attach_trades, connect
        from padres_analytics.storage.schemas import initialize

        ref_date = _today()
        with connect(migrate=True) as conn:
            initialize(conn)
            try:
                attach_trades(conn)
            except Exception as exc:
                logger.info("trades DB not attached: %s", exc)

            reporter.step("coverage", lambda: _coverage_preflight(conn))
            refresh_candidates(conn, season, ref_date, reporter.step)

            briefing_note = {"text": ""}

            def _briefing() -> str:
                require_fresh(conn, season, ref_date)
                briefing = run_briefing(conn, season, as_of=ref_date, out_dir=CARDS_DIR)
                if briefing.story is None:
                    briefing_note["text"] = _no_story(briefing)
                    return briefing_note["text"]
                briefing_note["text"] = f"{briefing.story.title} — {briefing.story.headline}"
                return briefing_note["text"]

            briefed = reporter.step("briefing", _briefing)
            reporter.step("final-cards", lambda: _run_final_cards(conn, ref_date))
            if not briefed:
                reporter.step("scout", lambda: _run_scout(conn, season, ref_date))
            reporter.summarize(briefing_note["text"])

    return worker


def _no_story(briefing: Briefing) -> str:
    """Why the briefing queued nothing: found but held is not the same as nothing found."""
    held = [n for n in briefing.notes if n.startswith("Held")]
    return held[0] if held else "No story cleared the significance gates."


def daily_worker(season: int) -> Worker:
    """Build the scheduled daily worker.

    Coverage preflight → detectors → registry scan → briefing (grade, discover,
    verify, render, caption, log, queue leads) → final cards. No model call; nothing
    posts. A stale season fails the briefing step, so the run is recorded as failed.
    """

    def worker(reporter: JobReporter) -> None:
        from padres_analytics.config import CARDS_DIR
        from padres_analytics.daily import run_briefing
        from padres_analytics.storage.coverage import require_fresh
        from padres_analytics.storage.db import attach_trades, connect
        from padres_analytics.storage.schemas import initialize

        ref_date = _today()
        with connect(migrate=True) as conn:
            initialize(conn)
            try:
                attach_trades(conn)
            except Exception as exc:
                logger.info("trades DB not attached: %s", exc)

            reporter.step("coverage", lambda: _coverage_preflight(conn))
            refresh_candidates(conn, season, ref_date, reporter.step)

            def _briefing() -> str:
                require_fresh(conn, season, ref_date)
                briefing = run_briefing(conn, season, as_of=ref_date, out_dir=CARDS_DIR)
                if briefing.story is None:
                    return _no_story(briefing)
                return f"{briefing.story.title} — {briefing.story.headline}"

            if reporter.step("briefing", _briefing):
                reporter.summarize(reporter.last_detail())
            reporter.step("final-cards", lambda: _run_final_cards(conn, ref_date))

    return worker


def events_worker(season: int) -> Worker:
    """Build the event-ingest worker. Mirrors ``pad ingest all-events``.

    One step per group (batted balls, pitches). A player with no rows is named in
    the step detail; a group that wrote nothing at all is a failed step, so a
    silent empty pull cannot read as a success.
    """

    def worker(reporter: JobReporter) -> None:
        from padres_analytics.ingest.statcast_events import ingest_roster_events
        from padres_analytics.storage.db import connect
        from padres_analytics.storage.schemas import initialize

        with connect(migrate=True) as conn:
            initialize(conn)
            summary = ingest_roster_events(conn, season)

        total_rows = 0
        for group, results in summary.items():
            total = sum(results.values())
            total_rows += total
            empty = [name for name, n in results.items() if n == 0]
            detail = f"{total} rows across {len(results)} players"
            if empty:
                detail += f"; no data for {', '.join(empty)}"
            step = reporter.start_step(group)
            reporter.finish_step(step, ok=total > 0, detail=detail)
        reporter.summarize(f"{total_rows} rows written")

    return worker


def sync_worker(season: int, only: frozenset[str] | None = None) -> Worker:
    """Build the data-refresh worker. Mirrors ``pad sync``.

    ``only`` limits the run to those steps; the offseason's daily job passes
    ``MOVES_STEPS`` (roster and transactions).
    """

    def worker(reporter: JobReporter) -> None:
        from padres_analytics.ingest.sync import run_sync
        from padres_analytics.storage.db import connect
        from padres_analytics.storage.schemas import initialize

        with connect(migrate=True) as conn:
            initialize(conn)
            results = run_sync(conn, season, only)

        ok = sum(1 for r in results if r.ok)
        for r in results:
            step = reporter.start_step(r.name)
            reporter.finish_step(step, ok=r.ok, detail=r.detail)
        reporter.summarize(f"{ok}/{len(results)} step(s) ok")

    return worker
