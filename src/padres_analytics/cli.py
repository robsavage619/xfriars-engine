"""pad — Padres analytics CLI."""

from __future__ import annotations

import contextlib
import json
import logging
import sys
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

import typer

from padres_analytics.config import CARDS_DIR, DUCKDB_PATH, SITE_DATA_DIR, configure_logging

app = typer.Typer(
    name="pad",
    help="Padres analytics engine — detect, draft, render, approve, post.",
    no_args_is_help=True,
)
detect_app = typer.Typer(help="Run and list stat candidates.")
draft_app = typer.Typer(help="Manage tweet drafts.")
ingest_app = typer.Typer(help="Ingest data from MLB Stats API and other sources.")
app.add_typer(detect_app, name="detect")
app.add_typer(draft_app, name="draft")
app.add_typer(ingest_app, name="ingest")
scan_app = typer.Typer(help="Generic metric scanner (registry-driven).")
app.add_typer(scan_app, name="scan")
live_app = typer.Typer(help="In-game (live) reads from the MLB GUMBO feed.")
app.add_typer(live_app, name="live")
predictions_app = typer.Typer(help="Self-grading predictions — log, grade, scorecard.")
app.add_typer(predictions_app, name="predictions")
statcast_app = typer.Typer(
    help="League Statcast table: nightly append, tracked-player seed, cutover."
)
app.add_typer(statcast_app, name="statcast")
metrics_app = typer.Typer(help="Engagement metrics — record what posts actually land.")
app.add_typer(metrics_app, name="metrics")
article_app = typer.Typer(help="Long-form deep dives — scaffold, render, list, publish to Medium.")
app.add_typer(article_app, name="article")
hypothesis_app = typer.Typer(help="LLM-driven discovery — context, enqueue, scan, log.")
app.add_typer(hypothesis_app, name="hypothesize")
roster_app = typer.Typer(help="Append-only roster snapshots for live packets.")
lab_app = typer.Typer(help="Research lab inputs: dated rights and cost data.")
app.add_typer(lab_app, name="lab")
review_app = typer.Typer(help="Referee — agentic reasoning review before anything posts.")
app.add_typer(review_app, name="review")
app.add_typer(roster_app, name="roster")
learn_app = typer.Typer(help="Self-learning priors — recompute from editorial decisions.")
app.add_typer(learn_app, name="learn")
study_app = typer.Typer(help="Deep-dive studies — decompose a finding into a frozen dossier.")
app.add_typer(study_app, name="study")
research_app = typer.Typer(help="Private research worker queue, budget and audit.")
review_app = typer.Typer(help="Independent review: assessments, sealed scoring, comparison.")
app.add_typer(research_app, name="research")
app.add_typer(review_app, name="review")

if TYPE_CHECKING:
    from collections.abc import Iterator

    import duckdb

    from padres_analytics.final_cards import FinalCardsResult

logger = logging.getLogger(__name__)

_TZ = ZoneInfo("America/Los_Angeles")

# Exit codes: 0=ok, 1=error, 2=gate-blocked
OK = 0
ERR = 1
GATE = 2


def _la_today() -> date:
    from datetime import datetime

    return datetime.now(_TZ).date()


def _default_season() -> int:
    from padres_analytics.storage.coverage import default_season

    return default_season(_la_today())


def _require_fresh(conn: duckdb.DuckDBPyConnection, season: int) -> None:
    """Exit with the gate code when the data is too old for a present-tense story."""
    from padres_analytics.storage.coverage import StaleDataError, require_fresh

    try:
        require_fresh(conn, season, _la_today())
    except StaleDataError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(GATE) from exc


# Detector modules that self-register on import. Loaded via importlib so the
# side-effect imports can't be stripped by lint autofix.
def _load_detectors() -> None:
    """Import every detector module so its register() side effect runs."""
    from padres_analytics.detect.inventory import load

    load()


# ── pad init ───────────────────────────────────────────────────────────────────


@app.command()
def init() -> None:
    """Create padres.db, initialize schema, and verify hist attachment."""
    configure_logging()
    from padres_analytics.storage.db import (
        TradesDbNotFoundError,
        attach_trades,
        connect,
    )
    from padres_analytics.storage.history import create_views
    from padres_analytics.storage.schemas import initialize

    typer.echo(f"Initializing padres.db at {DUCKDB_PATH} …")
    with connect(migrate=True) as conn:
        initialize(conn)
        create_views(conn, temporary=False)

    typer.echo("Schema initialized.")

    typer.echo("Verifying hist (trades.db) attachment …")
    try:
        with connect() as conn:
            attach_trades(conn)
            result = conn.execute("SELECT COUNT(*) FROM hist.standings").fetchone()
            n = result[0] if result else 0
            typer.echo(f"hist.standings: {n:,} rows — OK")
    except TradesDbNotFoundError as exc:
        typer.echo(f"Warning: {exc}", err=True)
        typer.echo("Set PADRES_TRADES_DB_PATH to enable hist queries.", err=True)

    typer.echo("Done.")


# ── pad detect run ─────────────────────────────────────────────────────────────


@detect_app.command("run")
def detect_run(
    detector: str = typer.Argument("all", help="Detector name or 'all'."),
    as_of: str | None = typer.Option(
        None, "--date", help="Reference date (YYYY-MM-DD). Defaults to today LA time."
    ),
) -> None:
    """Run detector(s) and emit candidates to padres.db."""
    configure_logging()
    _load_detectors()
    from padres_analytics.detect.base import get_detector
    from padres_analytics.detect.inventory import replay_note, run_standing, standing
    from padres_analytics.storage.db import (
        TradesDbNotFoundError,
        attach_trades,
        connect,
    )

    ref_date = date.fromisoformat(as_of) if as_of else _la_today()

    names = standing() if detector == "all" else [detector]
    try:
        for name in names:
            get_detector(name)
    except KeyError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(ERR) from exc

    with connect() as conn:
        try:
            attach_trades(conn)
        except TradesDbNotFoundError as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(ERR) from exc

        if note := replay_note(conn, ref_date):
            typer.echo(f"Warning: {note}", err=True)
        outcomes = run_standing(conn, ref_date, names)

    for o in outcomes:
        status = f"failed: {o.error}" if o.error is not None else f"{o.found} found, {o.new} new"
        if o.error is None and not o.found:
            status = f"{o.status}: {o.reason}"
        typer.echo(f"  {o.name}: {status}", err=o.error is not None)
    typer.echo(f"Total new candidates: {sum(o.new for o in outcomes)}")
    if blind := [o.name for o in outcomes if o.blind]:
        typer.echo(f"Could not look: {', '.join(blind)}", err=True)
    if any(o.error is not None for o in outcomes):
        raise typer.Exit(ERR)


# ── pad detect list ────────────────────────────────────────────────────────────


@detect_app.command("list")
def detect_list(
    status: str = typer.Option("new", "--status", help="Filter by status."),
    output_json: bool = typer.Option(False, "--json", help="Output as JSON."),
) -> None:
    """List stat candidates."""
    configure_logging()
    from padres_analytics.storage.db import connect

    with connect(read_only=True) as conn:
        rows = conn.execute(
            """
            SELECT candidate_id, detector, subject, as_of, payload_kind,
                   novelty_score, status, facts_json, provenance_json
            FROM stat_candidates
            WHERE status = ?
            ORDER BY novelty_score DESC
            """,
            [status],
        ).fetchall()

    if output_json:
        result = [
            {
                "candidate_id": r[0],
                "detector": r[1],
                "subject": r[2],
                "as_of": str(r[3]),
                "payload_kind": r[4],
                "novelty_score": r[5],
                "status": r[6],
                "facts_json": json.loads(r[7]) if isinstance(r[7], str) else r[7],
                "provenance_json": json.loads(r[8]) if isinstance(r[8], str) else r[8],
            }
            for r in rows
        ]
        typer.echo(json.dumps(result, indent=2))
    else:
        if not rows:
            typer.echo(f"No candidates with status={status!r}.")
            return
        for r in rows:
            typer.echo(f"{r[0]}  {r[1]:20s}  score={r[5]:.2f}  {r[4]}  {r[3]}")


# ── pad draft ingest ───────────────────────────────────────────────────────────


@draft_app.command("ingest")
def draft_ingest(
    file: Path = typer.Option(..., "--file", help="Path to inbox JSON draft file."),
) -> None:
    """Validate, digit-audit, render, and verify a skill draft."""
    configure_logging()
    from padres_analytics.render.cards import RenderError
    from padres_analytics.storage.db import (
        TradesDbNotFoundError,
        attach_trades,
        connect,
    )
    from padres_analytics.tweets.draft import DraftIngestError, ingest_draft

    if not file.exists():
        typer.echo(f"Error: file not found: {file}", err=True)
        raise typer.Exit(ERR)

    with connect() as conn:
        try:
            attach_trades(conn)
        except TradesDbNotFoundError as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(ERR) from exc

        try:
            draft_id = ingest_draft(conn, file, CARDS_DIR)
        except DraftIngestError as exc:
            typer.echo(f"Ingest failed: {exc}", err=True)
            raise typer.Exit(GATE) from exc
        except RenderError as exc:
            typer.echo(f"Render failed: {exc}", err=True)
            raise typer.Exit(ERR) from exc

    typer.echo(f"Draft {draft_id} ingested and verified.")
    from padres_analytics.app.results import advisory_gates

    for gate in advisory_gates(json.loads(file.read_text(encoding="utf-8"))):
        if not gate["ok"]:
            typer.echo(f"Warning ({gate['name']}): {gate['detail']}", err=True)
    typer.echo(f"Card: {CARDS_DIR / (draft_id + '.png')!s}")
    typer.echo(f"Run 'pad queue' to review, then 'pad draft approve {draft_id}'.")


# ── pad boring ────────────────────────────────────────────────────────────────


@app.command()
def boring(
    limit: int = typer.Option(12, "--limit", help="Board size."),
    show_all: bool = typer.Option(False, "--all", help="Include the rejects, with reasons."),
) -> None:
    """Rank the candidate board by editorial interest and explain the rejects.

    Scores each candidate from its own stored facts rather than from the
    self-reported components detectors hand to novelty_score, so a detector
    cannot flatter its own ranking.
    """
    configure_logging()
    import json

    from padres_analytics.detect.interest import rank_board, score_candidate
    from padres_analytics.learn.apply import latest_stats
    from padres_analytics.learn.features import _star_ids, candidate_features
    from padres_analytics.learn.priors import combine
    from padres_analytics.storage.db import connect

    with connect(read_only=True) as conn:
        raw = conn.execute(
            """
            SELECT candidate_id, detector, novelty_score, facts_json
            FROM stat_candidates
            WHERE status = 'new'
            ORDER BY as_of
            """
        ).fetchall()
        stats = latest_stats(conn)
        stars = _star_ids(conn) if stats else frozenset()

    if not raw:
        typer.echo("No candidates on the board.")
        return

    rows = []
    novelty = {}
    for cid, detector, nov, facts_json in raw:
        payload = json.loads(facts_json)
        payload["_detector"] = detector
        rows.append((cid, payload))
        novelty[cid] = nov

    def _prior(detector: str, payload: dict) -> float:
        """Learned editorial multiplier for this shape; 1.0 when nothing is known."""
        feats = candidate_features(detector, payload, [], 0.0, stars)
        return combine(stats, feats)

    board = rank_board(rows, limit=limit, prior=_prior if stats else None)
    picked = {cid for cid, _ in board}
    by_id = dict(rows)

    learned = " · learned prior applied" if stats else ""
    typer.echo(f"\n  {len(rows)} candidates → {len(board)} worth a card{learned}\n")
    for cid, interest in board:
        payload = by_id[cid]
        head = (payload.get("headline") or "")[:74]
        typer.echo(f"  {interest.score:.2f} {interest.verdict:6s} {head}")
        typer.echo(
            f"       {payload['_detector']}  ·  was novelty {novelty[cid]:.2f}"
            f"  ·  {interest.surprise_bits:.1f} bits less {interest.search_bits:.1f} search"
        )
        for flag in interest.flags:
            typer.echo(f"       └ {flag}")

    if not show_all:
        typer.echo(f"\n  {len(rows) - len(board)} cut. Run with --all to see why.\n")
        return

    typer.echo(f"\n{'─' * 70}\n  CUT\n")
    cuts = [(cid, score_candidate(p["_detector"], p)) for cid, p in rows if cid not in picked]
    for cid, interest in sorted(cuts, key=lambda r: r[1].score, reverse=True):
        head = (by_id[cid].get("headline") or "")[:74]
        typer.echo(f"  {interest.score:.2f} {interest.verdict:6s} {head}")
        for flag in interest.flags:
            typer.echo(f"       └ {flag}")


# ── pad queue ─────────────────────────────────────────────────────────────────


@app.command()
def queue() -> None:
    """Show pending/verified drafts with card path and char count."""
    configure_logging()
    from padres_analytics.storage.db import connect

    with connect(read_only=True) as conn:
        rows = conn.execute(
            """
            SELECT td.draft_id, td.status, LENGTH(td.text) AS chars,
                   td.text, td.media_path, td.candidate_id
            FROM tweet_drafts td
            WHERE td.status IN ('pending', 'verified')
            ORDER BY td.created_at
            """
        ).fetchall()

    if not rows:
        typer.echo("Queue is empty.")
        return

    for r in rows:
        draft_id, status, chars, text, media_path, _cid = r
        card_ok = "✓" if media_path and Path(media_path).exists() else "✗"
        typer.echo(f"\n{'─' * 60}")
        typer.echo(f"  Draft:    {draft_id}  [{status}]  {chars}/280 chars  card:{card_ok}")
        typer.echo(f"  Card:     {media_path or 'none'}")
        typer.echo(f"  Caption:  {text[:120]}{'…' if len(text) > 120 else ''}")


# ── pad render ────────────────────────────────────────────────────────────────


@app.command()
def render(
    candidate_id: str = typer.Argument(..., help="Candidate to render a card for."),
    card: str | None = typer.Option(
        None, "--card", help="Override dataset card type (e.g. hero, slider)."
    ),
    visual: str = typer.Option("table", "--visual", help="Legacy table visual: table|bars."),
) -> None:
    """Render a candidate's card to the cards dir (debug / fast iteration)."""
    configure_logging()
    from padres_analytics.detect.candidates import ChartDataset, TablePayload
    from padres_analytics.render.cards import RenderError
    from padres_analytics.render.cards import render as render_card
    from padres_analytics.storage.db import connect

    with connect(read_only=True) as conn:
        row = conn.execute(
            "SELECT payload_kind, facts_json FROM stat_candidates WHERE candidate_id = ?",
            [candidate_id],
        ).fetchone()

    if row is None:
        typer.echo(f"Error: candidate {candidate_id!r} not found.", err=True)
        raise typer.Exit(ERR)

    payload_kind, facts_raw = row
    facts = json.loads(facts_raw) if isinstance(facts_raw, str) else facts_raw

    try:
        if payload_kind == "dataset":
            out = render_card(
                ChartDataset.model_validate(facts), CARDS_DIR, candidate_id, card=card
            )
        elif payload_kind == "table":
            out = render_card(
                TablePayload.model_validate(facts), CARDS_DIR, candidate_id, visual=visual
            )
        elif payload_kind == "story":
            from padres_analytics.detect.candidates import StoryCard

            out = render_card(StoryCard.model_validate(facts), CARDS_DIR, candidate_id)
        else:
            typer.echo(f"Error: unsupported payload_kind {payload_kind!r}", err=True)
            raise typer.Exit(ERR)
    except RenderError as exc:
        typer.echo(f"Render failed: {exc}", err=True)
        raise typer.Exit(ERR) from exc

    typer.echo(f"Rendered: {out}")


# ── pad draft show / approve / reject ─────────────────────────────────────────


@draft_app.command("show")
def draft_show(draft_id: str = typer.Argument(...)) -> None:
    """Show full details of a draft."""
    configure_logging()
    from padres_analytics.storage.db import connect

    with connect(read_only=True) as conn:
        cur = conn.execute("SELECT * FROM tweet_drafts WHERE draft_id = ?", [draft_id])
        row = cur.fetchone()
        cols = [d[0] for d in cur.description]

    if row is None:
        typer.echo(f"Draft {draft_id!r} not found.", err=True)
        raise typer.Exit(ERR)

    for col, val in zip(cols, row, strict=True):
        typer.echo(f"  {col:<24} {val}")


@draft_app.command("approve")
def draft_approve(draft_id: str = typer.Argument(...)) -> None:
    """Approve a verified draft for posting."""
    configure_logging()
    from padres_analytics.storage.db import connect
    from padres_analytics.tweets.draft import StateTransitionError, transition

    with connect() as conn:
        try:
            transition(conn, draft_id, "approved")
        except StateTransitionError as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(GATE) from exc

    typer.echo(f"Draft {draft_id} approved. Run 'pad post {draft_id}' to post.")


@draft_app.command("reject")
def draft_reject(draft_id: str = typer.Argument(...)) -> None:
    """Reject a draft (any pre-posted state)."""
    configure_logging()
    from padres_analytics.storage.db import connect
    from padres_analytics.tweets.draft import StateTransitionError, transition

    with connect() as conn:
        try:
            transition(conn, draft_id, "rejected")
        except StateTransitionError as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(GATE) from exc

    typer.echo(f"Draft {draft_id} rejected.")


# ── pad post ──────────────────────────────────────────────────────────────────


@app.command()
def post(
    draft_id: str = typer.Argument(...),
    live: bool = typer.Option(False, "--live", help="Post live via tweepy (Phase 3)."),
) -> None:
    """Post an approved draft. Default is --dry-run; pass --live for real posting."""
    configure_logging()
    from padres_analytics.storage.db import connect
    from padres_analytics.tweets.post import DuplicatePostError, PostError
    from padres_analytics.tweets.post import post as do_post

    out_dir = CARDS_DIR / "out"
    with connect() as conn:
        try:
            post_dir = do_post(conn, draft_id, out_dir, dry_run=not live)
        except DuplicatePostError as exc:
            typer.echo(f"Duplicate: {exc}", err=True)
            raise typer.Exit(GATE) from exc
        except PostError as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(ERR) from exc

    if not live:
        typer.echo(f"[DRY RUN] Output written to: {post_dir}")
    else:
        typer.echo(f"Posted. Output: {post_dir}")


# ── pad ingest leaders ────────────────────────────────────────────────────────


@ingest_app.command("leaders")
def ingest_leaders_cmd(
    season: int = typer.Option(
        0, "--season", help="Season year. Defaults to the latest season started."
    ),
    limit: int = typer.Option(25, "--limit", help="Leaders per stat type (1-100)."),
) -> None:
    """Fetch MLB leaderboards from the Stats API and store in mlb_leaders."""
    configure_logging()
    from padres_analytics.ingest.mlb_api import ingest_leaders
    from padres_analytics.storage.db import connect

    ref_season = season or _default_season()
    typer.echo(f"Ingesting MLB leaders for season {ref_season} (limit={limit}) …")

    with connect() as conn:
        try:
            n = ingest_leaders(conn, ref_season, limit=limit)
        except Exception as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(ERR) from exc

    typer.echo(f"Done. {n} rows written to mlb_leaders.")


# ── pad ingest gamebox ────────────────────────────────────────────────────────


@ingest_app.command("gamebox")
def ingest_gamebox_cmd(
    season: int = typer.Option(
        0, "--season", help="Season year. Defaults to the latest season started."
    ),
) -> None:
    """Fetch the team's final-game scores and upsert them into game_box.

    Persists run differential per game (R/RA, innings, pitcher decisions) — the
    layer Pythagorean/expected-record cards run on.
    """
    configure_logging()
    from padres_analytics.ingest.mlb_api import ingest_gamebox
    from padres_analytics.storage.db import connect
    from padres_analytics.storage.schemas import initialize

    ref_season = season or _default_season()
    typer.echo(f"Ingesting game box scores for season {ref_season} …")

    with connect(migrate=True) as conn:
        initialize(conn)
        try:
            n = ingest_gamebox(conn, ref_season)
        except Exception as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(ERR) from exc

    typer.echo(f"Done. {n} games written to game_box.")


@ingest_app.command("pitching-lines")
def ingest_pitching_lines_cmd(
    season: int = typer.Option(
        0, "--season", help="Season year. Defaults to the latest season started."
    ),
) -> None:
    """Fetch each Padres pitcher's per-game line from the boxscores (needs game_box)."""
    configure_logging()
    from padres_analytics.ingest.pitching_lines import ingest_pitching_lines
    from padres_analytics.storage.db import connect
    from padres_analytics.storage.schemas import initialize

    ref_season = season or _default_season()
    with connect(migrate=True) as conn:
        initialize(conn)
        try:
            n, missed = ingest_pitching_lines(conn, ref_season)
        except Exception as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(ERR) from exc

    typer.echo(f"Done. {n} pitching lines written to player_game_logs.")
    if missed:
        typer.echo(f"No lines for {len(missed)} games: {missed}", err=True)
        raise typer.Exit(ERR)


@ingest_app.command("win-probability")
def ingest_win_probability_cmd(
    season: int = typer.Option(
        0, "--season", help="Season year. Defaults to the latest season started."
    ),
) -> None:
    """Fetch win probability for each stored Padres postseason game (needs statcast_pitches)."""
    configure_logging()
    from padres_analytics.ingest.win_probability import ingest_win_probability
    from padres_analytics.storage.db import connect
    from padres_analytics.storage.schemas import initialize

    ref_season = season or _default_season()
    with connect(migrate=True) as conn:
        initialize(conn)
        try:
            n, missed = ingest_win_probability(conn, ref_season)
        except Exception as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(ERR) from exc

    typer.echo(f"Done. {n} plate appearances written to game_win_probability.")
    if missed:
        typer.echo(f"No win probability for {len(missed)} games: {missed}", err=True)
        raise typer.Exit(ERR)


@ingest_app.command("lineups")
def ingest_lineups_cmd(
    season: int = typer.Option(
        0, "--season", help="Season year. Defaults to the latest season started."
    ),
) -> None:
    """Fetch each Padres game's batting order and starting positions from the boxscores."""
    configure_logging()
    from padres_analytics.ingest.lineups import ingest_lineups
    from padres_analytics.storage.db import connect
    from padres_analytics.storage.schemas import initialize

    ref_season = season or _default_season()
    with connect(migrate=True) as conn:
        initialize(conn)
        try:
            n, missed = ingest_lineups(conn, ref_season)
        except Exception as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(ERR) from exc

    typer.echo(f"Done. {n} lineup rows written to player_game_logs.")
    if missed:
        typer.echo(f"No lineup for {len(missed)} games: {missed}", err=True)
        raise typer.Exit(ERR)


@ingest_app.command("transactions")
def ingest_transactions_cmd(
    since: str = typer.Option("", "--since", help="First date, YYYY-MM-DD. Defaults to Jan 1."),
) -> None:
    """Fetch Padres transactions into mlb_transactions, one row per move."""
    configure_logging()
    from padres_analytics.ingest.mlb_api import ingest_transactions
    from padres_analytics.storage.db import connect
    from padres_analytics.storage.schemas import initialize

    start = date.fromisoformat(since) if since else date(_default_season(), 1, 1)
    with connect(migrate=True) as conn:
        initialize(conn)
        try:
            n = ingest_transactions(conn, start, _la_today())
        except Exception as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(ERR) from exc

    typer.echo(f"Done. {n} transactions since {start}.")


@ingest_app.command("schedule")
def ingest_schedule_cmd(
    season: int = typer.Option(
        0, "--season", help="Season year. Defaults to the latest season started."
    ),
) -> None:
    """Fetch every league game's venue and score into game_schedule.

    League-wide on purpose: a park factor is measured against the league's own
    run environment, so a Padres-only pull cannot produce one. This is the
    ingest that retires the "not park-adjusted" caveat.
    """
    configure_logging()
    from padres_analytics.ingest.mlb_api import ingest_schedule
    from padres_analytics.storage.db import connect
    from padres_analytics.storage.schemas import initialize

    ref_season = season or _default_season()
    typer.echo(f"Ingesting league schedule + venues for season {ref_season} …")

    with connect(migrate=True) as conn:
        initialize(conn)
        try:
            n = ingest_schedule(conn, ref_season)
        except Exception as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(ERR) from exc

    typer.echo(f"Done. {n} games written to game_schedule.")


@ingest_app.command("park-factors")
def park_factors_cmd(
    season: int = typer.Option(
        0, "--season", help="Season year. Defaults to the latest season started."
    ),
) -> None:
    """Show each park's run environment, shrunk toward neutral."""
    configure_logging()
    from padres_analytics.detect.park import compute_park_factors
    from padres_analytics.storage.db import connect

    ref_season = season or _default_season()
    with connect(read_only=True) as conn:
        factors = compute_park_factors(conn, ref_season)

    if not factors:
        typer.echo(
            f"No park factors for {ref_season}. game_schedule holds no scored games — "
            f"run `pad ingest schedule --season {ref_season}` first."
        )
        raise typer.Exit(OK)

    typer.echo(f"Park factors, {ref_season} (shrunk; applied = halved for a season line)\n")
    for pf in sorted(factors.values(), key=lambda f: f.factor, reverse=True):
        typer.echo(
            f"  {pf.venue_name[:26]:28s} raw={pf.raw:.3f}  shrunk={pf.factor:.3f}  "
            f"applied={pf.applied:.3f}  ({pf.home_games}H/{pf.road_games}R, "
            f"{pf.home_rpg:.2f} vs {pf.road_rpg:.2f} R/G)"
        )


# ── pad ingest statcast ───────────────────────────────────────────────────────


@ingest_app.command("statcast")
def ingest_statcast_cmd(
    season: int = typer.Option(
        0, "--season", help="Season year. Defaults to the latest season started."
    ),
) -> None:
    """Fetch Statcast data from Baseball Savant and store in padres.db.

    Refreshes four tables: statcast_batter_percentile_ranks,
    statcast_batting_expected, statcast_sprint_speed,
    statcast_batter_exitvelo_barrels.
    """
    configure_logging()
    from padres_analytics.ingest.statcast import ingest_statcast
    from padres_analytics.storage.db import connect
    from padres_analytics.storage.schemas import initialize

    ref_season = season or _default_season()
    typer.echo(f"Ingesting Statcast data for season {ref_season} from Baseball Savant …")

    with connect(migrate=True) as conn:
        initialize(conn)
        try:
            results = ingest_statcast(conn, ref_season)
        except RuntimeError as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(ERR) from exc

    for table, n in results.items():
        typer.echo(f"  {table}: {n} rows")
    typer.echo(f"Done. Season {ref_season} Statcast data refreshed.")


@ingest_app.command("batted-balls")
def ingest_batted_balls_cmd(
    player: int = typer.Option(..., "--player", help="MLBAM batter id."),
    season: int = typer.Option(
        0, "--season", help="Season year. Defaults to the latest season started."
    ),
) -> None:
    """Fetch one hitter's event-level batted balls (hc_x/hc_y) for spray charts."""
    configure_logging()
    from padres_analytics.ingest.statcast_events import ingest_batted_balls
    from padres_analytics.storage.db import connect
    from padres_analytics.storage.schemas import initialize

    ref_season = season or _default_season()
    typer.echo(f"Ingesting batted balls for player {player}, season {ref_season} …")

    with connect(migrate=True) as conn:
        initialize(conn)
        try:
            n = ingest_batted_balls(conn, ref_season, player)
        except Exception as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(ERR) from exc

    typer.echo(f"Done. {n} batted balls written to statcast_batted_balls.")


@ingest_app.command("batter-pitches")
def ingest_batter_pitches_cmd(
    player: int = typer.Option(..., "--player", help="MLBAM batter id."),
    season: int = typer.Option(
        0, "--season", help="Season year. Defaults to the latest season started."
    ),
) -> None:
    """Fetch every pitch a hitter faced (run value, attack zone, bat tracking)."""
    configure_logging()
    from padres_analytics.ingest.statcast_events import ingest_batter_pitches
    from padres_analytics.storage.db import connect
    from padres_analytics.storage.schemas import initialize

    ref_season = season or _default_season()
    typer.echo(f"Ingesting faced pitches for batter {player}, season {ref_season} …")

    with connect(migrate=True) as conn:
        initialize(conn)
        try:
            n = ingest_batter_pitches(conn, ref_season, player)
        except Exception as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(ERR) from exc

    typer.echo(f"Done. {n} pitches written to statcast_batter_pitches.")


@ingest_app.command("pitches")
def ingest_pitches_cmd(
    player: int = typer.Option(..., "--player", help="MLBAM pitcher id."),
    season: int = typer.Option(
        0, "--season", help="Season year. Defaults to the latest season started."
    ),
) -> None:
    """Fetch one pitcher's event-level pitches (movement/location) for arsenal cards."""
    configure_logging()
    from padres_analytics.ingest.statcast_events import ingest_pitches
    from padres_analytics.storage.db import connect
    from padres_analytics.storage.schemas import initialize

    ref_season = season or _default_season()
    typer.echo(f"Ingesting pitches for pitcher {player}, season {ref_season} …")

    with connect(migrate=True) as conn:
        initialize(conn)
        try:
            n = ingest_pitches(conn, ref_season, player)
        except Exception as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(ERR) from exc

    typer.echo(f"Done. {n} pitches written to statcast_pitches.")


@ingest_app.command("all-events")
def ingest_all_events_cmd(
    season: int = typer.Option(
        0, "--season", help="Season year. Defaults to the latest season started."
    ),
) -> None:
    """Ingest event-level data for the whole active roster (batted balls + pitches)."""
    configure_logging()
    from padres_analytics.ingest.statcast_events import ingest_roster_events
    from padres_analytics.storage.db import connect
    from padres_analytics.storage.schemas import initialize

    ref_season = season or _default_season()
    typer.echo(f"Ingesting roster-wide events for season {ref_season} …")

    with connect(migrate=True) as conn:
        initialize(conn)
        try:
            summary = ingest_roster_events(conn, ref_season)
        except Exception as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(ERR) from exc

    for group, results in summary.items():
        total = sum(results.values())
        empty = [name for name, n in results.items() if n == 0]
        typer.echo(f"{group}: {total} rows across {len(results)} players.")
        if empty:
            typer.echo(f"  no data for: {', '.join(empty)}")


@statcast_app.command("append")
def statcast_append_cmd(
    start: str = typer.Option(
        "", "--start", help="First day (YYYY-MM-DD). Default: last stored - 3."
    ),
    end: str = typer.Option("", "--end", help="Last day (YYYY-MM-DD). Default: yesterday."),
) -> None:
    """Append the newest league Statcast pitches. Idempotent; safe to run every night."""
    configure_logging()
    from padres_analytics.ingest.league_append import run_append
    from padres_analytics.storage.db import connect
    from padres_analytics.storage.schemas import initialize

    last = date.fromisoformat(end) if end else _la_today() - timedelta(days=1)
    with connect(migrate=True) as conn:
        initialize(conn)
        try:
            result = run_append(conn, date.fromisoformat(start) if start else None, last)
        except (RuntimeError, ValueError) as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(ERR) from exc
    typer.echo(f"wrote {result.rows} rows over {len(result.days)} day(s)")
    if result.empty:
        typer.echo(f"empty, left untouched: {', '.join(result.empty)}")


@statcast_app.command("seed")
def statcast_seed_cmd() -> None:
    """One-time: fill statcast_tracked_players from the three per-player tables."""
    configure_logging()
    from padres_analytics.storage.db import connect
    from padres_analytics.storage.schemas import initialize
    from padres_analytics.storage.tracked import CutoverRefusedError, seed_tracked

    with connect(migrate=True) as conn:
        initialize(conn)
        try:
            added = seed_tracked(conn)
        except CutoverRefusedError as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(ERR) from exc
    for table, n in added.items():
        typer.echo(f"{table}: {n} player-seasons added")


@statcast_app.command("check")
def statcast_check_cmd() -> None:
    """Run C9 (view vs table) and C10 (game logs) and print the verdicts."""
    configure_logging()
    from padres_analytics.storage.db import attach_trades, connect
    from padres_analytics.storage.history import c9_revisions, create_views, run_checks

    with connect() as conn:
        attach_trades(conn)
        create_views(conn, temporary=True)
        results = run_checks(conn, ("C9", "C10"))
        revisions = c9_revisions(conn)
    for table, col, season, n, total in revisions:
        typer.echo(f"C9 revised (reported, not blocking): {table}.{col} {season}: {n} of {total}")
    bad = 0
    for r in results:
        typer.echo(f"{r.name}: {r.status} ({r.failing} failing) {r.detail}")
        for row in r.sample[:5]:
            typer.echo(f"    {row}")
        bad += r.status != "pass"
    raise typer.Exit(1 if bad else 0)


@statcast_app.command("cutover")
def statcast_cutover_cmd() -> None:
    """Replace the per-player tables with views, only if C9 and C10 pass. Keeps the old tables."""
    configure_logging()
    from padres_analytics.storage.db import attach_trades, connect
    from padres_analytics.storage.schemas import initialize
    from padres_analytics.storage.tracked import CutoverRefusedError, cutover

    with connect(migrate=True) as conn:
        initialize(conn)
        attach_trades(conn)
        try:
            done = cutover(conn)
        except CutoverRefusedError as exc:
            typer.echo(f"Refused: {exc}", err=True)
            raise typer.Exit(ERR) from exc
    typer.echo(f"views now: {', '.join(done)}; old tables kept as <name>_retired")


@metrics_app.command("record")
def metrics_record_cmd(
    tweet_id: str = typer.Option(..., "--tweet-id", help="The posted tweet's id."),
    angle_key: str = typer.Option(..., "--angle-key", help="Story angle key (e.g. pitcher_luck)."),
    subject: str = typer.Option("", "--subject", help="Story subject (player/team)."),
    impressions: int = typer.Option(0, "--impressions"),
    likes: int = typer.Option(0, "--likes"),
    reposts: int = typer.Option(0, "--reposts"),
    replies: int = typer.Option(0, "--replies"),
    bookmarks: int = typer.Option(0, "--bookmarks"),
    follows: int = typer.Option(0, "--follows", help="Follows attributed to this post."),
) -> None:
    """Record a posted tweet's engagement, tagged with the story angle it came from."""
    configure_logging()
    from padres_analytics.engagement import record_metrics
    from padres_analytics.storage.db import connect
    from padres_analytics.storage.schemas import initialize

    with connect(migrate=True) as conn:
        initialize(conn)
        record_metrics(
            conn,
            tweet_id,
            angle_key=angle_key,
            subject=subject,
            impressions=impressions,
            likes=likes,
            reposts=reposts,
            replies=replies,
            bookmarks=bookmarks,
            follows=follows,
        )
    typer.echo(f"Recorded metrics for {tweet_id} [{angle_key}]. The board will learn from it.")


@predictions_app.command("log")
def predictions_log_cmd(
    season: int = typer.Option(
        0, "--season", help="Season year. Defaults to the latest season started."
    ),
    horizon: int = typer.Option(30, "--horizon", help="Days until a call comes due."),
) -> None:
    """Log today's falsifiable luck calls as open, dated predictions."""
    configure_logging()
    from padres_analytics.detect.angles import discover
    from padres_analytics.predict import log_predictions
    from padres_analytics.storage.coverage import gate_lenses
    from padres_analytics.storage.db import connect

    ref_season = season or _default_season()
    with connect() as conn:
        _require_fresh(conn, ref_season)
        angles = discover(conn, ref_season, as_of=_la_today())
        angles, refused = gate_lenses(conn, angles, ref_season, _la_today())
        for note in refused:
            typer.echo(note, err=True)
        skipped: dict[str, int] = {}
        n = log_predictions(
            conn, angles, ref_season, as_of=_la_today(), horizon_days=horizon, skipped=skipped
        )
    typer.echo(f"Logged {n} prediction(s), due in {horizon} days.")
    if skipped:
        typer.echo(f"Not logged: {', '.join(f'{k} x{v}' for k, v in sorted(skipped.items()))}.")


@predictions_app.command("grade")
def predictions_grade_cmd() -> None:
    """Grade every open prediction that has come due by re-measuring its metric."""
    configure_logging()
    from padres_analytics.predict import grade_predictions
    from padres_analytics.storage.db import connect

    with connect() as conn:
        tally = grade_predictions(conn, as_of=_la_today())
    typer.echo(
        f"Graded: {tally['correct']} correct, {tally['incorrect']} incorrect, "
        f"{tally['push']} push, {tally['ungradeable']} ungradeable."
    )


@predictions_app.command("scorecard")
def predictions_scorecard_cmd() -> None:
    """Print the public batting average on the engine's own calls."""
    configure_logging()
    from padres_analytics.predict import scorecard
    from padres_analytics.storage.db import connect

    with connect(read_only=True) as conn:
        s = scorecard(conn)
    accuracy = s["accuracy"]
    acc = f"{accuracy:.1%}" if isinstance(accuracy, float) else "—"
    typer.echo(
        f"Record: {s['correct']}-{s['incorrect']} ({acc}) · "
        f"{s['push']} push · {s['open']} open · {s['graded']} graded."
    )
    typer.echo(
        f"Open past due: {s['overdue']} · graded over a week late: {s['late']} · "
        f"regraded on a corrected source: {s['corrected']}"
    )

    brier, skill = s["brier"], s["skill"]
    if isinstance(brier, float):
        naive = s["brier_naive"]
        line = f"Brier: {brier:.4f} (naive {naive:.4f})" if isinstance(naive, float) else ""
        if isinstance(skill, float):
            # Skill <= 0 means the stated confidences carry no information: the
            # account would score the same quoting one number on every call.
            verdict = "no skill over naive" if skill <= 0 else f"{skill:+.1%} skill"
            line = f"{line} · {verdict}"
        typer.echo(line)

    calibration = s["calibration"]
    if isinstance(calibration, list) and calibration:
        typer.echo("Calibration — when we said X, it happened Y:")
        for row in calibration:
            stated, actual = float(row["stated"]), float(row["actual"])
            drift = actual - stated
            flag = "" if abs(drift) <= 0.10 else ("  ← overconfident" if drift < 0 else "  ← timid")
            typer.echo(
                f"  {row['band']:>8}  said {stated:.0%}  happened {actual:.0%}  "
                f"(n={row['n']}){flag}"
            )


@ingest_app.command("league-windows")
def ingest_league_windows_cmd(
    season: int = typer.Option(
        0, "--season", help="Season year. Defaults to the latest season started."
    ),
    days: int = typer.Option(25, "--days", help="Length of each calendar window in days."),
) -> None:
    """Ingest the non-team league cohort for two calendar windows (league-control control)."""
    configure_logging()
    from padres_analytics.ingest.mlb_api import ingest_league_windows
    from padres_analytics.ingest.sync import _last_game
    from padres_analytics.storage.db import connect
    from padres_analytics.storage.schemas import initialize

    ref_season = season or _default_season()

    with connect(migrate=True) as conn:
        initialize(conn)
        try:
            # Anchored to the last game: windows ending "today" are empty all winter.
            as_of = _last_game(conn, ref_season)
            typer.echo(f"Ingesting league windows ({days}d) ending {as_of}, season {ref_season} …")
            n = ingest_league_windows(conn, ref_season, as_of, days)
        except Exception as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(ERR) from exc

    if not n:
        typer.echo("Error: no league-hitter window rows returned.", err=True)
        raise typer.Exit(ERR)
    typer.echo(f"Done. {n} league-hitter window rows written to league_window_batting.")


@app.command("start-card")
def start_card(
    game_pk: int = typer.Option(0, "--game-pk", help="MLB game id."),
    pitcher_id: int = typer.Option(0, "--pitcher-id", help="MLB pitcher id."),
    out: Path | None = typer.Option(None, "--out", help="Output PNG path (single start)."),
    all_2026: bool = typer.Option(
        False, "--all-2026", help="Render every 2026 Padres start (gamesStarted == 1)."
    ),
) -> None:
    """Render a start card (pitcher line + pitch mix) to the cards dir."""
    configure_logging()
    from padres_analytics.config import PADRES_TEAM_ID
    from padres_analytics.detect.start_card import build_start_facts
    from padres_analytics.render.cards import RenderError
    from padres_analytics.render.start_card import render_start_card
    from padres_analytics.storage.db import connect

    if all_2026:
        if game_pk or pitcher_id or out:
            typer.echo("Error: --all-2026 excludes --game-pk/--pitcher-id/--out.", err=True)
            raise typer.Exit(ERR)
    elif not (game_pk and pitcher_id):
        typer.echo("Error: give --game-pk and --pitcher-id, or --all-2026.", err=True)
        raise typer.Exit(ERR)

    with connect(read_only=True) as conn:
        if all_2026:
            starts = conn.execute(
                "SELECT game_pk, player_id FROM player_game_logs "
                "WHERE group_type = 'pitching' AND team_id = ? "
                "AND EXTRACT(YEAR FROM game_date) = 2026 "
                "AND CAST(json_extract(stats_json, '$.gamesStarted') AS INTEGER) = 1 "
                "ORDER BY game_date, game_pk",
                [PADRES_TEAM_ID],
            ).fetchall()
        else:
            starts = [(game_pk, pitcher_id)]

        failures: list[str] = []
        for gpk, pid in starts:
            target = out if out and not all_2026 else CARDS_DIR / f"start_{gpk}_{pid}.png"
            try:
                path = render_start_card(build_start_facts(conn, gpk, pid), target)
            except (ValueError, RenderError) as exc:
                failures.append(f"game {gpk} pitcher {pid}: {exc}")
                typer.echo(f"Error: game {gpk} pitcher {pid}: {exc}", err=True)
                continue
            typer.echo(f"Rendered start card → {path}")

    if failures:
        typer.echo(f"{len(failures)} of {len(starts)} start(s) failed.", err=True)
        raise typer.Exit(ERR)
    if all_2026 and not starts:
        typer.echo("No 2026 Padres starts found in player_game_logs.", err=True)
        raise typer.Exit(ERR)


@app.command()
def spray(
    player: int = typer.Option(..., "--player", help="MLBAM batter id."),
    season: int = typer.Option(
        0, "--season", help="Season year. Defaults to the latest season started."
    ),
    vs_hand: str = typer.Option("", "--vs", help="Filter pitcher hand: R or L (blank = all)."),
) -> None:
    """Render a spray-chart card from stored batted balls to the cards dir."""
    configure_logging()
    from padres_analytics.detect.spatial import build_spray
    from padres_analytics.render.cards import RenderError
    from padres_analytics.render.cards import render as render_card
    from padres_analytics.storage.db import connect

    ref_season = season or _default_season()
    hand = vs_hand.upper() or None

    with connect(read_only=True) as conn:
        dataset = build_spray(conn, player, ref_season, vs_hand=hand)

    if dataset is None:
        typer.echo(
            f"No plottable batted balls for player {player}, season {ref_season}. "
            f"Run 'pad ingest batted-balls --player {player} --season {ref_season}' first.",
            err=True,
        )
        raise typer.Exit(ERR)

    cid = f"spray_{player}_{ref_season}" + (f"_{hand}" if hand else "")
    try:
        out = render_card(dataset, CARDS_DIR, cid)
    except RenderError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(ERR) from exc

    typer.echo(f"Rendered {dataset.n}-BBE spray → {out}")


@app.command()
def hotcold(
    player: int = typer.Option(..., "--player", help="MLBAM batter id."),
    season: int = typer.Option(
        0, "--season", help="Season year. Defaults to the latest season started."
    ),
) -> None:
    """Render a hot/cold zone card (xwOBA on contact by zone) from stored batted balls."""
    configure_logging()
    from padres_analytics.detect.spatial import build_hot_cold
    from padres_analytics.render.cards import RenderError
    from padres_analytics.render.cards import render as render_card
    from padres_analytics.storage.db import connect

    ref_season = season or _default_season()
    with connect(read_only=True) as conn:
        dataset = build_hot_cold(conn, player, ref_season)

    if dataset is None:
        typer.echo(
            f"No in-zone contact with location for player {player}, season {ref_season}. "
            f"Re-run 'pad ingest batted-balls --player {player} --season {ref_season}' "
            f"(plate_x/plate_z needed).",
            err=True,
        )
        raise typer.Exit(ERR)

    try:
        out = render_card(dataset, CARDS_DIR, f"hotcold_{player}_{ref_season}")
    except RenderError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(ERR) from exc

    typer.echo(f"Rendered {dataset.n}-BBE hot/cold → {out}")


@app.command()
def rolling(
    player: int = typer.Option(..., "--player", help="MLBAM batter id."),
    season: int = typer.Option(
        0, "--season", help="Season year. Defaults to the latest season started."
    ),
) -> None:
    """Render a rolling-xwOBA (form) card from stored batted balls."""
    configure_logging()
    from padres_analytics.detect.spatial import build_rolling
    from padres_analytics.render.cards import RenderError
    from padres_analytics.render.cards import render as render_card
    from padres_analytics.storage.db import connect

    ref_season = season or _default_season()
    with connect(read_only=True) as conn:
        dataset = build_rolling(conn, player, ref_season)

    if dataset is None:
        typer.echo(
            f"Too few batted balls for a rolling trend for player {player}, season {ref_season}.",
            err=True,
        )
        raise typer.Exit(ERR)

    try:
        out = render_card(dataset, CARDS_DIR, f"rolling_{player}_{ref_season}")
    except RenderError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(ERR) from exc

    typer.echo(f"Rendered {dataset.n}-BBE rolling xwOBA → {out}")


@app.command()
def swingtake(
    player: int = typer.Option(..., "--player", help="MLBAM batter id."),
    season: int = typer.Option(
        0, "--season", help="Season year. Defaults to the latest season started."
    ),
) -> None:
    """Render a swing/take run-value card from stored faced pitches."""
    configure_logging()
    from padres_analytics.detect.spatial import build_swing_take
    from padres_analytics.render.cards import RenderError
    from padres_analytics.render.cards import render as render_card
    from padres_analytics.storage.db import connect

    ref_season = season or _default_season()
    with connect(read_only=True) as conn:
        dataset = build_swing_take(conn, player, ref_season)

    if dataset is None:
        typer.echo(
            f"No faced pitches with run value for player {player}, season {ref_season}. "
            f"Run 'pad ingest batter-pitches --player {player} --season {ref_season}' first.",
            err=True,
        )
        raise typer.Exit(ERR)

    try:
        out = render_card(dataset, CARDS_DIR, f"swingtake_{player}_{ref_season}")
    except RenderError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(ERR) from exc

    rv = (dataset.hero or {}).get("value", "")
    typer.echo(f"Rendered swing/take ({rv} RV) → {out}")


@app.command()
def batspeed(
    player: int = typer.Option(..., "--player", help="MLBAM batter id."),
    season: int = typer.Option(
        0, "--season", help="Season year. Defaults to the latest season started."
    ),
) -> None:
    """Render a bat-speed (bat-tracking) distribution card from stored faced pitches."""
    configure_logging()
    from padres_analytics.detect.spatial import build_bat_speed
    from padres_analytics.render.cards import RenderError
    from padres_analytics.render.cards import render as render_card
    from padres_analytics.storage.db import connect

    ref_season = season or _default_season()
    with connect(read_only=True) as conn:
        dataset = build_bat_speed(conn, player, ref_season)

    if dataset is None:
        typer.echo(
            f"No tracked swings for player {player}, season {ref_season}. "
            f"Run 'pad ingest batter-pitches --player {player} --season {ref_season}' first.",
            err=True,
        )
        raise typer.Exit(ERR)

    try:
        out = render_card(dataset, CARDS_DIR, f"batspeed_{player}_{ref_season}")
    except RenderError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(ERR) from exc

    typer.echo(f"Rendered {dataset.n}-swing bat speed → {out}")


@app.command("spatial-card")
def spatial_card_cmd(
    card: str = typer.Option(..., "--card", help="Spatial card name, e.g. spray, arsenal, zone."),
    player: int = typer.Option(..., "--player", help="MLBAM player id."),
    season: int = typer.Option(
        0, "--season", help="Season year. Defaults to the latest season started."
    ),
) -> None:
    """Emit a spatial card as a stat candidate so the draft pipeline can post it."""
    configure_logging()
    from padres_analytics.detect.base import emit
    from padres_analytics.detect.spatial import SPATIAL_BUILDERS, emit_spatial_candidate
    from padres_analytics.storage.db import connect

    if card not in SPATIAL_BUILDERS:
        typer.echo(
            f"Unknown card {card!r}. Available: {', '.join(sorted(SPATIAL_BUILDERS))}", err=True
        )
        raise typer.Exit(ERR)

    ref_season = season or _default_season()
    with connect() as conn:
        candidate = emit_spatial_candidate(conn, card, player, ref_season)
        if candidate is None:
            typer.echo(
                f"Insufficient data to build a {card!r} card for player {player}, "
                f"season {ref_season}. Ingest the source events first.",
                err=True,
            )
            raise typer.Exit(ERR)
        n = emit(conn, [candidate])

    if n:
        typer.echo(f"Emitted candidate {candidate.candidate_id} ({card}).")
        typer.echo(
            "Draft it: write a TweetDraft referencing that candidate_id, then 'pad draft ingest'."
        )
    else:
        typer.echo(f"Candidate {candidate.candidate_id} already exists (skipped).")


@app.command("spatial-suggest")
def spatial_suggest_cmd(
    status: str = typer.Option("new", "--status", help="Candidate status to scan."),
) -> None:
    """Emit companion spatial cards for detected stats that map to a visual."""
    configure_logging()
    from padres_analytics.detect.base import emit
    from padres_analytics.detect.spatial_map import spatial_companion
    from padres_analytics.storage.db import connect

    emitted = 0
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT candidate_id, detector, as_of, facts_json
            FROM stat_candidates
            WHERE status = ? AND payload_kind != 'spatial'
            """,
            [status],
        ).fetchall()
        for _cid, detector, as_of, facts_raw in rows:
            facts = json.loads(facts_raw) if isinstance(facts_raw, str) else facts_raw
            companion = spatial_companion(conn, detector, facts, as_of)
            if companion is None:
                continue
            if emit(conn, [companion]):
                emitted += 1
                typer.echo(f"  {detector} → {companion.detector} ({companion.candidate_id})")

    typer.echo(f"Emitted {emitted} companion spatial card(s).")


@app.command()
def story(
    kind: str = typer.Option("funk", "--kind", help="Story type. Currently: funk."),
    season: int = typer.Option(
        0, "--season", help="Season year. Defaults to the latest season started."
    ),
) -> None:
    """Render a composed story-card infographic (e.g. the current funk)."""
    configure_logging()
    from padres_analytics.detect.story import build_funk_story
    from padres_analytics.render.cards import RenderError
    from padres_analytics.render.cards import render as render_card
    from padres_analytics.storage.coverage import STORY_NEEDS, unsupported
    from padres_analytics.storage.db import connect

    ref_season = season or _default_season()
    builders = {"funk": build_funk_story}
    if kind not in builders:
        typer.echo(f"Unknown story {kind!r}. Available: {', '.join(builders)}", err=True)
        raise typer.Exit(ERR)

    with connect(read_only=True) as conn:
        _require_fresh(conn, ref_season)
        if refused := unsupported(conn, STORY_NEEDS[kind], ref_season, _la_today()):
            typer.echo(" ".join(refused), err=True)
            raise typer.Exit(GATE)
        card = builders[kind](conn, ref_season)

    if card is None:
        typer.echo(
            f"Not enough data for a {kind!r} story (need standings + statcast). "
            "Ingest current standings and statcast first.",
            err=True,
        )
        raise typer.Exit(ERR)

    try:
        out = render_card(card, CARDS_DIR, f"story_{kind}_{ref_season}")
    except RenderError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(ERR) from exc

    typer.echo(f"Rendered {kind} story → {out}")


@app.command("discover")
def discover_cmd(
    season: int = typer.Option(
        0, "--season", help="Season year. Defaults to the latest season started."
    ),
) -> None:
    """Scan every lens and print the defensible story angles, strongest first.

    Each angle reports its effect size, reliability, and confidence; angles that
    don't clear their significance gate are not shown (no noise stories).
    """
    configure_logging()
    from padres_analytics.detect.angles import discover
    from padres_analytics.storage.coverage import gate_lenses
    from padres_analytics.storage.db import connect

    ref_season = season or _default_season()
    with connect(read_only=True) as conn:
        _require_fresh(conn, ref_season)
        angles, refused = gate_lenses(conn, discover(conn, ref_season), ref_season, _la_today())

    for note in refused:
        typer.echo(note, err=True)
    if not angles:
        typer.echo("No story clears the significance gates right now.", err=True)
        raise typer.Exit(ERR)

    for i, a in enumerate(angles, 1):
        typer.echo(
            f"{i}. [{a.key}] interest={a.interest:.2f} conf={a.confidence} (r={a.reliability:.2f})"
        )
        typer.echo(f"   {a.headline}")
        typer.echo(f"   {a.thesis}")
        if a.rank_note:
            typer.echo(f"   ↳ {a.rank_note}")


def _echo_step(name: str, run: Callable[[], str]) -> bool:
    """Run one refresh step for the CLI: report it, and keep going if it fails."""
    try:
        typer.echo(f"{name}: {run()}")
    except Exception as exc:
        typer.echo(f"{name} failed: {exc}", err=True)
        return False
    return True


@app.command("daily")
def daily_cmd(
    season: int = typer.Option(
        0, "--season", help="Season year. Defaults to the latest season started."
    ),
) -> None:
    """The daily briefing — grade due calls, find today's story, render + caption + queue it.

    The engine's heartbeat: one run that grades matured predictions, discovers the
    strongest verified story, drafts a caption, logs the call, and queues the card
    on the Board for approval. Nothing posts.
    """
    configure_logging()
    from padres_analytics.app.chains import refresh_candidates
    from padres_analytics.daily import run_briefing
    from padres_analytics.final_cards import DAILY_LOOKBACK_DAYS, queue_final_cards
    from padres_analytics.storage.db import TradesDbNotFoundError, attach_trades, connect
    from padres_analytics.storage.schemas import initialize

    yr = season or _default_season()
    with connect(migrate=True) as conn:
        initialize(conn)
        try:
            attach_trades(conn)
        except TradesDbNotFoundError as exc:  # the history detectors then fail by name
            typer.echo(f"Warning: {exc}", err=True)
        _require_fresh(conn, yr)
        refresh_candidates(conn, yr, _la_today(), _echo_step)
        b = run_briefing(conn, yr, as_of=_la_today(), out_dir=CARDS_DIR, site_dir=SITE_DATA_DIR)
        fc = queue_final_cards(conn, _la_today() - timedelta(days=DAILY_LOOKBACK_DAYS))

    g = b.graded
    typer.echo(
        f"Graded due calls: {g['correct']} correct, {g['incorrect']} incorrect, {g['push']} push."
    )
    sc = b.scorecard
    accuracy = sc["accuracy"]
    acc = f"{accuracy:.1%}" if isinstance(accuracy, float) else "—"
    typer.echo(f"Record: {sc['correct']}-{sc['incorrect']} ({acc}) · {sc['open']} open.")
    for note in b.notes:
        typer.echo(note)
    if b.story is not None:
        from padres_analytics.caption import POSTING_TIPS

        typer.echo(f"\nToday's story · [{b.story.key}] {b.story.confidence} confidence")
        typer.echo(f"  card:  {b.image_path}")
        typer.echo(f"  POST:  {b.caption}")
        if b.reply:
            typer.echo(f"  REPLY: {b.reply}")
        if b.warnings:
            typer.echo("  caption flags: " + "; ".join(b.warnings))
        typer.echo("\nReach levers (the algorithm rewards these, the caption can't):")
        for tip in POSTING_TIPS:
            typer.echo(f"  · {tip}")
        typer.echo("\nReview on the Board, then 'pad draft approve' to post.")
    _echo_final_cards(fc)
    if not fc.ok:
        raise typer.Exit(ERR)


def _echo_final_cards(fc: FinalCardsResult) -> None:
    typer.echo(fc.summary(), err=not fc.ok)
    for f in fc.failures:
        who = f" pitcher {f.pitcher_id}" if f.pitcher_id else ""
        typer.echo(f"  FAILED {f.kind} game {f.game_pk}{who}: {f.reason}", err=True)


@app.command("final-cards")
def final_cards_cmd(
    since: str = typer.Option(
        "", "--since", help="Only finals on or after this date (YYYY-MM-DD). Default: all."
    ),
    no_render: bool = typer.Option(
        False, "--no-render", help="Build and audit the facts only; render and queue nothing."
    ),
    refresh: bool = typer.Option(
        False,
        "--refresh",
        help="Re-render cards already on the Board in place instead of queueing new ones.",
    ),
) -> None:
    """Render the game card and start card for each Padres final and queue them on the Board.

    Cards already on the Board are left alone unless --refresh redraws them in place
    (new cards take the current facts; reviewed cards only if their facts are unchanged).
    Nothing posts. Exits nonzero if any card could not be built, audited or rendered.
    """
    configure_logging()
    from padres_analytics.final_cards import queue_final_cards, refresh_final_cards
    from padres_analytics.storage.db import connect
    from padres_analytics.storage.schemas import initialize

    with connect(migrate=True) as conn:
        initialize(conn)
        since_date = date.fromisoformat(since) if since else None
        fc = (
            refresh_final_cards(conn, since_date)
            if refresh
            else queue_final_cards(conn, since_date, render=not no_render)
        )
    for label in fc.queued:
        typer.echo(f"{'Refreshed' if refresh else 'Queued'} {label}")
    _echo_final_cards(fc)
    if not fc.ok:
        raise typer.Exit(ERR)


@app.command("sync")
def sync_cmd(
    season: int = typer.Option(
        0, "--season", help="Season year. Defaults to the latest season started."
    ),
) -> None:
    """Refresh the DB — roster (w/ status), standings, Statcast, seasons, game logs.

    The team-level pull that keeps the engine current (and the availability filter
    accurate). Each step is fault-isolated; failures are reported, not fatal.
    """
    configure_logging()
    from padres_analytics.ingest.sync import run_sync
    from padres_analytics.storage.db import connect
    from padres_analytics.storage.schemas import initialize

    yr = season or _default_season()
    with connect(migrate=True) as conn:
        initialize(conn)
        results = run_sync(conn, yr)
    for r in results:
        if r.ok:
            typer.echo(f"  {r.name}: {r.detail}")
        else:
            typer.echo(f"  {r.name}: FAILED — {r.detail}", err=True)
    ok = sum(1 for r in results if r.ok)
    failed = len(results) - ok
    typer.echo(f"Sync: {ok} ok, {failed} failed.")
    if failed:
        raise typer.Exit(ERR)


@app.command("scout")
def scout_cmd(
    season: int = typer.Option(
        0, "--season", help="Season year. Defaults to the latest season started."
    ),
    out: str = typer.Option("data/leads.md", "--out", help="Where to write the leads digest."),
    overlooked: bool = typer.Option(
        False, "--overlooked", help="Read-only search for questions the leads miss."
    ),
    kind: str = typer.Option(
        "pairs", "--search", help="With --overlooked: 'pairs', 'mix', 'absence' or 'rest'."
    ),
    cutoff: str = typer.Option("", "--cutoff", help="With --overlooked: last date read to select."),
    seed: int = typer.Option(20261228, "--seed", help="With --overlooked: shuffle seed."),
    against: str = typer.Option(
        "halves", "--against", help="With --overlooked: 'halves' or 'year' (prior season)."
    ),
) -> None:
    """Scout for leads — a broad, ranked digest of what's worth exploring (not finished stories)."""
    configure_logging()
    from pathlib import Path

    from padres_analytics.board import add_leads
    from padres_analytics.detect.leads import digest, scout
    from padres_analytics.storage.db import connect
    from padres_analytics.storage.schemas import initialize

    ref_season = season or _default_season()
    if overlooked:
        import json
        from datetime import date

        from padres_analytics.detect.absence import absence_search, rest_search
        from padres_analytics.detect.mix import mix_search
        from padres_analytics.detect.overlooked import overlooked as pair_search

        until = date.fromisoformat(cutoff) if cutoff else None
        with connect(read_only=True) as conn:
            if kind == "pairs":
                result = pair_search(conn, ref_season, cutoff=until, against=against, seed=seed)
            elif kind == "mix":
                result = mix_search(conn, ref_season, cutoff=until, seed=seed)
            elif kind in ("absence", "rest"):
                run = absence_search if kind == "absence" else rest_search
                result = run(conn, ref_season, end=until, seed=seed)
            else:
                raise typer.BadParameter(f"unknown search {kind!r}", param_hint="--search")
        target = Path(out).with_suffix(".json")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(result, indent=1), encoding="utf-8")
        typer.echo(f"{len(result['leads'])} lead(s) → {target} · nothing written to the board")
        return
    today = _la_today()
    with connect(migrate=True) as conn:
        initialize(conn)
        leads = scout(conn, ref_season, as_of=today)
        add_leads(conn, leads)  # surface on the board's Leads lane

    text = digest(leads, today)
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    Path(out).write_text(text, encoding="utf-8")
    for i, lead in enumerate(leads, 1):
        typer.echo(f"{i}. [{lead.kind}] {lead.headline}")
    typer.echo(f"\n{len(leads)} lead(s) → {out} · on the board")


@app.command("story")
def story_infographic_cmd(
    season: int = typer.Option(
        0, "--season", help="Season year. Defaults to the latest season started."
    ),
    angle: str = typer.Option(
        "", "--angle", help="Force an angle key (team_luck, player_luck, ...). Default: strongest."
    ),
) -> None:
    """Render the strongest defensible analytical infographic (or a forced angle).

    Without --angle, only detectors that passed a noise test are eligible (ADR-018).
    Audits that every claimed number is on the card, then renders it.
    """
    configure_logging()
    from padres_analytics.detect.angles import NOISE_TESTED, discover
    from padres_analytics.detect.reconcile import ReconcileError, verify_angle
    from padres_analytics.render.cards import RenderError
    from padres_analytics.render.story_infographic import card_stem, render_angle
    from padres_analytics.storage.coverage import gate_lenses
    from padres_analytics.storage.db import connect

    ref_season = season or _default_season()
    with connect(read_only=True) as conn:
        _require_fresh(conn, ref_season)
        angles, refused = gate_lenses(conn, discover(conn, ref_season), ref_season, _la_today())
        for note in refused:
            typer.echo(note, err=True)

        angles = [a for a in angles if (a.key == angle if angle else a.key in NOISE_TESTED)]
        if not angles:
            typer.echo(
                "No story to render (no noise-tested detector cleared the gates, or unknown "
                "--angle). Run 'pad discover', then choose one with --angle.",
                err=True,
            )
            raise typer.Exit(ERR)

        chosen = angles[0]
        # Verify every number traces to source before we render anything postable.
        try:
            verify_angle(conn, chosen)
        except ReconcileError as exc:
            typer.echo(f"Refusing to render — {exc}", err=True)
            raise typer.Exit(ERR) from exc

    try:
        out = render_angle(chosen, CARDS_DIR, card_stem("story", chosen, ref_season))
    except (RenderError, ValueError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(ERR) from exc

    from padres_analytics.board import add_card
    from padres_analytics.storage.schemas import initialize

    with connect(migrate=True) as conn:
        initialize(conn)
        try:
            add_card(conn, chosen, str(out), kind="season_story", reconciled=True)
        except ValueError as exc:
            typer.echo(f"Not put on the Board: {exc}", err=True)
            raise typer.Exit(ERR) from exc

    typer.echo(f"[{chosen.key}] {chosen.headline}")
    typer.echo(f"Rendered story → {out}  (reconciled ✓ · on the board)")


@live_app.command("now")
def live_now_cmd(
    on: str = typer.Option("", "--on", help="Date YYYY-MM-DD. Defaults to today (LA)."),
) -> None:
    """Show the Padres' current game: last pitch + the batter's line tonight.

    Reads the MLB GUMBO live feed (unofficial, near-real-time). Stats are
    preliminary and revised after the game — never archive a live read as truth.
    """
    configure_logging()
    from padres_analytics.ingest.mlb_api import MlbApiError, MlbStatsClient
    from padres_analytics.live import current_snapshot

    on_date = on or _la_today().isoformat()
    try:
        with MlbStatsClient() as client:
            snap = current_snapshot(client, on_date)
    except MlbApiError as exc:
        typer.echo(f"Error reaching the MLB feed: {exc}", err=True)
        raise typer.Exit(ERR) from exc

    if snap is None:
        typer.echo(f"No Padres game found on {on_date}.")
        return

    typer.echo(f"{snap.scoreline()}  ·  {snap.detail}")
    if snap.inning and snap.half:
        typer.echo(f"{snap.half} {snap.inning}")
    if snap.last_pitch:
        lp = snap.last_pitch
        typer.echo(f"{lp.pitcher} to {lp.batter}: {lp.describe()}")
    if snap.batter_line:
        typer.echo(f"{snap.batter_line.name} tonight: {snap.batter_line.line()}")
    if not snap.is_live:
        typer.echo(f"(not live — game state: {snap.state})")
    if snap.as_of:
        typer.echo(f"live · unofficial · as of {snap.as_of}")


@live_app.command("watch")
def live_watch_cmd(
    interval: float = typer.Option(10.0, "--interval", help="Seconds between polls."),
    once: bool = typer.Option(False, "--once", help="Poll a single time and exit."),
    on: str = typer.Option("", "--on", help="Date YYYY-MM-DD. Defaults to today (LA)."),
) -> None:
    """Poll the Padres' current game and persist pitches to live_pitches.

    Runs until the game goes Final (Ctrl-C to stop), or once with --once. The
    table is unofficial and per-game; it never feeds the season/skill tables.
    """
    configure_logging()
    from padres_analytics.ingest.live_poll import poll_once, watch
    from padres_analytics.ingest.mlb_api import MlbApiError, MlbStatsClient
    from padres_analytics.live import resolve_game_pk
    from padres_analytics.storage.db import connect
    from padres_analytics.storage.schemas import initialize

    on_date = on or _la_today().isoformat()
    try:
        with MlbStatsClient() as client, connect(migrate=True) as conn:
            initialize(conn)  # ensure live_pitches exists (schema v10+)
            game_pk = resolve_game_pk(client, on_date)
            if game_pk is None:
                typer.echo(f"No Padres game found on {on_date}.")
                return
            if once:
                snap, n = poll_once(client, conn, game_pk)
                typer.echo(f"game {game_pk}: {snap.state} · {n} pitches stored")
            else:
                typer.echo(f"Watching game {game_pk} (every {interval:.0f}s, Ctrl-C to stop)…")
                polls = watch(client, conn, game_pk, interval=interval)
                typer.echo(f"Done — {polls} poll(s), game Final.")
    except MlbApiError as exc:
        typer.echo(f"Error reaching the MLB feed: {exc}", err=True)
        raise typer.Exit(ERR) from exc
    except KeyboardInterrupt:
        typer.echo("\nStopped.")


@live_app.command("ask")
def live_ask_cmd(
    question: str = typer.Argument(..., help='e.g. "how is King throwing tonight"'),
    on: str = typer.Option("", "--on", help="Date YYYY-MM-DD. Defaults to today (LA)."),
) -> None:
    """Ask about tonight's game in plain language (player must be in the game)."""
    configure_logging()
    from padres_analytics.ingest.mlb_api import MlbApiError
    from padres_analytics.live_ask import answer

    on_date = on or _la_today().isoformat()
    try:
        typer.echo(answer(question, on_date))
    except MlbApiError as exc:
        typer.echo(f"Error reaching the MLB feed: {exc}", err=True)
        raise typer.Exit(ERR) from exc


@live_app.command("serve")
def live_serve_cmd(
    on: str = typer.Option("", "--on", help="Date YYYY-MM-DD. Defaults to today (LA)."),
    game_pk: int = typer.Option(0, "--game-pk", help="Watch a specific game, skip resolution."),
    preview_interval: float = typer.Option(60.0, "--preview-interval", help="Poll gap pre-game."),
    live_interval: float = typer.Option(10.0, "--live-interval", help="Poll gap once live."),
    max_cycles: int = typer.Option(0, "--max-cycles", help="Cap polls (0 = until Final)."),
) -> None:
    """Daemon: poll the Padres' game from warmup to Final, persisting pitches.

    Schedule it daily near first pitch (see live_serve.py for cron/launchd snippets).
    """
    configure_logging()
    from padres_analytics.ingest.live_serve import serve, serve_today
    from padres_analytics.ingest.mlb_api import MlbApiError, MlbStatsClient
    from padres_analytics.storage.db import connect
    from padres_analytics.storage.schemas import initialize

    on_date = on or _la_today().isoformat()
    cap = max_cycles or None
    try:
        with MlbStatsClient() as client, connect(migrate=True) as conn:
            initialize(conn)  # ensure live_pitches exists (schema v10+)
            if game_pk:
                polls = serve(
                    client,
                    conn,
                    game_pk,
                    preview_interval=preview_interval,
                    live_interval=live_interval,
                    max_cycles=cap,
                )
            else:
                polls = serve_today(
                    client,
                    conn,
                    on_date,
                    preview_interval=preview_interval,
                    live_interval=live_interval,
                    max_cycles=cap,
                )
            if polls is None:
                typer.echo(f"No Padres game found on {on_date}.")
                return
            typer.echo(f"Done — {polls} poll(s).")
    except MlbApiError as exc:
        typer.echo(f"Error reaching the MLB feed: {exc}", err=True)
        raise typer.Exit(ERR) from exc
    except KeyboardInterrupt:
        typer.echo("\nStopped.")


@live_app.command("card")
def live_card_cmd(
    on: str = typer.Option("", "--on", help="Date YYYY-MM-DD. Defaults to today (LA)."),
    game_pk: int = typer.Option(0, "--game-pk", help="Render a specific game, skip resolution."),
) -> None:
    """Render the strongest card-worthy live moment (dominant starter or a Padre's big night)."""
    configure_logging()
    from padres_analytics.ingest.mlb_api import MlbApiError, MlbStatsClient
    from padres_analytics.live import resolve_game_pk
    from padres_analytics.live_moments import render_live_moment

    on_date = on or _la_today().isoformat()
    try:
        with MlbStatsClient() as client:
            pk = game_pk or resolve_game_pk(client, on_date)
            if pk is None:
                typer.echo(f"No Padres game found on {on_date}.")
                return
            feed = client.live_feed(pk)
        result = render_live_moment(feed, CARDS_DIR, f"live_{pk}")
    except MlbApiError as exc:
        typer.echo(f"Error reaching the MLB feed: {exc}", err=True)
        raise typer.Exit(ERR) from exc

    if result is None:
        typer.echo("No card-worthy moment yet — no dominant start or standout bat. Try later.")
        return
    out, angle = result

    from padres_analytics.board import add_card
    from padres_analytics.storage.db import connect
    from padres_analytics.storage.schemas import initialize

    with connect(migrate=True) as conn:
        initialize(conn)
        try:
            add_card(conn, angle, str(out), kind="live_moment", reconciled=False)
        except ValueError as exc:
            typer.echo(f"Not put on the Board: {exc}", err=True)
            raise typer.Exit(ERR) from exc

    typer.echo(f"[{angle.key}] {angle.headline}")
    typer.echo(f"Rendered live moment → {out}  (on the board)")


@app.command()
def hr_spray(
    player: int = typer.Option(..., "--player", help="MLBAM batter id."),
    season: int = typer.Option(
        0, "--season", help="Season year. Defaults to the latest season started."
    ),
) -> None:
    """Render a home-run spray card (landing spots + true distance) from stored events."""
    configure_logging()
    from padres_analytics.detect.spatial import build_hr_spray
    from padres_analytics.render.cards import RenderError
    from padres_analytics.render.cards import render as render_card
    from padres_analytics.storage.db import connect

    ref_season = season or _default_season()
    with connect(read_only=True) as conn:
        dataset = build_hr_spray(conn, player, ref_season)

    if dataset is None:
        typer.echo(
            f"No regular-season home runs for player {player}, season {ref_season}. "
            f"Run 'pad ingest batted-balls --player {player} --season {ref_season}' first.",
            err=True,
        )
        raise typer.Exit(ERR)

    try:
        out = render_card(dataset, CARDS_DIR, f"hr_{player}_{ref_season}")
    except RenderError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(ERR) from exc

    typer.echo(f"Rendered {dataset.n}-HR spray → {out}")


@app.command()
def launch(
    player: int = typer.Option(..., "--player", help="MLBAM batter id."),
    season: int = typer.Option(
        0, "--season", help="Season year. Defaults to the latest season started."
    ),
) -> None:
    """Render a launch-angle / exit-velo card from stored batted balls."""
    configure_logging()
    from padres_analytics.detect.spatial import build_launch
    from padres_analytics.render.cards import RenderError
    from padres_analytics.render.cards import render as render_card
    from padres_analytics.storage.db import connect

    ref_season = season or _default_season()
    with connect(read_only=True) as conn:
        dataset = build_launch(conn, player, ref_season)

    if dataset is None:
        typer.echo(
            f"No batted balls with launch data for player {player}, season {ref_season}. "
            f"Run 'pad ingest batted-balls --player {player} --season {ref_season}' first.",
            err=True,
        )
        raise typer.Exit(ERR)

    try:
        out = render_card(dataset, CARDS_DIR, f"launch_{player}_{ref_season}")
    except RenderError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(ERR) from exc

    typer.echo(f"Rendered {dataset.n}-BBE launch profile → {out}")


@app.command()
def arsenal(
    player: int = typer.Option(..., "--player", help="MLBAM pitcher id."),
    season: int = typer.Option(
        0, "--season", help="Season year. Defaults to the latest season started."
    ),
) -> None:
    """Render a pitch-movement (arsenal) card from stored pitches."""
    configure_logging()
    from padres_analytics.detect.spatial import build_arsenal
    from padres_analytics.render.cards import RenderError
    from padres_analytics.render.cards import render as render_card
    from padres_analytics.storage.db import connect

    ref_season = season or _default_season()
    with connect(read_only=True) as conn:
        dataset = build_arsenal(conn, player, ref_season)

    if dataset is None:
        typer.echo(
            f"No pitches with movement data for pitcher {player}, season {ref_season}. "
            f"Run 'pad ingest pitches --player {player} --season {ref_season}' first.",
            err=True,
        )
        raise typer.Exit(ERR)

    try:
        out = render_card(dataset, CARDS_DIR, f"arsenal_{player}_{ref_season}")
    except RenderError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(ERR) from exc

    typer.echo(f"Rendered {dataset.n}-pitch arsenal → {out}")


@app.command()
def zone(
    player: int = typer.Option(..., "--player", help="MLBAM pitcher id."),
    season: int = typer.Option(
        0, "--season", help="Season year. Defaults to the latest season started."
    ),
    pitch: str = typer.Option("", "--pitch", help="Restrict to one pitch type, e.g. SL."),
) -> None:
    """Render a pitch-location density (zone) card from stored pitches."""
    configure_logging()
    from padres_analytics.detect.spatial import build_zone
    from padres_analytics.render.cards import RenderError
    from padres_analytics.render.cards import render as render_card
    from padres_analytics.storage.db import connect

    ref_season = season or _default_season()
    pt = pitch.upper() or None

    with connect(read_only=True) as conn:
        dataset = build_zone(conn, player, ref_season, pitch_type=pt)

    if dataset is None:
        typer.echo(
            f"No pitches with location data for pitcher {player}, season {ref_season}. "
            f"Run 'pad ingest pitches --player {player} --season {ref_season}' first.",
            err=True,
        )
        raise typer.Exit(ERR)

    cid = f"zone_{player}_{ref_season}" + (f"_{pt}" if pt else "")
    try:
        out = render_card(dataset, CARDS_DIR, cid)
    except RenderError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(ERR) from exc

    typer.echo(f"Rendered {dataset.n}-pitch zone → {out}")


@app.command()
def release(
    player: int = typer.Option(..., "--player", help="MLBAM pitcher id."),
    season: int = typer.Option(
        0, "--season", help="Season year. Defaults to the latest season started."
    ),
) -> None:
    """Render a release-point card from stored pitches."""
    configure_logging()
    from padres_analytics.detect.spatial import build_release
    from padres_analytics.render.cards import RenderError
    from padres_analytics.render.cards import render as render_card
    from padres_analytics.storage.db import connect

    ref_season = season or _default_season()
    with connect(read_only=True) as conn:
        dataset = build_release(conn, player, ref_season)

    if dataset is None:
        typer.echo(
            f"No pitches with release data for pitcher {player}, season {ref_season}. "
            f"Run 'pad ingest pitches --player {player} --season {ref_season}' first.",
            err=True,
        )
        raise typer.Exit(ERR)

    try:
        out = render_card(dataset, CARDS_DIR, f"release_{player}_{ref_season}")
    except RenderError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(ERR) from exc

    typer.echo(f"Rendered {dataset.n}-pitch release point → {out}")


# ── pad ingest standings ──────────────────────────────────────────────────────


@ingest_app.command("standings")
def ingest_standings_cmd(
    season: int = typer.Option(
        0, "--season", help="Season year. Defaults to the latest season started."
    ),
) -> None:
    """Fetch live MLB standings from the Stats API into main.standings.

    The nl_west_race detector prefers this fresh snapshot over the simulated
    hist.standings, so the division race reflects the real season.
    """
    configure_logging()
    from padres_analytics.ingest.mlb_api import ingest_standings
    from padres_analytics.storage.db import connect

    ref_season = season or _default_season()
    typer.echo(f"Ingesting MLB standings for season {ref_season} …")

    with connect() as conn:
        try:
            n = ingest_standings(conn, ref_season)
        except Exception as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(ERR) from exc

    typer.echo(f"Done. {n} teams written to main.standings.")


# ── pad ingest history ────────────────────────────────────────────────────────


@ingest_app.command("history")
def ingest_history_cmd(
    start: int = typer.Option(1969, "--start", help="First season (Padres began 1969)."),
    end: int = typer.Option(0, "--end", help="Last season. Defaults to current year."),
) -> None:
    """Ingest full franchise player-season hitting history into main.

    The gem data layer: real HR/H/RBI/etc. per Padre per year, powering
    "first Padre with X since [legend]" and "Nth season in franchise history" gems.
    """
    configure_logging()
    from padres_analytics.ingest.mlb_api import ingest_pitcher_seasons, ingest_player_seasons
    from padres_analytics.storage.db import connect

    ref_end = end or _default_season()
    typer.echo(f"Ingesting Padres player-season history {start}-{ref_end} …")

    with connect() as conn:
        try:
            n_bat = ingest_player_seasons(conn, start, ref_end)
            n_pit = ingest_pitcher_seasons(conn, start, ref_end)
        except Exception as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(ERR) from exc

    typer.echo(f"Done. {n_bat} batting + {n_pit} pitching player-season rows written.")


@ingest_app.command("league-pitching")
def ingest_league_pitching_cmd(
    start: int = typer.Option(2010, "--start", help="First season."),
    end: int = typer.Option(0, "--end", help="Last season. Defaults to current."),
    delay: float = typer.Option(1.0, "--delay", help="Seconds between teams."),
) -> None:
    """Ingest player-season pitching for all 30 teams. Run after `ingest standings`."""
    configure_logging()
    from padres_analytics.ingest.mlb_api import ingest_league_pitcher_seasons
    from padres_analytics.storage.db import connect
    from padres_analytics.storage.schemas import initialize

    ref_end = end or _default_season()
    rows = teams = failed = 0
    with connect(migrate=True) as conn:
        initialize(conn)
        for season in range(start, ref_end + 1):
            tally = ingest_league_pitcher_seasons(conn, season, delay_seconds=delay)
            rows += tally["rows"]
            teams += tally["teams"]
            failed += tally["failed"]
            typer.echo(f"{season}: {tally['teams']} teams, {tally['failed']} failed")

    typer.echo(f"Done. {rows} rows, {failed} team-seasons failed.")
    if failed or not teams:
        typer.echo("Error: incomplete (no teams means standings is empty).", err=True)
        raise typer.Exit(ERR)


# ── pad ingest savant-days ────────────────────────────────────────────────────


@ingest_app.command("savant-days")
def ingest_savant_days_cmd(
    feed: str = typer.Argument(help="stance (hitters, 2023 on) or pitcher-body (2020 on)."),
    start: str = typer.Option(
        "", "--start", help="First day. Defaults to the day after the last stored."
    ),
    end: str = typer.Option("", "--end", help="Last day. Defaults to yesterday."),
) -> None:
    """Load a Savant page that answers for single days. Stored days are never replaced."""
    configure_logging()
    from datetime import date, timedelta

    from padres_analytics.ingest.savant_daily import FEEDS, ingest_days
    from padres_analytics.storage.db import connect

    if feed not in FEEDS:
        typer.echo(f"Error: feed must be one of {sorted(FEEDS)}", err=True)
        raise typer.Exit(ERR)
    try:
        first = date.fromisoformat(start) if start else None
        last = date.fromisoformat(end) if end else date.today() - timedelta(days=1)
        with connect() as conn:
            out = ingest_days(conn, FEEDS[feed], first, last)
    except (ValueError, RuntimeError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(ERR) from exc
    typer.echo(f"Done. {out['rows']} rows over {out['days']} days ({out['empty']} without games).")


# ── pad ingest milb ───────────────────────────────────────────────────────────


@ingest_app.command("milb")
def ingest_milb_cmd(
    season: int = typer.Option(
        0, "--season", help="Season year. Defaults to the latest season started."
    ),
) -> None:
    """Ingest real minor-league hitting across the Padres' affiliates (farm/prospect watch)."""
    configure_logging()
    from padres_analytics.ingest.mlb_api import ingest_milb
    from padres_analytics.storage.db import connect

    ref_season = season or _default_season()
    typer.echo(f"Ingesting Padres MiLB stats for {ref_season} …")
    with connect() as conn:
        try:
            n = ingest_milb(conn, ref_season)
        except Exception as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(ERR) from exc
    typer.echo(f"Done. {n} MiLB player rows written to main.milb_batting.")


# ── pad ingest gamelogs ───────────────────────────────────────────────────────


@ingest_app.command("gamelogs")
def ingest_gamelogs_cmd(
    season: int = typer.Option(
        0, "--season", help="Season year. Defaults to the latest season started."
    ),
) -> None:
    """Ingest current-season per-game hitting logs (powers active-streak gems)."""
    configure_logging()
    from padres_analytics.ingest.mlb_api import ingest_game_logs
    from padres_analytics.storage.db import connect

    ref_season = season or _default_season()
    typer.echo(f"Ingesting Padres game logs for {ref_season} …")
    with connect() as conn:
        try:
            n = ingest_game_logs(conn, ref_season)
        except Exception as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(ERR) from exc
    typer.echo(f"Done. {n} game-rows written to main.player_game_batting.")


# ── pad ingest roster ─────────────────────────────────────────────────────────


@ingest_app.command("roster")
def ingest_roster_cmd(
    season: int = typer.Option(
        0, "--season", help="Season year. Defaults to the latest season started."
    ),
    roster_type: str = typer.Option("40Man", "--type", help="Roster type (40Man, active, …)."),
) -> None:
    """Fetch the live Padres roster into main.team_rosters.

    The scan engine prefers this real 40-man over the simulated hist.team_rosters,
    so non-Padres can't surface in Padre-only cards.
    """
    configure_logging()
    from padres_analytics.ingest.mlb_api import ingest_roster
    from padres_analytics.storage.db import connect

    ref_season = season or _default_season()
    typer.echo(f"Ingesting Padres {roster_type} roster for season {ref_season} …")

    with connect() as conn:
        try:
            n = ingest_roster(conn, ref_season, roster_type=roster_type)
        except Exception as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(ERR) from exc

    typer.echo(f"Done. {n} players written to main.team_rosters.")


# ── pad scan ──────────────────────────────────────────────────────────────────


@scan_app.command("run")
def scan_run(
    as_of: str | None = typer.Option(
        None, "--date", help="Reference date (YYYY-MM-DD). Defaults to today LA time."
    ),
    top_k: int | None = typer.Option(None, "--top-k", help="Override registry top_k."),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Print candidates without writing to DB."
    ),
    output_json: bool = typer.Option(False, "--json", help="Print candidates as JSON."),
) -> None:
    """Run the generic metric scanner and emit candidates."""
    configure_logging()
    import padres_analytics.detect.scanner  # noqa: F401 — triggers registration
    from padres_analytics.detect.base import emit, get_detector
    from padres_analytics.detect.registry import load_registry
    from padres_analytics.storage.db import TradesDbNotFoundError, attach_trades, connect

    ref_date = date.fromisoformat(as_of) if as_of else _la_today()
    scanner = get_detector("scan")

    try:
        reg = load_registry()
    except FileNotFoundError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(ERR) from exc

    effective_k = top_k if top_k is not None else reg.scan.top_k

    with connect() as conn:
        try:
            attach_trades(conn)
        except TradesDbNotFoundError as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(ERR) from exc

        candidates = scanner.run(conn, ref_date)

        if not candidates:
            typer.echo("scan: no candidates surfaced.")
            if not dry_run and not output_json:
                emit(conn, [], detector="scan", gates=getattr(scanner, "last_gates", None))
            return

        if output_json:
            typer.echo(
                json.dumps([c.model_dump(mode="json") for c in candidates[:effective_k]], indent=2)
            )
            return

        typer.echo(f"\nscan: {len(candidates)} candidates (top {effective_k} shown)\n")
        for c in candidates[:effective_k]:
            typer.echo(
                f"  {c.candidate_id[:20]}  score={c.novelty_score:.2f}"
                f"  {c.detector:8s}  {c.subject}"
            )

        if not dry_run:
            # Optional per-detector: only the scanner counts its own battery.
            battery = getattr(scanner, "last_battery_size", None)
            n = emit(
                conn,
                candidates[:effective_k],
                battery_size=battery,
                detector="scan",
                gates=getattr(scanner, "last_gates", None),
            )
            typer.echo(f"\n{n} new candidate(s) written.")
        else:
            typer.echo("\n[dry-run] no writes.")


# ── pad hypothesize ─────────────────────────────────────────────────────────────


@hypothesis_app.command("context")
def hypothesize_context(
    as_of: str | None = typer.Option(
        None, "--date", help="Reference date (YYYY-MM-DD). Defaults to today LA time."
    ),
    out: str | None = typer.Option(None, "--out", help="Write the pack to this path."),
) -> None:
    """Emit the context pack Claude reasons over to propose hypotheses."""
    configure_logging()
    import contextlib

    from padres_analytics.detect.hypothesis.context import build_context_pack
    from padres_analytics.storage.db import TradesDbNotFoundError, attach_trades, connect

    ref_date = date.fromisoformat(as_of) if as_of else _la_today()
    with connect(read_only=True) as conn:
        with contextlib.suppress(TradesDbNotFoundError):
            attach_trades(conn)
        pack = build_context_pack(conn, ref_date)

    text = json.dumps(pack, indent=2, default=str)
    if out:
        Path(out).write_text(text)
        typer.echo(f"Context pack written to {out}")
    else:
        typer.echo(text)


@hypothesis_app.command("enqueue")
def hypothesize_enqueue(
    specs_file: str = typer.Argument(..., help="Path to a JSON array of HypothesisSpec objects."),
    as_of: str | None = typer.Option(None, "--date", help="Reference date (YYYY-MM-DD)."),
) -> None:
    """Validate-parse proposed specs and add the new ones to the queue."""
    configure_logging()
    from pydantic import ValidationError

    from padres_analytics.detect.hypothesis.spec import HypothesisSpec
    from padres_analytics.detect.hypothesis.store import enqueue
    from padres_analytics.storage.db import connect

    ref_date = date.fromisoformat(as_of) if as_of else _la_today()
    raw = json.loads(Path(specs_file).read_text())
    if not isinstance(raw, list):
        typer.echo("Error: specs file must be a JSON array.", err=True)
        raise typer.Exit(ERR)

    try:
        specs = [HypothesisSpec.model_validate(item) for item in raw]
    except ValidationError as exc:
        typer.echo(f"Error: malformed spec — {exc}", err=True)
        raise typer.Exit(ERR) from exc

    with connect() as conn:
        n = enqueue(conn, specs, ref_date)
    typer.echo(f"Enqueued {n} new hypothesis(es) ({len(specs) - n} already pending).")


@hypothesis_app.command("scan")
def hypothesize_scan(
    as_of: str | None = typer.Option(None, "--date", help="Reference date (YYYY-MM-DD)."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Scan without writing candidates."),
    output_json: bool = typer.Option(False, "--json", help="Print emitted candidates as JSON."),
) -> None:
    """Validate and scan the pending hypothesis queue; emit survivors."""
    configure_logging()
    import padres_analytics.detect.hypothesis.detector  # noqa: F401 — registration
    from padres_analytics.detect.base import emit, get_detector
    from padres_analytics.storage.db import TradesDbNotFoundError, attach_trades, connect

    ref_date = date.fromisoformat(as_of) if as_of else _la_today()
    detector = get_detector("hypothesis")

    with connect() as conn:
        try:
            attach_trades(conn)
        except TradesDbNotFoundError as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(ERR) from exc

        candidates = detector.run(conn, ref_date)

        if output_json:
            typer.echo(json.dumps([c.model_dump(mode="json") for c in candidates], indent=2))
        else:
            typer.echo(f"\nhypothesis: {len(candidates)} candidate(s) cleared the floor\n")
            for c in candidates:
                typer.echo(f"  {c.candidate_id[:20]}  score={c.novelty_score:.2f}  {c.subject}")

        if dry_run:
            typer.echo("\n[dry-run] no candidate writes.")
        else:
            n = emit(conn, candidates, detector="hypothesis")
            typer.echo(f"\n{n} new candidate(s) written.")


@hypothesis_app.command("log")
def hypothesize_log(
    limit: int = typer.Option(20, "--limit", help="Rows to show."),
) -> None:
    """Show the explored-space ledger — what's been tried and how it landed."""
    configure_logging()
    from padres_analytics.detect.hypothesis.store import explored
    from padres_analytics.storage.db import connect

    with connect(read_only=True) as conn:
        rows = explored(conn, limit)

    if not rows:
        typer.echo("hypothesis log is empty.")
        return
    for o in rows:
        rarity = f"{o.max_rarity:.2f}" if o.max_rarity is not None else "  — "
        typer.echo(f"  {o.as_of}  {o.outcome:18s}  r={rarity}  {o.metric_id}  · {o.reason}")


# ── pad ammo ──────────────────────────────────────────────────────────────────


@app.command()
def ammo(
    query: str = typer.Argument(..., help="Search query (player name, stat, etc.)"),
    output_json: bool = typer.Option(False, "--json", help="Output as JSON."),
    limit: int = typer.Option(5, "--limit", help="Max results (default 5)."),
) -> None:
    """Search verified facts for reply use. Returns top matches by novelty x recency."""
    configure_logging()
    from padres_analytics.storage.db import connect
    from padres_analytics.tweets.ammo import search_ammo

    with connect(read_only=True) as conn:
        results = search_ammo(conn, query, as_of=_la_today(), limit=limit)

    if not results:
        typer.echo(f"No results for {query!r}.")
        return

    if output_json:
        typer.echo(json.dumps(results, indent=2))
        return

    for r in results:
        typer.echo(f"\n{'─' * 60}")
        typer.echo(f"  [{r['candidate_id']}]  {r['detector']}  score={r['ammo_score']:.3f}")
        typer.echo(f"  {r['headline']}")
        typer.echo(f"  {r['claim_scope']} · as_of={r['as_of']}")


# ── pad serve ─────────────────────────────────────────────────────────────────


@app.command()
def serve(
    port: int = typer.Option(7547, "--port", help="API server port."),
    reload: bool = typer.Option(False, "--reload", help="Auto-reload on code changes."),
) -> None:
    """Start the xFriars Studio API server (FastAPI + uvicorn).

    In dev mode, also start the Vite frontend:
        cd studio && npm run dev
    """
    configure_logging()
    import subprocess
    import sys

    from padres_analytics.config import PROJECT_ROOT

    studio_dist = PROJECT_ROOT / "studio" / "dist"
    if studio_dist.exists():
        typer.echo(f"Serving built app at http://localhost:{port}/")
    else:
        typer.echo(
            f"API running at http://localhost:{port}/api\n"
            f"  → For the UI: cd studio && npm install && npm run dev"
        )

    typer.echo("API docs: http://localhost:{port}/api/docs")

    cmd = [
        sys.executable,
        "-m",
        "uvicorn",
        "padres_analytics.app.api:app",
        "--port",
        str(port),
        "--host",
        "127.0.0.1",
    ]
    if reload:
        cmd.append("--reload")

    subprocess.run(cmd, check=False)


@app.command("export-chase")
def export_chase_cmd(
    season: int = typer.Option(None, "--season", help="Season to export (default: current)."),
    out: Path = typer.Option(Path("data/site"), "--out", help="Directory for chase-<season>.json."),
) -> None:
    """Export the chase-rate story record for the public site.

    Refuses, and says why, if the Padres batter filter cannot be proven.
    """
    configure_logging()
    from padres_analytics.export import ExportError
    from padres_analytics.export.chase import export_chase
    from padres_analytics.storage.db import connect

    with connect(read_only=True) as conn:
        try:
            path = export_chase(conn, season or _default_season(), out)
        except ExportError as exc:
            typer.echo(f"export refused: {exc}", err=True)
            raise typer.Exit(code=1) from exc
    typer.echo(f"wrote {path}")


@app.command("design-review")
def design_review_cmd(
    png: Path = typer.Argument(..., help="The rendered card the designer reviewed."),
    verdict: str = typer.Option(..., "--verdict", help="SHIP or REVISE, as the reviewer said."),
    taste_read: bool = typer.Option(
        False, "--taste-read", help="The review read TASTE.md and the visual taste ledger."
    ),
    note: str = typer.Option("", "--note", help="One-line reason."),
) -> None:
    """Record a design-review receipt for a card PNG. Approve, export and post require SHIP."""
    from padres_analytics.render import review_receipt

    if verdict not in ("SHIP", "REVISE"):
        typer.echo("verdict must be SHIP or REVISE", err=True)
        raise typer.Exit(code=2)
    if not png.is_file():
        typer.echo(f"no such card: {png}", err=True)
        raise typer.Exit(code=1)
    path = review_receipt.record(png, verdict, taste_read=taste_read, note=note)  # type: ignore[arg-type]
    typer.echo(f"wrote {path}")


@app.command("export-story")
def export_story_cmd(
    candidate_id: str = typer.Argument(
        ..., help="A candidate with a verified, approved or posted feed draft."
    ),
    out: Path = typer.Option(
        Path("data/site"), "--out", help="Directory for <id>.json and og/<id>.png."
    ),
    card: Path = typer.Option(
        None, "--card", help="Card PNG to use instead of the draft's stored path."
    ),
) -> None:
    """Export one reviewed story record and its card for the public site.

    Refuses, and says why, if the draft is not reviewed, the card is missing, or a gate fails.
    """
    configure_logging()
    from padres_analytics.export import ExportError, export_story
    from padres_analytics.storage.db import connect

    with connect(read_only=True) as conn:
        try:
            path = export_story(conn, candidate_id, out, card=card)
        except ExportError as exc:
            typer.echo(f"export refused: {exc}", err=True)
            raise typer.Exit(code=1) from exc
    typer.echo(f"wrote {path}")


@app.command("export-lab")
def export_lab_cmd(
    out: Path = typer.Option(Path("data/site"), "--out", help="Output directory."),
) -> None:
    """Export the question ledger, in plain language, for the site's research lab."""
    from padres_analytics.export import ExportError
    from padres_analytics.export.lab import export_lab
    from padres_analytics.storage.db import connect

    with connect(read_only=True) as conn:
        try:
            path = export_lab(conn, out)
        except ExportError as exc:
            typer.echo(f"export refused: {exc}", err=True)
            raise typer.Exit(code=1) from exc
    typer.echo(f"wrote {path}")


@app.command("export-zone-shift")
def export_zone_shift_cmd(
    season: int = typer.Option(..., "--season", help="Later of the two seasons compared."),
    out: Path = typer.Option(Path("data/site"), "--out", help="Output directory."),
) -> None:
    """Export how much of a chase-rate change is the strike zone being redrawn."""
    from padres_analytics.export import ExportError
    from padres_analytics.export.zone_shift import export_zone_shift
    from padres_analytics.storage.db import connect

    with connect(read_only=True) as conn:
        try:
            path = export_zone_shift(conn, season, out)
        except ExportError as exc:
            typer.echo(f"export refused: {exc}", err=True)
            raise typer.Exit(code=1) from exc
    typer.echo(f"wrote {path}")


@app.command("export-travel")
def export_travel_cmd(
    season: int = typer.Option(2024, "--season", help="Season for the leaderboard."),
    out: Path = typer.Option(
        Path("data/site"), "--out", help="Directory for travel-<season>.json."
    ),
) -> None:
    """Export the travel story record: season miles by team and the long-hop win test."""
    configure_logging()
    from padres_analytics.export.travel import export_travel

    typer.echo(f"wrote {export_travel(season, out)}")


@app.command()
def coverage(
    capability: str = typer.Option(
        "", "--can", help="Check one capability gate (e.g. approach-trend) and exit."
    ),
    checks: bool = typer.Option(
        False,
        "--checks",
        help="Also run the history join proofs (minutes); a failing proof blocks its capability.",
    ),
) -> None:
    """Audit what stats the engine actually holds before it analyzes anything.

    Reports per-domain season span, granularity, freshness, and player coverage,
    and flags which analytical capabilities are currently unsupported. Pass
    ``--can <capability>`` to gate a single claim.
    """
    configure_logging()
    from padres_analytics.storage.coverage import audit, can_support
    from padres_analytics.storage.db import connect

    with connect(read_only=True) as conn:
        results: dict[str, str] | None = None
        if checks:
            from padres_analytics.storage.db import attach_trades
            from padres_analytics.storage.history import create_views, run_checks

            attach_trades(conn)
            create_views(conn, temporary=True)
            results = {r.name: r.status for r in run_checks(conn)}
            for name, status in sorted(results.items()):
                typer.echo(f"  {name}: {status}")
        reports = audit(conn, checks=results)

    if capability:
        ok, why = can_support(reports, capability)
        mark = "✓ supported" if ok else "✗ UNSUPPORTED"
        typer.echo(f"{capability}: {mark} — {why}")
        raise typer.Exit(code=0 if ok else 1)

    bad = 0
    for r in reports:
        seasons = (
            f"{r.seasons[0]}-{r.seasons[-1]}"
            if len(r.seasons) > 1
            else (str(r.seasons[0]) if r.seasons else "-")
        )
        latest = f", latest {r.latest_date}" if r.latest_date else ""
        flag = "" if r.status == "OK" else "  ⚠"
        typer.echo(
            f"[{r.status:7s}] {r.domain:24s} {r.table:34s} "
            f"rows={r.rows:<7d} seasons={seasons:<11s} players={r.n_players}{latest}{flag}"
        )
        if r.status != "OK":
            typer.echo(f"          → {r.reason}")
            bad += 1
        if r.blocks:
            typer.echo(f"          cannot back: {', '.join(r.blocks)}")
    typer.echo(
        f"\n{len(reports)} domains · {bad} not OK — "
        "verify the capability you need is backed before promising a card."
    )


# ── pad article ──────────────────────────────────────────────────────────────


@article_app.command("new")
def article_new(
    title: str = typer.Argument(..., help="Working title for the deep dive."),
    slug: str = typer.Option("", "--slug", help="Override the auto-generated slug."),
    subtitle: str = typer.Option("", "--subtitle", help="Deck / subtitle."),
    dek: str = typer.Option("", "--dek", help="Standfirst summary paragraph."),
) -> None:
    """Scaffold a new article source under articles/<slug>/."""
    configure_logging()
    from padres_analytics.config import ARTICLES_SRC_DIR
    from padres_analytics.longform.scaffold import ScaffoldError, new_article, slugify

    final_slug = slug or slugify(title)
    if not final_slug:
        typer.echo("Could not derive a slug from the title; pass --slug.", err=True)
        raise typer.Exit(ERR)
    try:
        md_path = new_article(
            ARTICLES_SRC_DIR, final_slug, title, _la_today().isoformat(), subtitle, dek
        )
    except ScaffoldError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(ERR) from exc
    typer.echo(f"Scaffolded → {md_path}")
    typer.echo(f"Edit it, then: pad article render {final_slug}")


@article_app.command("render")
def article_render(
    slug: str = typer.Argument(..., help="Article slug (folder under articles/)."),
) -> None:
    """Render one article to docs/articles/<slug>/ (Pages-ready, Medium-importable)."""
    configure_logging()
    from padres_analytics.config import ARTICLES_OUT_DIR, ARTICLES_SRC_DIR, PAGES_BASE_URL
    from padres_analytics.longform.figures import FigureRenderError
    from padres_analytics.longform.models import ArticleError
    from padres_analytics.longform.render import render_from_dir

    src_dir = ARTICLES_SRC_DIR / slug
    if not src_dir.is_dir():
        typer.echo(f"No article {slug!r} under {ARTICLES_SRC_DIR}", err=True)
        raise typer.Exit(ERR)
    try:
        result = render_from_dir(src_dir, ARTICLES_OUT_DIR, PAGES_BASE_URL)
    except (ArticleError, FigureRenderError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(ERR) from exc
    typer.echo(f"Rendered → {result.index_html}")
    typer.echo(f"Public URL (after push): {result.public_url}")
    typer.echo("Publish: commit + push, then Medium → Import a story → paste the URL.")


@article_app.command("render-all")
def article_render_all() -> None:
    """Render every article under articles/."""
    configure_logging()
    from padres_analytics.config import (
        ARTICLES_OUT_DIR,
        ARTICLES_SRC_DIR,
        DOCS_DIR,
        PAGES_BASE_URL,
    )
    from padres_analytics.longform.figures import FigureRenderError
    from padres_analytics.longform.models import ArticleError, load_article
    from padres_analytics.longform.render import render_article, write_pages_index

    if not ARTICLES_SRC_DIR.is_dir():
        typer.echo(f"No articles/ directory at {ARTICLES_SRC_DIR}", err=True)
        raise typer.Exit(ERR)
    dirs = sorted(p for p in ARTICLES_SRC_DIR.iterdir() if (p / "article.md").is_file())
    if not dirs:
        typer.echo("No articles to render.", err=True)
        raise typer.Exit(ERR)
    failed = 0
    rendered = []
    for src_dir in dirs:
        try:
            article = load_article(src_dir)
            result = render_article(article, src_dir, ARTICLES_OUT_DIR, PAGES_BASE_URL)
            rendered.append(article)
            typer.echo(f"✓ {result.slug} → {result.index_html}")
        except (ArticleError, FigureRenderError) as exc:
            typer.echo(f"✗ {src_dir.name}: {exc}", err=True)
            failed += 1
    if rendered:
        write_pages_index(DOCS_DIR, rendered)
    if failed:
        typer.echo(f"\n{failed} of {len(dirs)} article(s) failed.", err=True)
        raise typer.Exit(ERR)


@article_app.command("list")
def article_list() -> None:
    """List article sources and whether each has been rendered."""
    configure_logging()
    from padres_analytics.config import ARTICLES_OUT_DIR, ARTICLES_SRC_DIR

    if not ARTICLES_SRC_DIR.is_dir():
        typer.echo('No articles yet. Create one: pad article new "Title"')
        return
    dirs = sorted(p for p in ARTICLES_SRC_DIR.iterdir() if (p / "article.md").is_file())
    if not dirs:
        typer.echo('No articles yet. Create one: pad article new "Title"')
        return
    for src_dir in dirs:
        rendered = (ARTICLES_OUT_DIR / src_dir.name / "index.html").is_file()
        mark = "rendered" if rendered else "draft"
        typer.echo(f"[{mark:8s}] {src_dir.name}")


def main() -> None:
    """Entrypoint for the pad CLI."""
    configure_logging(logging.DEBUG if "--verbose" in sys.argv else logging.INFO)
    app()


if __name__ == "__main__":
    main()


# ── pad review ─────────────────────────────────────────────────────────────────


def _review_kind(candidate: bool, card: bool) -> str:
    if candidate and card:
        raise typer.BadParameter("Pass --candidate or --card, not both.")
    return "card" if card else "candidate" if candidate else "draft"


@review_app.command("pack")
def review_pack(
    target: str = typer.Argument(..., help="Draft id (preferred) or candidate id."),
    candidate: bool = typer.Option(
        False, "--candidate", help="Treat the target as a candidate id, not a draft id."
    ),
    card: bool = typer.Option(False, "--card", help="Target is a Board card id."),
    out: str | None = typer.Option(None, "--out", help="Write the packet to this path."),
    briefs: bool = typer.Option(
        False, "--briefs", help="Also print the five lens prompts for the panel."
    ),
) -> None:
    """Build the review packet a referee panel reasons over."""
    configure_logging()
    import contextlib

    from padres_analytics.review.lenses import PANEL, brief
    from padres_analytics.review.packet import packet_for
    from padres_analytics.storage.db import TradesDbNotFoundError, attach_trades, connect

    kind = _review_kind(candidate, card)
    with connect(read_only=True) as conn:
        with contextlib.suppress(TradesDbNotFoundError):
            attach_trades(conn)
        try:
            packet = packet_for(conn, kind, target)
        except ValueError as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(ERR) from exc

    text = json.dumps(packet.model_dump(mode="json"), indent=2, default=str)
    dest = Path(out) if out else Path("inbox") / f"review_{packet.target_id}.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(text)
    typer.echo(f"Packet written to {dest} (hash {packet.packet_hash()})")

    if briefs:
        for lens in PANEL:
            typer.echo(f"\n{'=' * 70}\n{lens.upper()}\n{'=' * 70}")
            typer.echo(brief(lens, text))


@review_app.command("record")
def review_record(
    verdicts_file: str = typer.Argument(
        ..., help="JSON with the packet_hash and the five verdicts."
    ),
    target: str = typer.Option(..., "--target", help="Draft id (or candidate id)."),
    candidate: bool = typer.Option(False, "--candidate", help="Target is a candidate id."),
    card: bool = typer.Option(False, "--card", help="Target is a Board card id."),
) -> None:
    """Record panel verdicts and adjudicate them into one outcome."""
    configure_logging()
    import contextlib

    from pydantic import ValidationError

    from padres_analytics.review import store as review_store
    from padres_analytics.review.gate import RefereeContractError, adjudicate
    from padres_analytics.review.models import ReviewVerdict, same_content
    from padres_analytics.review.packet import packet_for
    from padres_analytics.storage.db import TradesDbNotFoundError, attach_trades, connect

    raw = json.loads(Path(verdicts_file).read_text())
    if not isinstance(raw, dict) or not raw.get("packet_hash"):
        typer.echo(
            'Error: expected {"packet_hash": "...", "verdicts": [...]}. '
            "The hash says which wording the panel read.",
            err=True,
        )
        raise typer.Exit(ERR)

    try:
        verdicts = [ReviewVerdict.model_validate(v) for v in raw.get("verdicts") or []]
    except ValidationError as exc:
        typer.echo(f"Error: invalid verdict payload:\n{exc}", err=True)
        raise typer.Exit(ERR) from exc

    kind = _review_kind(candidate, card)
    with connect() as conn:
        with contextlib.suppress(TradesDbNotFoundError):
            attach_trades(conn)
        try:
            packet = packet_for(conn, kind, target)
        except ValueError as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(ERR) from exc
        if not same_content(str(raw["packet_hash"]), packet.packet_hash()):
            typer.echo(
                f"Error: this review judged different content than the {kind} now holds. "
                "Rebuild the packet and re-run the panel.",
                err=True,
            )
            raise typer.Exit(ERR)
        try:
            adjudication = adjudicate(packet, verdicts)
        except RefereeContractError as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(ERR) from exc
        review_store.record(conn, kind, target, adjudication)

    icon = {"cleared": "PASS", "revise": "REVISE", "blocked": "BLOCK"}[adjudication.outcome]
    typer.echo(f"{icon}: {target} — {adjudication.rationale}")
    if adjudication.failure_modes:
        typer.echo(f"  failure modes: {', '.join(adjudication.failure_modes)}")


@review_app.command("show")
def review_show(
    target: str = typer.Argument(..., help="Draft id (or candidate id)."),
    candidate: bool = typer.Option(False, "--candidate", help="Target is a candidate id."),
    card: bool = typer.Option(False, "--card", help="Target is a Board card id."),
) -> None:
    """Show the latest adjudication for a target."""
    configure_logging()
    from padres_analytics.review import store as review_store
    from padres_analytics.storage.db import connect

    kind = _review_kind(candidate, card)
    with connect(read_only=True) as conn:
        adjudication = review_store.latest(conn, kind, target)

    if adjudication is None:
        typer.echo(f"No review recorded for {kind} {target}.")
        return

    typer.echo(f"{adjudication.outcome.upper()}  packet={adjudication.packet_hash}")
    for v in adjudication.verdicts:
        mode = f" [{v.failure_mode}]" if v.failure_mode else ""
        typer.echo(f"  {v.lens:<14} {v.verdict:<7} conf={v.confidence:.2f}{mode}")
        if v.evidence:
            typer.echo(f"    {v.evidence}")


@review_app.command("queue")
def review_queue() -> None:
    """Show verified drafts awaiting review, plus per-lens block rates."""
    configure_logging()
    from padres_analytics.review import store as review_store
    from padres_analytics.storage.db import connect

    with connect(read_only=True) as conn:
        pending = conn.execute(
            """
            SELECT d.draft_id, d.candidate_id, d.status
            FROM tweet_drafts d
            WHERE d.status = 'verified'
              AND NOT EXISTS (
                  SELECT 1 FROM review_verdicts r
                  WHERE r.target_kind = 'draft' AND r.target_id = d.draft_id
              )
            ORDER BY d.draft_id
            """
        ).fetchall()
        rates = review_store.block_rate_by_lens(conn)
        modes = review_store.failure_mode_counts(conn)

    if pending:
        typer.echo(f"{len(pending)} draft(s) awaiting review:")
        for draft_id, cand_id, _ in pending:
            typer.echo(f"  {draft_id}  candidate={cand_id}")
    else:
        typer.echo("No drafts awaiting review.")

    if rates:
        typer.echo("\nBlock rate by lens (a lens that never blocks is a rubber stamp):")
        for r in rates:
            typer.echo(
                f"  {r['lens']:<14} {r['blocked']:>3}/{r['reviewed']:<3} ({r['block_rate']:.0%})"
            )
    if modes:
        typer.echo("\nMost common failure modes:")
        for m in modes[:8]:
            typer.echo(f"  {m['failure_mode']:<26} {m['n']:>3}  ({m['lens']})")


# ── pad learn ──────────────────────────────────────────────────────────────────


@learn_app.command("schema")
def research_schema() -> None:
    """Print accepted research-event JSON schemas for offline producers."""
    from padres_analytics.learn.lab import PARSER

    typer.echo(json.dumps(PARSER.json_schema(), indent=2))


@learn_app.command("record")
def record_research(path: Path) -> None:
    """Register an exam, close it, revise a belief or record a private review."""
    import duckdb

    from padres_analytics.learn.lab import parse, record
    from padres_analytics.storage.db import connect

    try:
        event = parse(path.read_text(encoding="utf-8"))
        with connect() as conn:
            typer.echo(record(conn, event))
    except (ValueError, OSError, duckdb.Error) as exc:
        raise typer.BadParameter(str(exc)) from exc


@learn_app.command("benchmark")
def learning_benchmark() -> None:
    """Replay the private historical batting examination without training on it."""
    from padres_analytics.learn.lab import historical
    from padres_analytics.storage.db import connect

    with connect(read_only=True) as conn:
        typer.echo(json.dumps(historical(conn), indent=2, sort_keys=True))


@learn_app.command("intelligence")
def intelligence(through: str | None = typer.Option(None, "--through")) -> None:
    """Print the cumulative research scorecard known through a UTC date."""
    from datetime import UTC, datetime

    from padres_analytics.learn.lab import monthly
    from padres_analytics.storage.db import connect

    cutoff = date.fromisoformat(through) if through else datetime.now(UTC).date()
    with connect(read_only=True) as conn:
        typer.echo(json.dumps(monthly(conn, cutoff), indent=2, sort_keys=True))


@learn_app.command("run")
def learn_run(
    as_of: str | None = typer.Option(None, "--date", help="Reference date (YYYY-MM-DD)."),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Report what would change without persisting."
    ),
) -> None:
    """Recompute editorial priors from every labeled decision, then report."""
    configure_logging()
    import contextlib

    from padres_analytics.learn.run import learn, report
    from padres_analytics.storage.db import TradesDbNotFoundError, attach_trades, connect

    ref = date.fromisoformat(as_of) if as_of else _la_today()
    with connect(read_only=dry_run) as conn:
        with contextlib.suppress(TradesDbNotFoundError):
            attach_trades(conn)
        result = learn(conn, ref, dry_run=dry_run)

    typer.echo(report(result))
    if dry_run:
        typer.echo("\n(dry run — nothing persisted)")


@learn_app.command("report")
def learn_report() -> None:
    """Show the most recent learning run."""
    configure_logging()
    from padres_analytics.storage.db import connect

    with connect(read_only=True) as conn:
        row = conn.execute(
            "SELECT run_id, as_of, observations, summary_json FROM learning_runs "
            "ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
        if row is None:
            typer.echo("No learning run recorded yet. Run 'pad learn run'.")
            return
        run_id, ref, observations, summary = row
        priors = conn.execute(
            "SELECT kind, feature, n_pos, n_total, multiplier FROM learned_priors "
            "WHERE run_id = ? AND multiplier != 1.0 ORDER BY ABS(multiplier - 1.0) DESC",
            [run_id],
        ).fetchall()

    typer.echo(f"Run {run_id} — {ref} — {observations} observation(s)")
    if not priors:
        typer.echo("No feature has enough evidence to move off neutral.")
    for kind, feature, n_pos, n_total, mult in priors:
        evidence = f"({n_pos:.1f}/{n_total:.1f})" if n_total is not None else ""
        typer.echo(f"  [{kind}] {feature:<34} x{mult:.3f} {evidence}")
    if summary:
        typer.echo(f"\n{summary}")


@learn_app.command("show")
def learn_show(
    feature: str = typer.Argument(..., help="Feature key, e.g. 'detector:scan'."),
) -> None:
    """Show one feature's history across learning runs."""
    configure_logging()
    from padres_analytics.storage.db import connect

    with connect(read_only=True) as conn:
        rows = conn.execute(
            """
            SELECT r.as_of, p.n_pos, p.n_total, p.multiplier
            FROM learned_priors p
            JOIN learning_runs r ON r.run_id = p.run_id
            WHERE p.feature = ?
            ORDER BY r.created_at DESC
            LIMIT 20
            """,
            [feature],
        ).fetchall()

    if not rows:
        typer.echo(f"No prior recorded for {feature!r}.")
        return
    typer.echo(f"{feature}")
    for ref, n_pos, n_total, mult in rows:
        evidence = f"{n_pos:.1f}/{n_total:.1f}" if n_total is not None else "—"
        typer.echo(f"  {ref}  x{mult:.3f}  ({evidence} kept)")


@metrics_app.command("from-board")
def metrics_from_board(
    limit: int = typer.Option(10, "--limit", help="How many recent queued cards to walk."),
) -> None:
    """Walk recently queued Board cards and prompt for each one's numbers.

    The engagement loop only closes if someone transcribes metrics from X, and
    remembering angle keys and tweet ids is most of that friction. This lists the
    cards that were actually queued and asks per card; blank input skips.
    """
    configure_logging()
    from padres_analytics.engagement import record_metrics
    from padres_analytics.storage.db import connect
    from padres_analytics.storage.schemas import initialize

    with connect(migrate=True) as conn:
        initialize(conn)
        cards = conn.execute(
            """
            SELECT card_id, angle_key, subject, headline, created_at
            FROM board_cards
            WHERE status = 'queued'
            ORDER BY created_at DESC
            LIMIT ?
            """,
            [limit],
        ).fetchall()

        if not cards:
            typer.echo("No queued cards to record metrics for.")
            return

        recorded = 0
        for card_id, angle_key, subject, headline, created in cards:
            typer.echo(f"\n{created}  [{angle_key or 'unknown'}]  {headline or card_id}")
            tweet_id = typer.prompt("  tweet id (blank to skip)", default="", show_default=False)
            if not tweet_id.strip():
                continue
            likes = typer.prompt("  likes", default=0, type=int)
            reposts = typer.prompt("  reposts", default=0, type=int)
            replies = typer.prompt("  replies", default=0, type=int)
            bookmarks = typer.prompt("  bookmarks", default=0, type=int)
            impressions = typer.prompt("  impressions", default=0, type=int)
            follows = typer.prompt("  follows attributed", default=0, type=int)
            record_metrics(
                conn,
                tweet_id.strip(),
                angle_key=angle_key or "",
                subject=subject or "",
                impressions=impressions,
                likes=likes,
                reposts=reposts,
                replies=replies,
                bookmarks=bookmarks,
                follows=follows,
            )
            recorded += 1

    typer.echo(f"\nRecorded {recorded} post(s). Run 'pad learn run' to fold them into ranking.")


# ── pad study ──────────────────────────────────────────────────────────────────


@research_app.command("worker")
def research_worker(
    url: str = typer.Option("http://127.0.0.1:7547", "--url"),
    token_env: str = typer.Option("PAD_RESEARCH_TOKEN", "--token-env"),
    owner: str = typer.Option("worker-1", "--owner"),
    script: Path = typer.Option(..., "--fake-script", help="JSON list of scripted steps."),
    outbox: Path = typer.Option(Path("research_outbox"), "--outbox"),
    once: bool = typer.Option(False, "--once"),
) -> None:
    """Run the worker with the scripted fake dispatcher. No model client exists."""
    import json
    import os
    import time

    import httpx

    from padres_analytics.research.worker import FakeDispatcher, Worker

    token = os.environ.get(token_env)
    if not token:
        typer.echo(f"Set {token_env} to the service's research token.", err=True)
        raise typer.Exit(2)
    worker = Worker(
        httpx.Client(base_url=url, headers={"Authorization": f"Bearer {token}"}, timeout=30),
        owner,
        FakeDispatcher(json.loads(script.read_text(encoding="utf-8"))),
        outbox,
    )
    while True:
        outcome = worker.run_once()
        typer.echo(outcome)
        if outcome == "error":
            raise typer.Exit(1)
        if once or outcome in ("budget", "halted"):
            return
        if outcome == "idle":
            time.sleep(30)


@research_app.command("status")
def research_status() -> None:
    """Counts, oldest unresolved job, dollars and halt flag."""
    from padres_analytics.research import ledger
    from padres_analytics.storage.db import connect

    with connect(read_only=True) as conn:
        typer.echo(json.dumps(ledger.status(conn), sort_keys=True, default=str))


@research_app.command("audit")
def research_audit() -> None:
    """Check ledger invariants. Any failure halts dispatch."""
    from padres_analytics.research import ledger
    from padres_analytics.storage.db import connect

    with connect() as conn:
        problems = ledger.audit(conn)
    for line in problems:
        typer.echo(line)
    if problems:
        raise typer.Exit(1)


@research_app.command("budget")
def research_budget(
    cap: str = typer.Option(..., "--cap"),
    period_start: str = typer.Option(..., "--period-start"),
) -> None:
    """Set the spending cap and window start. There is no default."""
    from decimal import Decimal

    from padres_analytics.research import ledger
    from padres_analytics.storage.db import connect

    with connect() as conn:
        ledger.set_budget(conn, Decimal(cap), period_start)


@research_app.command("release")
def research_release(
    job: str,
    settle: str | None = typer.Option(None, "--settle", help="Dollars actually spent."),
    retry: bool = typer.Option(False, "--retry"),
) -> None:
    """Resolve a quarantined job by hand: settle a known amount, or requeue."""
    from datetime import UTC, datetime
    from decimal import Decimal

    from padres_analytics.research import ledger
    from padres_analytics.storage.db import connect

    if retry == (settle is not None):
        typer.echo("Pass exactly one of --settle USD or --retry.", err=True)
        raise typer.Exit(2)
    try:
        with connect() as conn:
            ledger.release(conn, job, datetime.now(UTC), settle=Decimal(settle) if settle else None)
    except ledger.RefusedError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc


@research_app.command("resume")
def research_resume() -> None:
    """Clear the halt flag after a human has read the audit."""
    from padres_analytics.research import ledger
    from padres_analytics.storage.db import connect

    with connect() as conn:
        ledger.resume(conn)


@lab_app.command("import-trade-lab")
def lab_import_trade_lab(
    db: Path = typer.Option(..., "--db", help="Trade Lab DuckDB file, opened read-only."),
) -> None:
    """Copy the Trade Lab's contract, payroll, prospect and draft tables, dated."""
    import duckdb

    from padres_analytics.storage.db import connect
    from padres_analytics.study import rights_import

    configure_logging()
    try:
        with connect() as conn:
            out = rights_import.import_trade_lab(conn, db)
    except (rights_import.RightsImportError, duckdb.Error, OSError) as exc:
        typer.echo(f"Refused: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(json.dumps(out, sort_keys=True, default=str))


@lab_app.command("import-transactions")
def lab_import_transactions(
    db: Path = typer.Option(..., "--db", help="Trade Lab DuckDB file, opened read-only."),
) -> None:
    """Backfill league transaction legs from the Trade Lab, 2010 on, dated."""
    import duckdb

    from padres_analytics.ingest import league_transactions as lt
    from padres_analytics.storage.db import connect

    configure_logging()
    try:
        with connect() as conn:
            out = lt.import_from_trade_lab(conn, db)
    except (lt.LegsError, duckdb.Error, OSError) as exc:
        typer.echo(f"Refused: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(json.dumps(out, sort_keys=True))


@lab_app.command("load-transactions")
def lab_load_transactions(
    start: str | None = typer.Option(None, "--start", help="YYYY-MM-DD"),
    end: str | None = typer.Option(None, "--end", help="YYYY-MM-DD, default today."),
    days: int | None = typer.Option(None, "--days", help="Load the trailing N days instead."),
) -> None:
    """Load league-wide transaction legs from the Stats API in windows."""
    from padres_analytics.ingest import league_transactions as lt
    from padres_analytics.ingest.mlb_api import MlbStatsClient
    from padres_analytics.storage.db import connect

    configure_logging()
    stop = date.fromisoformat(end) if end else date.today()
    if (start is None) == (days is None):
        typer.echo("Refused: give exactly one of --start and --days", err=True)
        raise typer.Exit(2)
    first = date.fromisoformat(start) if start else stop - timedelta(days=days or 0)
    try:
        with connect() as conn, MlbStatsClient() as client:
            out = lt.load_window_range(conn, first, stop, client)
    except lt.LegsError as exc:
        typer.echo(f"Refused: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(json.dumps(out, sort_keys=True))
    if out["failed"]:
        raise typer.Exit(2)


@lab_app.command("transactions-check")
def lab_transactions_check() -> None:
    """Run the five league transaction checks. Writes nothing."""
    from padres_analytics.ingest import league_transactions as lt
    from padres_analytics.storage.db import connect

    with connect(read_only=True) as conn:
        out = lt.check(conn)
    typer.echo(json.dumps(out, sort_keys=True, indent=2))
    if out["fail"]:
        raise typer.Exit(1)


@lab_app.command("provenance")
def lab_provenance(
    max_age_days: int | None = typer.Option(None, "--max-age-days", help="Flag older coverage."),
) -> None:
    """Latest run per source with coverage, counts, checks and flags. Writes nothing."""
    from padres_analytics.ingest.runs import report
    from padres_analytics.storage.db import connect

    with connect(read_only=True) as conn:
        out = report(conn, max_age_days)
    typer.echo(json.dumps(out, sort_keys=True, indent=2))
    if out["fail"]:
        raise typer.Exit(1)


@lab_app.command("hitter-packet")
def lab_hitter_packet(
    season: int = typer.Argument(..., help="Season year."),
    as_of: str = typer.Argument(..., help="Last day of evidence allowed, YYYY-MM-DD."),
    out: Path = typer.Option(..., "--out", help="Private JSON file to write."),
    prevalence: float = typer.Option(
        0.05, "--prevalence", help="Assumed share of hitters who change. Watchlist odds only."
    ),
    record_to: Path | None = typer.Option(
        None, "--record", help="Private folder of the forecast record to append to."
    ),
) -> None:
    """Private evidence on each hitter and the claim it allows. Reads the store, alerts nobody."""
    from padres_analytics.storage.db import connect
    from padres_analytics.study.forecast_ledger import Ledger, LedgerError
    from padres_analytics.study.hitter_packet import hitter_packet, record, sha256_file

    now = datetime.now(UTC)
    sha = sha256_file(DUCKDB_PATH)
    with connect(read_only=True) as conn:
        packet = hitter_packet(
            conn,
            season,
            date.fromisoformat(as_of),
            prevalence=prevalence,
            snapshot_sha256=sha,
            made_at=now,
        )
    out.write_text(json.dumps(packet, indent=1, default=str), "utf-8")
    for h in packet["hitters"]:
        typer.echo(f"{h['name']} ({h['pa']} PA): {h['claim']}")
    if packet["not_batted"]:
        typer.echo(f"{len(packet['not_batted'])} on the roster had not batted: no forecast.")
    if record_to is None:
        return
    ledger = Ledger(record_to, "real")
    try:
        kept = record(ledger, packet, now)
        head = ledger.head()
    except LedgerError as exc:
        typer.echo(
            f"The page was written, but its forecasts were NOT all recorded: {exc}", err=True
        )
        raise typer.Exit(1) from exc
    typer.echo(f"{kept} hitters on record in {ledger.path}. Note this elsewhere: {head}")


@lab_app.command("grade-forecasts")
def lab_grade_forecasts(
    record_to: Path = typer.Option(..., "--record", help="Private folder of the forecast record."),
    through: str = typer.Option(..., "--through", help="Last day whose games count, YYYY-MM-DD."),
) -> None:
    """Grade recorded hitter forecasts that are due. Reads the store, appends to the record."""
    from padres_analytics.storage.db import connect
    from padres_analytics.study.forecast_grading import GradingError, grade_due
    from padres_analytics.study.forecast_ledger import Ledger, LedgerError
    from padres_analytics.study.hitter_packet import sha256_file

    now, ledger = datetime.now(UTC), Ledger(record_to, "real")
    sha = sha256_file(DUCKDB_PATH)
    try:
        with connect(read_only=True) as conn:
            out = grade_due(ledger, conn, date.fromisoformat(through), sha, now)
    except GradingError as exc:
        typer.echo(f"Nothing was graded: {exc}", err=True)
        raise typer.Exit(1) from exc
    except LedgerError as exc:
        typer.echo(f"Grading stopped partway: {exc}", err=True)
        raise typer.Exit(1) from exc
    typer.echo(json.dumps({**out, "record": ledger.report(now), "head": ledger.head()}, indent=2))
    if out["refused"]:
        raise typer.Exit(1)


@lab_app.command("absence-check")
def lab_absence_check(
    as_of: str | None = typer.Option(None, "--as-of", help="YYYY-MM-DD, default today."),
) -> None:
    """Classification coverage and anomalies for absence episodes. Writes nothing."""
    from padres_analytics.storage.db import connect
    from padres_analytics.study import absence

    with connect(read_only=True) as conn:
        out = absence.check(conn, date.fromisoformat(as_of) if as_of else date.today())
    typer.echo(json.dumps(out, sort_keys=True, indent=2))
    if out["fail"]:
        raise typer.Exit(1)


@lab_app.command("rights-holder")
def lab_rights_holder(
    as_of: str | None = typer.Option(None, "--as-of", help="YYYY-MM-DD, default today."),
    player: int | None = typer.Option(None, "--player", help="One MLB player id."),
) -> None:
    """Who holds each player's rights on a date. Writes nothing."""
    from padres_analytics.ingest.league_transactions import basis_note
    from padres_analytics.storage.db import connect
    from padres_analytics.study import rights_holder

    day = date.fromisoformat(as_of) if as_of else date.today()
    with connect(read_only=True) as conn:
        if player is None:
            out = rights_holder.check(conn, day)
        else:
            held = rights_holder.resolve(conn, day, "dated").get(
                player, {"state": "unknown", "team_id": None, "evidence": "none"}
            )
            out = {**basis_note(conn, day, "dated"), **held}
    typer.echo(json.dumps(out, sort_keys=True, indent=2, default=str))


@lab_app.command("provenance-backfill")
def lab_provenance_backfill(
    apply: bool = typer.Option(False, "--apply", help="Write the values; default only counts."),
) -> None:
    """Record coverage for old runs of seasons that had closed before the run."""
    from padres_analytics.ingest.runs import backfill_coverage
    from padres_analytics.storage.db import connect

    with connect(read_only=not apply) as conn:
        typer.echo(json.dumps(backfill_coverage(conn, apply), sort_keys=True, indent=2))


@lab_app.command("pa-check")
def lab_pa_check(
    season: int = typer.Option(..., "--season"),
    through: str | None = typer.Option(None, "--through", help="YYYY-MM-DD"),
) -> None:
    """Game coverage, duplicates and official-total reconciliation for one season."""
    from padres_analytics.storage.db import connect
    from padres_analytics.study import plate_appearances

    with connect(read_only=True) as conn:
        out = plate_appearances.check(
            conn, season, date.fromisoformat(through) if through else None
        )
    typer.echo(json.dumps(out, sort_keys=True, indent=2))
    if out["fail"]:
        raise typer.Exit(1)


@lab_app.command("rehearse-forecast")
def lab_rehearse_forecast(
    out: Path | None = typer.Option(None, "--out", help="Also write the JSON report here."),
    season: list[int] = typer.Option(
        [], "--season", help="Repeat to pick seasons; default is the registered 2016-2025 set."
    ),
    credit: str = typer.Option(
        "raw", "--credit", help="raw (registered default) or six (only the six wOBA events)."
    ),
    question: str | None = typer.Option(
        None, "--question", help="Store the power figures against this lab question ID."
    ),
) -> None:
    """Exploratory 30-day forecast rehearsal on completed seasons. Registers nothing."""
    from padres_analytics.ingest.runs import record_run
    from padres_analytics.storage.db import connect
    from padres_analytics.study import forecast_rehearsal

    configure_logging()
    if credit not in forecast_rehearsal.CREDITS:
        typer.echo(f"refused: --credit must be one of {forecast_rehearsal.CREDITS}", err=True)
        raise typer.Exit(2)
    seasons = tuple(sorted(set(season))) or forecast_rehearsal.SEASONS
    with connect() as conn, record_run(conn, "lab/forecast-rehearsal") as run:
        report = forecast_rehearsal.rehearse(conn, seasons, credit)
        run["rows_written"] = 0
        run["source_version"] = f"league_plate_appearances credit={credit}"
        run["counts"] = report["attrition"]
        run["checks"] = {
            "seasons_all_run": {
                "ok": not report["seasons_refused"],
                "detail": json.dumps(report["seasons_refused"]) or "all seasons ran",
            }
        }
        run["content_sha256"] = report["plan_sha256"]
        if question and not report["seasons_refused"]:
            from padres_analytics.study import questions

            if questions.latest(conn, question) is None:
                typer.echo(f"refused: no question {question}", err=True)
                raise typer.Exit(2)
            report["rehearsal_id"] = forecast_rehearsal.record(conn, question, report)
    text = json.dumps(report, sort_keys=True, indent=2)
    if out:
        out.write_text(text + "\n", encoding="utf-8")
    typer.echo(text)
    if report["seasons_refused"]:
        raise typer.Exit(1)


@lab_app.command("freeze-availability")
def lab_freeze_availability(
    on: str | None = typer.Option(None, "--date", help="Game date, default today."),
) -> None:
    """Freeze pregame reliever availability from what the lab has observed right now."""
    from datetime import date as _date
    from datetime import datetime as _dt

    from padres_analytics.ingest.runs import record_run
    from padres_analytics.storage.db import connect
    from padres_analytics.study import availability

    configure_logging()
    now = _dt.now()
    day = _date.fromisoformat(on) if on else now.date()
    with connect() as conn, record_run(conn, "lab/availability-freeze") as run:
        try:
            out = availability.freeze(conn, day, now)
        except availability.HindsightError as exc:
            typer.echo(f"refused: {exc}", err=True)
            raise typer.Exit(2) from exc
        run["rows_written"] = out["rows"]
        run["counts"] = {"clubs": out["clubs"], "rows": out["rows"]}
        run["checks"] = {
            "all_clubs_verified": {
                "ok": not out["unverified"],
                "detail": f"unverified clubs: {out['unverified']}" if out["unverified"] else "ok",
            }
        }
        run["coverage_through"] = day
    typer.echo(json.dumps(out, sort_keys=True))
    if out["unverified"]:
        raise typer.Exit(1)


@lab_app.command("load-milb")
def lab_load_milb(
    season: int | None = typer.Option(None, "--season", help="Whole season to today."),
    start: str | None = typer.Option(None, "--start"),
    end: str | None = typer.Option(None, "--end"),
    days: int | None = typer.Option(None, "--days", help="The last N days before today."),
) -> None:
    """Load daily minor-league lines for every affiliated club. Give one way to pick dates."""
    from datetime import date as _date
    from datetime import timedelta as _td

    from padres_analytics.ingest import milb_daily
    from padres_analytics.ingest.mlb_api import MlbStatsClient
    from padres_analytics.storage.db import connect

    configure_logging()
    today = _date.today()
    if sum(x is not None for x in (season, start, days)) != 1:
        typer.echo("give exactly one of --season, --start (with --end) or --days", err=True)
        raise typer.Exit(2)
    if season is not None:
        lo, hi = _date(season, 3, 1), min(_date(season, 11, 30), today - _td(days=1))
    elif days is not None:
        lo, hi = today - _td(days=days), today - _td(days=1)
    else:
        lo = _date.fromisoformat(str(start))
        hi = _date.fromisoformat(end) if end else today - _td(days=1)
    try:
        with connect() as conn, MlbStatsClient(politeness_delay=0.5) as client:
            out = milb_daily.load_range(conn, lo, hi, client)
    except milb_daily.MilbError as exc:
        typer.echo(f"refused: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(json.dumps(out, sort_keys=True, default=str))
    if out["failed"]:
        raise typer.Exit(1)


@lab_app.command("milb-check")
def lab_milb_check(
    season: int = typer.Option(..., "--season"),
    gamelog: bool = typer.Option(
        False, "--gamelog", help="If the season totals fail, judge disputed players by game log."
    ),
) -> None:
    """Coverage, reconciliation, outs and membership gates for one minor-league season."""
    from padres_analytics.ingest import milb_daily
    from padres_analytics.ingest.mlb_api import MlbStatsClient
    from padres_analytics.storage.db import connect

    configure_logging()
    with connect(read_only=True) as conn, MlbStatsClient(politeness_delay=0.5) as client:
        out = milb_daily.check(conn, client, season, gamelog)
    typer.echo(json.dumps(out, sort_keys=True, indent=2, default=str))
    if out["fail"]:
        raise typer.Exit(1)


@lab_app.command("milb-fill")
def lab_milb_fill(
    season: int = typer.Option(..., "--season"),
    write: bool = typer.Option(False, "--write", help="Store the lines; default is a dry run."),
    repair: bool = typer.Option(
        False, "--repair", help="Also correct days the feed credited to one club of two."
    ),
) -> None:
    """Find, and with --write store, game-log lines for player days the daily feed dropped."""
    from padres_analytics.ingest import milb_daily
    from padres_analytics.ingest.mlb_api import MlbStatsClient
    from padres_analytics.storage.db import connect

    configure_logging()
    with connect(read_only=True) as conn, MlbStatsClient(politeness_delay=0.5) as client:
        plan = milb_daily.plan_fill(conn, client, season, repair)
    out: dict[str, object] = {"season": season, "would_add": milb_daily.summarize_plan(plan)}
    if write:
        with connect() as conn:
            out["written"] = milb_daily.fill_from_game_logs(conn, None, season, plan=plan)["added"]
    typer.echo(json.dumps(out, sort_keys=True, indent=2))


@lab_app.command("memo-new")
def lab_memo_new(path: Path = typer.Argument(...)) -> None:
    """Write a blank editor memo. Refuses to overwrite a file."""
    from padres_analytics.study import memo

    if path.exists():
        typer.echo(f"refused: {path} exists", err=True)
        raise typer.Exit(2)
    path.write_text(memo.template(), encoding="utf-8")


@lab_app.command("memo-check")
def lab_memo_check(path: Path = typer.Argument(..., exists=True)) -> None:
    """Return an editor memo that is incomplete, causal without a design, or over a page."""
    from padres_analytics.study import memo

    problems = memo.check(path.read_text(encoding="utf-8"))
    for problem in problems:
        typer.echo(problem)
    if problems:
        raise typer.Exit(1)
    typer.echo("memo passes")


@lab_app.command("consent-record")
def lab_consent_record(
    player_id: int = typer.Option(..., "--player-id"),
    term: str = typer.Option(
        ..., "--term", help="no_trade, ten_and_five, waiver_rights, other_veto"
    ),
    state: str = typer.Option(
        ..., "--state", help="unknown, confirmed_none, confirmed_present, disputed"
    ),
    source: str = typer.Option(..., "--source", help="Named source for the entry."),
    evidence: str = typer.Option("", "--evidence", help="Quote, link or figure with its date."),
    valid_through: str | None = typer.Option(None, "--valid-through", help="ISO date."),
) -> None:
    """Record one sourced consent entry. Confirmed states need a source and evidence."""
    from datetime import date as _date

    from padres_analytics.storage.db import connect
    from padres_analytics.study import consent

    configure_logging()
    until = _date.fromisoformat(valid_through) if valid_through else None
    try:
        with connect() as conn:
            out = consent.record(conn, player_id, term, state, source, evidence, until)
    except consent.ConsentError as exc:
        typer.echo(f"refused: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(json.dumps(out, sort_keys=True))


@lab_app.command("consent-import")
def lab_consent_import(path: Path = typer.Argument(..., exists=True)) -> None:
    """Record every row of a CSV or none: player_id,term_kind,state,source,evidence,until."""
    from padres_analytics.storage.db import connect
    from padres_analytics.study import consent

    configure_logging()
    try:
        with connect() as conn:
            out = consent.import_csv(conn, path)
    except consent.ConsentError as exc:
        typer.echo(f"refused: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(json.dumps(out, sort_keys=True))


@lab_app.command("consent-derive")
def lab_consent_derive(
    trade_lab_db: Path = typer.Option(..., "--db", help="Trade Lab DuckDB file, opened read-only."),
) -> None:
    """Record ten_and_five as confirmed_none for players under 9.5 years of service."""
    from padres_analytics.ingest.runs import record_run
    from padres_analytics.storage.db import connect
    from padres_analytics.study import consent

    configure_logging()
    if not trade_lab_db.exists():
        typer.echo(f"refused: no Trade Lab database at {trade_lab_db}", err=True)
        raise typer.Exit(2)
    with connect() as conn, record_run(conn, "lab/consent-derive") as run:
        out = consent.derive_ten_and_five(conn, trade_lab_db)
        run["rows_written"] = out["recorded"]
        run["counts"] = out
        run["source_version"] = f"{trade_lab_db.name} {trade_lab_db.stat().st_size} bytes"
    typer.echo(json.dumps(out, sort_keys=True))


@lab_app.command("consent-summary")
def lab_consent_summary() -> None:
    """Players per term and consent state now, entries by source and expired entries."""
    from datetime import datetime as _dt

    from padres_analytics.storage.db import connect
    from padres_analytics.study import consent

    configure_logging()
    with connect(read_only=True) as conn:
        typer.echo(json.dumps(consent.summary(conn, _dt.now()), sort_keys=True, indent=2))


@lab_app.command("question-add")
def lab_question_add(path: Path = typer.Argument(..., exists=True)) -> None:
    """Propose a question from a JSON file of its fields. Refuses an incomplete proposal."""
    from padres_analytics.storage.db import connect
    from padres_analytics.study import questions

    configure_logging()
    try:
        with connect() as conn:
            qid = questions.propose(conn, json.loads(path.read_text()))
    except questions.QuestionError as exc:
        typer.echo(f"refused: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(qid)


@lab_app.command("question-revise")
def lab_question_revise(
    question_id: str = typer.Argument(...),
    path: Path = typer.Argument(..., exists=True, help="JSON of the fields to change."),
) -> None:
    """Append a revision to a question. Illegal state moves are refused."""
    from padres_analytics.storage.db import connect
    from padres_analytics.study import questions

    configure_logging()
    try:
        with connect() as conn:
            rev = questions.revise(conn, question_id, json.loads(path.read_text()))
    except questions.QuestionError as exc:
        typer.echo(f"refused: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(f"{question_id} revision {rev}")


@lab_app.command("question-search")
def lab_question_search(
    player_id: int | None = typer.Option(None, "--player-id"),
    club_id: int | None = typer.Option(None, "--club-id"),
    mechanism: str | None = typer.Option(None, "--mechanism"),
) -> None:
    """Newest revision of every question matching the given player, club and mechanism."""
    from padres_analytics.storage.db import connect
    from padres_analytics.study import questions

    configure_logging()
    with connect(read_only=True) as conn:
        for q in questions.search(conn, player_id, club_id, mechanism):
            typer.echo(f"{q['question_id']} r{q['revision']} {q['state']}: {q['decision']}")


@lab_app.command("question-queue")
def lab_question_queue(slots: int = typer.Option(3, "--slots")) -> None:
    """Order today's schedulable questions and log why each was taken or waited."""
    from padres_analytics.storage.db import connect
    from padres_analytics.study import questions

    configure_logging()
    with connect() as conn:
        out = questions.queue(conn, slots=slots)
    typer.echo(json.dumps(out, sort_keys=True, indent=2))


@lab_app.command("decision-open")
def lab_decision_open(path: Path = typer.Argument(..., exists=True)) -> None:
    """Open a decision record from a cutoff JSON file."""
    from padres_analytics.storage.db import connect
    from padres_analytics.study import decisions

    configure_logging()
    try:
        with connect() as conn:
            out = decisions.open_decision(conn, json.loads(path.read_text()))
    except decisions.DecisionError as exc:
        typer.echo(f"refused: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(json.dumps(out, sort_keys=True))


@lab_app.command("decision-add")
def lab_decision_add(
    decision_id: str = typer.Argument(...),
    section: str = typer.Argument(..., help="forecast, verdict or resolution"),
    path: Path = typer.Argument(..., exists=True),
) -> None:
    """Append a forecast, verdict or resolution to a decision."""
    from padres_analytics.storage.db import connect
    from padres_analytics.study import decisions

    configure_logging()
    try:
        with connect() as conn:
            out = decisions.add_section(conn, decision_id, section, json.loads(path.read_text()))
    except decisions.DecisionError as exc:
        typer.echo(f"refused: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(json.dumps(out, sort_keys=True))


@lab_app.command("decision-invalidate")
def lab_decision_invalidate(
    decision_id: str = typer.Argument(...),
    reason: str = typer.Argument(..., help="transaction, correction, role_change, expired_source"),
    detail: str = typer.Option(..., "--detail"),
) -> None:
    """Invalidate a decision. The original call stays in its earlier revisions."""
    from padres_analytics.storage.db import connect
    from padres_analytics.study import decisions

    configure_logging()
    try:
        with connect() as conn:
            rev = decisions.invalidate(conn, decision_id, reason, detail)
    except decisions.DecisionError as exc:
        typer.echo(f"refused: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(f"{decision_id} revision {rev} invalidated")


@lab_app.command("decision-link")
def lab_decision_link(
    decision_id: str = typer.Argument(...),
    kind: str = typer.Argument(..., help="roster_board, dossier, scorecard, article"),
    ref: str = typer.Argument(...),
) -> None:
    """Record where a decision ID appears."""
    from padres_analytics.storage.db import connect
    from padres_analytics.study import decisions

    configure_logging()
    try:
        with connect() as conn:
            decisions.link(conn, decision_id, kind, ref)
    except decisions.DecisionError as exc:
        typer.echo(f"refused: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo("linked")


@lab_app.command("decision-check")
def lab_decision_check(decision_id: str | None = typer.Option(None, "--id")) -> None:
    """List unresolved decisions that expired or cite corrected evidence; with --id, show one."""
    from padres_analytics.storage.db import connect
    from padres_analytics.study import decisions

    configure_logging()
    with connect(read_only=True) as conn:
        out = decisions.show(conn, decision_id) if decision_id else decisions.check(conn)
    typer.echo(json.dumps(out, sort_keys=True, indent=2, default=str))


@lab_app.command("scorecard-load")
def lab_scorecard_load(
    table: str = typer.Argument(..., help="scored, agent_runs or journalism"),
    path: Path = typer.Argument(..., exists=True),
) -> None:
    """Load a CSV into a scorecard table, all rows or none."""
    from padres_analytics.storage.db import connect
    from padres_analytics.study import scorecards

    configure_logging()
    try:
        with connect() as conn:
            n = scorecards.load_csv(conn, table, path)
    except scorecards.ScorecardError as exc:
        typer.echo(f"refused: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(f"{n} rows loaded into {table}")


@lab_app.command("scorecard")
def lab_scorecard(
    which: str = typer.Argument(..., help="baseball, agents or journalism"),
    set_id: str | None = typer.Option(None, "--set"),
    baseline: str | None = typer.Option(None, "--baseline"),
) -> None:
    """Print one of the three scorecards. Baseball needs --set and --baseline."""
    from padres_analytics.storage.db import connect
    from padres_analytics.study import scorecards

    configure_logging()
    try:
        with connect(read_only=True) as conn:
            if which == "baseball":
                if not (set_id and baseline):
                    raise scorecards.ScorecardError("baseball needs --set and --baseline")
                out = scorecards.baseball(conn, set_id, baseline)
            elif which == "agents":
                out = scorecards.agents(conn)
            elif which == "journalism":
                out = scorecards.journalism(conn)
            else:
                raise scorecards.ScorecardError("which must be baseball, agents or journalism")
    except scorecards.ScorecardError as exc:
        typer.echo(f"refused: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(json.dumps(out, sort_keys=True, indent=2, default=str))


@lab_app.command("change-freeze")
def lab_change_freeze(
    path: Path = typer.Argument(..., exists=True),
    reason: str | None = typer.Option(None, "--reason", help="Required to change a frozen field."),
) -> None:
    """Freeze a production change from a JSON file of its fields."""
    from padres_analytics.storage.db import connect
    from padres_analytics.study import scorecards

    configure_logging()
    try:
        with connect() as conn:
            out = scorecards.freeze_change(conn, json.loads(path.read_text()), reason)
    except scorecards.ScorecardError as exc:
        typer.echo(f"refused: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(json.dumps(out, sort_keys=True))


@lab_app.command("change-gate")
def lab_change_gate(
    change_id: str = typer.Argument(...),
    gate: str = typer.Argument(..., help="replication, editor_review or input_valid"),
    ok: bool = typer.Argument(...),
    evidence: str = typer.Option(..., "--evidence"),
) -> None:
    """Record a human or data gate for a frozen change."""
    from padres_analytics.storage.db import connect
    from padres_analytics.study import scorecards

    configure_logging()
    try:
        with connect() as conn:
            scorecards.record_gate(conn, change_id, gate, ok, evidence)
    except scorecards.ScorecardError as exc:
        typer.echo(f"refused: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo("recorded")


@lab_app.command("change-evaluate")
def lab_change_evaluate(change_id: str = typer.Argument(...)) -> None:
    """Hold, revert or promote_eligible for a frozen change. Never promotes anything."""
    from padres_analytics.storage.db import connect
    from padres_analytics.study import scorecards

    configure_logging()
    try:
        with connect(read_only=True) as conn:
            out = scorecards.evaluate(conn, change_id)
    except scorecards.ScorecardError as exc:
        typer.echo(f"refused: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(json.dumps(out, sort_keys=True, indent=2, default=str))


@contextlib.contextmanager
def _release_connection() -> Iterator[duckdb.DuckDBPyConnection]:
    """A write connection with Trade Lab attached and the crosswalk views created."""
    from padres_analytics.storage.db import attach_trades, connect
    from padres_analytics.storage.history import create_views

    with connect() as conn:
        attach_trades(conn)
        create_views(conn, temporary=True)
        yield conn


@lab_app.command("release-check")
def lab_release_check(
    study_id: str = typer.Argument(...),
    requires: str = typer.Option("", "--requires", help="Comma-separated check names, e.g. C6."),
    cross_source: bool = typer.Option(False, "--cross-source", help="Needs C1-C5 and the gate."),
    capability: list[str] = typer.Option([], "--capability", help="Repeat for each capability."),
    source: str | None = typer.Option(None, "--source", help="ID source of the cohort."),
    ids_file: Path | None = typer.Option(None, "--ids-file", help="One cohort ID per line."),
    field: list[str] = typer.Option([], "--field", help="table.column that must exist."),
    window: list[str] = typer.Option([], "--window", help="table.column=START:END (ISO dates)."),
) -> None:
    """Run the named join proofs on the pinned inputs and store the release. Takes minutes."""
    from datetime import date as _date

    from padres_analytics.storage.coverage import audit, can_support
    from padres_analytics.storage.history import run_checks
    from padres_analytics.study import release

    configure_logging()
    names = [n.strip() for n in requires.split(",") if n.strip()]
    if cross_source:
        names = list(dict.fromkeys([*names, *release.PERSON_CHECKS]))
    cohort = None
    if ids_file is not None:
        if source is None:
            typer.echo("refused: --ids-file needs --source", err=True)
            raise typer.Exit(2)
        ids = [ln.strip() for ln in ids_file.read_text().splitlines() if ln.strip()]
        cohort = {"source": source, "ids": ids}
    try:
        dates = {}
        for w in window:
            spec, span = w.split("=", 1)
            lo, hi = span.split(":", 1)
            dates[spec] = (_date.fromisoformat(lo), _date.fromisoformat(hi))
    except ValueError as exc:
        typer.echo(f"refused: --window must be table.column=START:END ({exc})", err=True)
        raise typer.Exit(2) from exc
    with _release_connection() as conn:
        statuses = (
            {r.name: r.status for r in run_checks(conn, tuple(names) or None)} if names else {}
        )
        wanted = [*capability, *([release.CROSS_SOURCE] if cross_source else [])]
        reports = audit(conn, checks=statuses)
        caps = {c: can_support(reports, c)[0] for c in wanted}
        row = conn.execute(
            "SELECT path FROM duckdb_databases() WHERE database_name = 'hist'"
        ).fetchone()
        pin = release.trade_lab_version(Path(row[0])) if row and row[0] else None
        try:
            out = release.release(conn, study_id, names, statuses, caps, capability, cohort,
                                  field, dates, cross_source, pin)  # fmt: skip
        except release.ReleaseError as exc:
            typer.echo(f"refused: {exc}", err=True)
            raise typer.Exit(2) from exc
    typer.echo(json.dumps(out, sort_keys=True, indent=2, default=str))
    raise typer.Exit(0 if out["verdict"] == "pass" else 1)


@lab_app.command("release-exception")
def lab_release_exception(
    study_id: str = typer.Argument(...),
    source: str = typer.Argument(...),
    source_id: str = typer.Argument(...),
    reason: str = typer.Option(..., "--reason"),
    by: str = typer.Option(..., "--by"),
) -> None:
    """Accept one excluded ID for a study. Refused unless the lookup shows it excluded."""
    from padres_analytics.study import release

    configure_logging()
    try:
        with _release_connection() as conn:
            release.accept_exception(conn, study_id, source, source_id, reason, by)
    except release.ReleaseError as exc:
        typer.echo(f"refused: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo("recorded")


@lab_app.command("release-show")
def lab_release_show(study_id: str = typer.Argument(...)) -> None:
    """The newest stored release for a study."""
    from padres_analytics.storage.db import connect
    from padres_analytics.study import release

    configure_logging()
    with connect(read_only=True) as conn:
        out = release.latest(conn, study_id)
    typer.echo(json.dumps(out, sort_keys=True, indent=2, default=str))


@lab_app.command("ops")
def lab_ops() -> None:
    """Snapshot and feed freshness, failed runs, research, oldest decision, drift, halt reasons."""
    from padres_analytics.storage.db import connect
    from padres_analytics.study import ops

    configure_logging()
    with connect(read_only=True) as conn:
        out = ops.metrics(conn)
    typer.echo(json.dumps(out, sort_keys=True, indent=2, default=str))
    raise typer.Exit(1 if out["halt"] else 0)


@lab_app.command("backup")
def lab_backup(out: Path = typer.Option(..., "--out", help="New or empty directory.")) -> None:
    """Write parquet copies of every irreplaceable table plus restore.sql and a manifest."""
    from padres_analytics.storage.db import connect
    from padres_analytics.study import ops

    configure_logging()
    try:
        with connect(read_only=True) as conn:
            info = ops.backup(conn, out)
    except ops.OpsError as exc:
        typer.echo(f"refused: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(json.dumps(info, sort_keys=True, indent=2))


@lab_app.command("restore-rehearsal")
def lab_restore_rehearsal(
    backup_dir: Path = typer.Argument(...),
    scratch: Path = typer.Option(..., "--scratch", help="A database path that does not exist."),
) -> None:
    """Restore a backup into a scratch database, compare to the manifest, store the result."""
    from padres_analytics.storage.db import connect
    from padres_analytics.study import ops

    configure_logging()
    try:
        result = ops.rehearse_restore(backup_dir, scratch)
    except ops.OpsError as exc:
        typer.echo(f"refused: {exc}", err=True)
        raise typer.Exit(2) from exc
    with connect() as conn:
        result["rehearsal_id"] = ops.record_rehearsal(conn, backup_dir.resolve(), result)
    typer.echo(json.dumps(result, sort_keys=True, indent=2))
    raise typer.Exit(0 if result["verdict"] == "pass" else 1)


@lab_app.command("backup-run")
def lab_backup_run(
    root: Path = typer.Option(..., "--root", help="Directory that holds the dated backups."),
    keep: int = typer.Option(7, "--keep", min=1, help="Passing backups to keep."),
) -> None:
    """Back up, rehearse the restore, store the result and prune. For the scheduled job."""
    from padres_analytics.storage.db import connect
    from padres_analytics.study import ops

    configure_logging()
    try:
        out = ops.scheduled_run(lambda: connect(read_only=True), connect, root, keep=keep)
    except ops.OpsError as exc:
        typer.echo(f"FAILED: {exc}", err=True)
        raise typer.Exit(1) from exc
    typer.echo(json.dumps(out, sort_keys=True, indent=2))
    raise typer.Exit(0 if out["verdict"] == "pass" else 1)


@lab_app.command("identity-allow")
def lab_identity_allow(
    reviewer: str = typer.Option(..., "--reviewer", help="Name recorded in every reason."),
    write: bool = typer.Option(False, "--write", help="Insert the entries; default is a dry run."),
) -> None:
    """Match the unmapped IDs in C2, C3 and C4 to rules and, with --write, allowlist them."""
    from padres_analytics.storage.history import run_checks
    from padres_analytics.study import identity_allow

    configure_logging()
    with _release_connection() as conn:
        out = identity_allow.plan(conn)
        report: dict[str, object] = {"counts": out["counts"], "unmatched": out["unmatched"]}
        if write:
            if out["unmatched"]:
                typer.echo(json.dumps(report, indent=2, sort_keys=True))
                typer.echo("refused: IDs match no rule; nothing written", err=True)
                raise typer.Exit(2)
            try:
                report["write"] = identity_allow.write(conn, out["entries"], reviewer)
            except identity_allow.IdentityError as exc:
                typer.echo(f"refused: {exc}", err=True)
                raise typer.Exit(2) from exc
            report["checks"] = {r.name: r.status for r in run_checks(conn, ("C2", "C3", "C4"))}
    typer.echo(json.dumps(report, indent=2, sort_keys=True))


@lab_app.command("identity-allow-ambiguous")
def lab_identity_allow_ambiguous(
    file: Path = typer.Argument(..., help="JSON list of kind, source, source_id, reason."),
    reviewer: str = typer.Option(..., "--reviewer", help="Name recorded in every reason."),
    write: bool = typer.Option(False, "--write", help="Store the entries; default is a dry run."),
    expect_c5: int | None = typer.Option(
        None, "--expect-c5", help="With --write, refuse unless C5 ends with this many rows."
    ),
) -> None:
    """Allowlist reviewed C5 ambiguities so the check stops listing them."""
    from padres_analytics.study import identity_allow

    configure_logging()
    try:
        entries = json.loads(file.read_text())
        with _release_connection() as conn:
            dry = identity_allow.allow_ambiguous(conn, entries, reviewer, write=False)
            if write and expect_c5 is not None and dry["c5_problems_after"] != expect_c5:
                raise identity_allow.IdentityError(
                    f"C5 would have {dry['c5_problems_after']} rows, expected {expect_c5}"
                )
            out = identity_allow.allow_ambiguous(conn, entries, reviewer, write=write)
    except identity_allow.IdentityError as exc:
        typer.echo(f"refused: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(json.dumps(out, indent=2, sort_keys=True))


@lab_app.command("identity-reject")
def lab_identity_reject(
    file: Path = typer.Argument(..., help="JSON list of player_id, claim, evidence."),
    reviewer: str = typer.Option(..., "--reviewer", help="Name recorded on every row."),
    write: bool = typer.Option(False, "--write", help="Store the rows; default is a dry run."),
    expect_c5: int | None = typer.Option(
        None, "--expect-c5", help="With --write, refuse unless C5 ends with this many rows."
    ),
) -> None:
    """Show, and with --write store, Lahman claims that name someone else's register person."""
    from padres_analytics.study import identity_reject

    configure_logging()
    try:
        rows = identity_reject.load(file)
        with _release_connection() as conn:
            out = identity_reject.apply(conn, rows, reviewer, write=write, expect_c5=expect_c5)
    except identity_reject.RejectError as exc:
        typer.echo(f"refused: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(json.dumps(out, indent=2, sort_keys=True))


@lab_app.command("rights-coverage")
def lab_rights_coverage(
    as_of: str | None = typer.Option(None, "--as-of", help="YYYY-MM-DD decision date."),
) -> None:
    """Show what the newest import covers for the Padres 40-man. Writes nothing."""
    from padres_analytics.storage.db import connect
    from padres_analytics.study import rights_import

    with connect(read_only=True) as conn:
        out = rights_import.coverage(conn, date.fromisoformat(as_of) if as_of else None)
    typer.echo(json.dumps(out, sort_keys=True, default=str, indent=2))


@roster_app.command("snapshot")
def roster_snapshot(roster_type: str = typer.Option("40Man", "--type")) -> None:
    """Capture today's roster as a new immutable snapshot."""
    from padres_analytics.ingest import roster_snapshots
    from padres_analytics.storage.db import connect

    configure_logging()
    try:
        with connect() as conn:
            info = roster_snapshots.capture(conn, roster_type=roster_type)
    except Exception as exc:
        typer.echo(f"Refused: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(json.dumps(info, sort_keys=True))


@roster_app.command("snapshot-all")
def roster_snapshot_all(
    roster_type: list[str] = typer.Option(
        ["40Man", "active"], "--type", help="Roster type; repeat for several."
    ),
) -> None:
    """Capture every club's rosters as new immutable snapshots."""
    from padres_analytics.ingest import roster_snapshots
    from padres_analytics.ingest.mlb_api import MlbApiError
    from padres_analytics.storage.db import connect

    configure_logging()
    try:
        with connect() as conn:
            out = roster_snapshots.capture_all(conn, tuple(roster_type))
    except MlbApiError as exc:
        typer.echo(f"Refused: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(json.dumps({"captured": len(out["captured"]), "failed": out["failed"]}))
    if out["failed"]:
        raise typer.Exit(2)


@roster_app.command("snapshots")
def roster_snapshots_list(
    limit: int = typer.Option(10, "--limit"),
    check: bool = typer.Option(False, "--check", help="Exit 1 when the newest is too old."),
    check_all: bool = typer.Option(False, "--check-all", help="Check every club and type."),
    max_age_hours: float = typer.Option(36.0, "--max-age-hours"),
) -> None:
    """List snapshots, or check that the newest is fresh."""
    from padres_analytics.ingest import roster_snapshots
    from padres_analytics.storage.db import connect

    with connect(read_only=True) as conn:
        if check_all:
            problems = roster_snapshots.check_all(conn, max_age_hours)
            if problems:
                typer.echo(json.dumps({"stale_or_missing": problems}))
                raise typer.Exit(1)
            typer.echo("fresh: every club and type")
            return
        if check:
            age = roster_snapshots.age_hours(conn)
            if age is None or age > max_age_hours:
                typer.echo(f"STALE: newest snapshot age {age} hours, limit {max_age_hours}")
                raise typer.Exit(1)
            typer.echo(f"fresh: {age:.1f} hours")
            return
        for row in roster_snapshots.listing(conn, limit):
            typer.echo(json.dumps(row, sort_keys=True))


@review_app.command("packet")
def review_packet(
    decision: str | None = typer.Option(None, "--decision"),
    revision: int = typer.Option(1, "--revision"),
    exam: str | None = typer.Option(None, "--exam"),
) -> None:
    """Print the blinded packet and its hash, rebuilt from stored records."""
    from padres_analytics.storage.db import connect
    from padres_analytics.study import review

    if (decision is None) == (exam is None):
        typer.echo("Pass exactly one of --decision or --exam.", err=True)
        raise typer.Exit(2)
    try:
        with connect(read_only=True) as conn:
            packet, target, owner = review.blinded_packet(
                conn, "decision" if decision else "exam", decision or exam or "", revision
            )
    except review.ReviewError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc
    typer.echo(
        json.dumps(
            {
                "packet_sha256": review.packet_sha(packet),
                "target_digest": target,
                "owner": owner or "unrecorded",
                "packet": packet,
            },
            sort_keys=True,
        )
    )


@review_app.command("assess")
def review_assess(path: Path) -> None:
    """Record an assessment of a blinded packet."""
    from padres_analytics.storage.db import connect
    from padres_analytics.study import review

    try:
        with connect() as conn:
            digest, owner = review.assess(conn, path.read_text(encoding="utf-8"))
    except (ValueError, OSError) as exc:
        typer.echo(f"Rejected: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(f"{digest} owner={owner or 'unrecorded'}")


@review_app.command("seal")
def review_seal(exam: str, path: Path) -> None:
    """Store held-out outcomes behind the read-once scoring call."""
    from padres_analytics.storage.db import connect
    from padres_analytics.study import review

    try:
        with connect() as conn:
            digest = review.seal(conn, exam, json.loads(path.read_text(encoding="utf-8")))
    except (ValueError, OSError) as exc:
        typer.echo(f"Rejected: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(f"sealed {digest}")


@review_app.command("score")
def review_score(
    exam: str,
    reviewer: str = typer.Option(..., "--reviewer"),
    lesson: str = typer.Option(..., "--lesson"),
) -> None:
    """Score a sealed exam. A second call is refused and logged."""
    from padres_analytics.storage.db import connect
    from padres_analytics.study import review

    try:
        with connect() as conn:
            report = review.score(conn, exam, reviewer, lesson)
    except (ValueError, OSError) as exc:
        typer.echo(f"Rejected: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(json.dumps(report, sort_keys=True, default=str))


@review_app.command("config")
def review_config(path: Path) -> None:
    """Record one agent-configuration run, or a later revision of it."""
    from padres_analytics.storage.db import connect
    from padres_analytics.study import review

    try:
        with connect() as conn:
            typer.echo(review.record_run(conn, path.read_text(encoding="utf-8")))
    except (ValueError, OSError) as exc:
        typer.echo(f"Rejected: {exc}", err=True)
        raise typer.Exit(2) from exc


@review_app.command("compare")
def review_compare() -> None:
    """Compare engine-only, one researcher and the full team on paired packets."""
    from padres_analytics.storage.db import connect
    from padres_analytics.study import review

    with connect(read_only=True) as conn:
        typer.echo(json.dumps(review.compare(conn), sort_keys=True))


@review_app.command("find")
def review_find(query: str, kind: str | None = typer.Option(None, "--kind")) -> None:
    """Find rejected, revised, retired or unemitted work with its reason."""
    from padres_analytics.storage.db import connect
    from padres_analytics.study import review

    with connect(read_only=True) as conn:
        for hit in review.find(conn, query, kind):
            typer.echo(json.dumps(hit, sort_keys=True))


@study_app.command("replay")
def study_replay(path: Path, out: Path = typer.Option(..., "--out")) -> None:
    """Compare paired private series simulations on frozen evidence."""
    from padres_analytics.study.replay import replay

    try:
        verdict = replay(path, out)
    except (ValueError, OSError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(verdict)
    if verdict == "blocked":
        raise typer.Exit(1)


@study_app.command("register")
def study_register(
    path: Path,
    study: list[str] = typer.Option([], "--study", help="Existing study ID to link."),
) -> None:
    """Record a replay packet and its verdict as an immutable decision revision."""
    import duckdb

    from padres_analytics.storage.db import connect
    from padres_analytics.study.registry import register

    try:
        with connect() as conn:
            digest, disposition = register(conn, path.read_text(encoding="utf-8"), study)
    except (ValueError, OSError, duckdb.Error) as exc:
        typer.echo(f"Rejected: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(f"{disposition} {digest}")
    if disposition == "blocked":
        raise typer.Exit(1)


@study_app.command("bullpen-packet")
def study_bullpen_packet(
    team: int = typer.Option(135, "--team"),
    as_of: str = typer.Option("", "--as-of", help="UTC cutoff, e.g. 2026-06-01T16:00:00Z"),
    games: str = typer.Option("", "--games", help="Comma-separated game_pk values."),
    vintage: str = typer.Option("live", "--vintage", help="live or retrospective"),
    proofs: Path | None = typer.Option(None, "--proofs", help="JSON of check ID to status."),
    out: Path | None = typer.Option(None, "--out"),
    verify: Path | None = typer.Option(None, "--verify", help="Check a stored packet."),
) -> None:
    """Freeze or verify the as-of pitching staff state for a decision."""
    import json

    import duckdb

    from padres_analytics.storage.db import connect
    from padres_analytics.study import bullpen

    try:
        with connect(read_only=True) as conn:
            if verify is not None:
                code, lines = bullpen.verify(conn, verify)
                for line in lines:
                    typer.echo(line)
                raise typer.Exit(code)
            if out is None or not as_of or not games:
                raise ValueError("--as-of, --games and --out are required to build")
            checks = json.loads(proofs.read_text(encoding="utf-8")) if proofs else {}
            packet = bullpen.build(
                conn, team, as_of, [int(g) for g in games.split(",")], vintage, checks
            )
            bullpen.write(out, packet)
    except (ValueError, OSError, duckdb.Error) as exc:
        typer.echo(f"Rejected: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(f"{bullpen.sha256(packet)} complete={packet['complete']}")


@study_app.command("simulate")
def study_simulate(
    packet: Path = typer.Option(..., "--packet"),
    model: Path = typer.Option(..., "--model"),
    options: Path = typer.Option(..., "--options"),
    policy: Path = typer.Option(..., "--policy"),
    out: Path = typer.Option(..., "--out"),
    case: str = typer.Option(..., "--case"),
    expires: str = typer.Option(..., "--expires"),
    seed: str = typer.Option(..., "--seed"),
    draws: int = typer.Option(2000, "--draws", min=2, max=100000),
    mode: str = typer.Option("synthetic", "--mode"),
    diagnostics: Path | None = typer.Option(None, "--diagnostics"),
) -> None:
    """Simulate paired bullpen alternatives into a replay input."""
    import json

    from padres_analytics.study import bullpen, series

    try:
        result, diag = series.replay_input(
            packet_bytes=packet.read_bytes(),
            model_raw=model.read_text(encoding="utf-8"),
            options_raw=options.read_text(encoding="utf-8"),
            policy=json.loads(policy.read_text(encoding="utf-8")),
            draws=draws,
            seed=seed,
            case_id=case,
            mode=mode,
            expires=expires,
        )
        series.write_replay(out, result)
        if diagnostics:
            bullpen.publish(diagnostics, bullpen.canonical(diag))
    except (ValueError, OSError) as exc:
        typer.echo(f"Rejected: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(f"wrote {out} exploratory")


@study_app.command("calibrate")
def study_calibrate(
    model: Path,
    table: Path,
    ledger: Path | None = typer.Option(None, "--ledger", help="Append one line per attempt."),
) -> None:
    """Check the series model against the benchmark on held-out series."""
    import json

    from padres_analytics.study import calibrate, series

    try:
        model_raw = model.read_text(encoding="utf-8")
        table_raw = table.read_text(encoding="utf-8")
        verdict = calibrate.calibrate(
            series.load_model(model_raw), json.loads(table_raw), table.parent
        )
    except (ValueError, KeyError, OSError) as exc:
        typer.echo(f"Rejected: {exc}", err=True)
        raise typer.Exit(2) from exc
    if ledger is not None:
        calibrate.append_ledger(ledger, verdict, model_raw, table_raw)
    typer.echo(json.dumps(verdict, sort_keys=True))
    if verdict["status"] != "passed":
        raise typer.Exit(1)


@study_app.command("usage-calibrate")
def study_usage_calibrate(
    test: str = typer.Option("2015-2019", "--test"),
    seed: str = typer.Option(..., "--seed"),
    per_season: int = typer.Option(400, "--per-season"),
    draws: int = typer.Option(1000, "--draws"),
    name: str = typer.Option(..., "--name"),
    second_look: bool = typer.Option(False, "--second-look"),
    ledger: Path | None = typer.Option(None, "--ledger"),
    attribution: str = typer.Option(
        "mound", "--attribution", help="mound, responsible, within or state"
    ),
    threshold: float = typer.Option(0.05, "--decision-threshold"),
) -> None:
    """Score per-pitcher rates against the league rate on held-out series, given realized usage."""
    from padres_analytics.storage.db import connect
    from padres_analytics.study import calibration_table as ct
    from padres_analytics.study import usage_model as um

    seasons = ct.parse_seasons(test)
    try:
        with connect(read_only=True) as conn:
            lines = um.load(conn, seasons)
            if attribution in ("responsible", "within", "state"):
                first = min(seasons) - 1 - um.WINDOW
                span = tuple(range(first, max(seasons) + 1))
                resp = ct.load_responsible(conn, span)
                entries = ct.load_entries(conn, span) if attribution == "state" else {}
        if attribution == "state":
            result = um.run_state(
                lines, resp, entries, seasons, seed, per_season, second_look, name, threshold
            )
        elif attribution == "within":
            result = um.run_within(
                lines, resp, seasons, seed, per_season, second_look, name, threshold
            )
        elif attribution == "responsible":
            result = um.run_responsible(
                lines, resp, seasons, seed, per_season, draws, second_look, name, threshold
            )
        elif attribution == "mound":
            result = um.run(lines, seasons, seed, per_season, draws, second_look, name)
        else:
            raise ValueError(f"unknown attribution {attribution!r}")
        if ledger is not None:
            um.append_ledger(ledger, result)
    except (ValueError, OSError) as exc:
        typer.echo(f"Rejected: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(json.dumps(result, indent=2, sort_keys=True))


@study_app.command("usage-reconcile")
def study_usage_reconcile(
    primary: Path = typer.Option(..., "--primary"),
    look: list[Path] = typer.Option(..., "--look"),
) -> None:
    """Apply the windows-disagree rule to a primary usage result and its second looks."""
    from padres_analytics.study import usage_model as um

    first = json.loads(primary.read_text(encoding="utf-8"))
    looks = [json.loads(p.read_text(encoding="utf-8")) for p in look]
    typer.echo(um.reconcile(first, looks))


@study_app.command("calibration-table")
def study_calibration_table(
    fit: str = typer.Option("2010-2019,2021-2022", "--fit"),
    test: str = typer.Option("2023-2025", "--test"),
    count: int = typer.Option(600, "--series"),
    seed: str = typer.Option(..., "--seed"),
    out: Path = typer.Option(..., "--out"),
    draws: int = typer.Option(1000, "--draws"),
    prior_outs: int = typer.Option(150, "--prior-outs"),
    slots: int = typer.Option(4, "--slots"),
) -> None:
    """Build the frozen fit model and held-out series table from Retrosheet play by play."""
    from padres_analytics.storage.db import connect
    from padres_analytics.study import calibration_table as ct

    try:
        with connect(read_only=True) as conn:
            files = ct.build(
                conn,
                ct.parse_seasons(fit),
                ct.parse_seasons(test),
                count,
                seed,
                prior_outs,
                slots,
                draws,
            )
        state = ct.write(out, files)
    except (ValueError, OSError) as exc:
        typer.echo(f"Rejected: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo(f"{state} {out} series={len(json.loads(files['table.json'])['series'])}")


@study_app.command("decisions")
def study_decisions(case: str | None = typer.Option(None, "--case")) -> None:
    """List decision revisions and whether each is still current."""
    from padres_analytics.storage.db import connect
    from padres_analytics.study.registry import decisions

    with connect(read_only=True) as conn:
        for d in decisions(conn, case):
            typer.echo(
                f"{d['case_id']} r{d['revision']} {d['disposition']} {d['selected']} "
                f"current={d['current']} assessment={d['assessment']} {','.join(d['reasons'])}"
            )


@study_app.command("run")
def study_run(
    subject: str = typer.Argument(..., help="Player MLBAM id, or a candidate id to study."),
    year: int = typer.Option(0, "--year", help="Season under study. Defaults to current."),
    as_of: str | None = typer.Option(None, "--date", help="Reference date (YYYY-MM-DD)."),
) -> None:
    """Walk a decomposition tree and freeze the dossier."""
    configure_logging()
    import contextlib

    from padres_analytics.storage.coverage import data_through
    from padres_analytics.storage.db import TradesDbNotFoundError, attach_trades, connect
    from padres_analytics.study import store as study_store
    from padres_analytics.study.trees import build_gap_study

    ref = date.fromisoformat(as_of) if as_of else _la_today()
    season = year or ref.year

    with connect() as conn:
        with contextlib.suppress(TradesDbNotFoundError):
            attach_trades(conn)

        player_id, candidate_id = _resolve_study_subject(conn, subject)
        if player_id is None:
            typer.echo(f"Error: could not resolve {subject!r} to a player.", err=True)
            raise typer.Exit(ERR)

        through = data_through(conn, season)
        if through and ref < through:
            typer.echo(
                f"Error: a study reads the whole {season} season, stored through {through}; "
                f"it cannot answer as of {ref}.",
                err=True,
            )
            raise typer.Exit(ERR)

        dossier = build_gap_study(conn, player_id, season, ref, candidate_id)
        study_store.save(conn, dossier)

        # A study joins the normal candidate path so it passes the same gates —
        # including the referee — as anything else that reaches the Board.
        from padres_analytics.detect.base import emit
        from padres_analytics.study.compose import candidate_from_dossier

        study_candidate = candidate_from_dossier(dossier)
        if study_candidate is not None:
            emit(conn, [study_candidate])

    typer.echo(f"\nStudy {dossier.study_id} — {dossier.subject_name} ({season})")
    typer.echo(f"{dossier.headline}\n")
    for node in dossier.nodes:
        mark = {"fired": "+", "quiet": ".", "insufficient": "?"}[node.verdict]
        typer.echo(f"  [{mark}] {node.question}")
        if node.finding:
            typer.echo(f"      {node.finding}")
        if node.reason:
            typer.echo(f"      (could not answer: {node.reason})")
    typer.echo(f"\n{dossier.summary()}")
    if study_candidate is not None:
        typer.echo(f"Composed card queued as candidate {study_candidate.candidate_id}")
        typer.echo(f"  render with: pad render {study_candidate.candidate_id}")
    else:
        typer.echo("Not enough steps fired to compose a card — dossier saved for reference.")


def _resolve_study_subject(conn: object, subject: str) -> tuple[int | None, str | None]:
    """Resolve a CLI argument to (player_id, candidate_id)."""
    if subject.isdigit():
        return int(subject), None
    row = conn.execute(  # type: ignore[attr-defined]
        "SELECT facts_json FROM stat_candidates WHERE candidate_id = ?", [subject]
    ).fetchone()
    if row is None:
        return None, None
    facts = json.loads(row[0]) if isinstance(row[0], str) else row[0]
    inner = facts.get("facts", {}) if isinstance(facts, dict) else {}
    pid = inner.get("player_id") or inner.get("padre_player_id")
    return (int(pid) if pid else None), subject


@study_app.command("list")
def study_list(limit: int = typer.Option(20, "--limit")) -> None:
    """List recent studies."""
    configure_logging()
    from padres_analytics.storage.db import connect
    from padres_analytics.study import store as study_store

    with connect(read_only=True) as conn:
        rows = study_store.recent(conn, limit)
    if not rows:
        typer.echo("No studies yet. Run 'pad study run <player_id>'.")
        return
    for study_id, name, tree, ref, status in rows:
        typer.echo(f"  {study_id}  {ref}  {name:22} {tree:12} {status}")


@study_app.command("show")
def study_show(study_id: str = typer.Argument(..., help="Study id.")) -> None:
    """Print a stored dossier as JSON — the corpus any narrative is audited against."""
    configure_logging()
    from padres_analytics.storage.db import connect
    from padres_analytics.study import store as study_store

    with connect(read_only=True) as conn:
        dossier = study_store.load(conn, study_id)
    if dossier is None:
        typer.echo(f"No study {study_id!r}.", err=True)
        raise typer.Exit(ERR)
    typer.echo(json.dumps(dossier.audit_corpus(), indent=2, default=str))


@ingest_app.command("league-events")
def ingest_league_events_cmd(
    season: int = typer.Option(0, "--season", help="Season year. Defaults to current."),
    group: str = typer.Option(
        "batter_pitches",
        "--group",
        help="Which event table to fill: batter_pitches | batted_balls | all.",
    ),
    min_pa: int = typer.Option(100, "--min-pa", help="Plate-appearance floor for 'qualified'."),
    delay: float = typer.Option(1.5, "--delay", help="Seconds between players."),
    limit: int | None = typer.Option(None, "--limit", help="Stop after N fetched (trial run)."),
    fresh_through: str | None = typer.Option(
        None, "--fresh-through", help="Skip players whose data already reaches this date."
    ),
    force: bool = typer.Option(False, "--force", help="Refetch everyone, ignoring freshness."),
) -> None:
    """Fill faced-pitch data league-wide — the population split claims compare against.

    Throttled and resumable: an interrupted run picks up where it stopped, and
    re-running skips whatever is already current. Expect roughly a second per
    player plus the delay, so a few hundred hitters is a slow trickle rather
    than a burst against a public service.
    """
    configure_logging()
    from padres_analytics.ingest.statcast_events import LEAGUE_GROUPS, ingest_league_events
    from padres_analytics.storage.db import connect
    from padres_analytics.storage.schemas import initialize

    ref_season = season or _default_season()
    cutoff = None if force else (date.fromisoformat(fresh_through) if fresh_through else None)

    groups = list(LEAGUE_GROUPS) if group == "all" else [group]
    unknown = [g for g in groups if g not in LEAGUE_GROUPS]
    if unknown:
        typer.echo(
            f"Error: unknown group(s) {unknown}. Choose from {sorted(LEAGUE_GROUPS)} or 'all'.",
            err=True,
        )
        raise typer.Exit(ERR)

    typer.echo(
        f"League backfill: season {ref_season}, groups {groups}, "
        f"min {min_pa} PA, {delay}s between players."
    )
    if cutoff:
        typer.echo(f"Skipping players already current through {cutoff}.")

    with connect(migrate=True) as conn:
        initialize(conn)
        for name in groups:
            typer.echo(f"\n[{name}] {LEAGUE_GROUPS[name].describes}")
            try:
                tally = ingest_league_events(
                    conn,
                    ref_season,
                    name,
                    min_pa=min_pa,
                    delay_seconds=delay,
                    fresh_through=cutoff,
                    limit=limit,
                )
            except RuntimeError as exc:
                typer.echo(f"Error: {exc}", err=True)
                raise typer.Exit(ERR) from exc
            typer.echo(
                f"[{name}] {tally['fetched']} fetched, {tally['skipped']} skipped, "
                f"{tally['failed']} failed, {tally['rows']:,} rows written."
            )


@ingest_app.command("league-pitcher-seasons")
def ingest_league_pitcher_seasons_cmd(
    start: int = typer.Option(2015, "--start", help="First season."),
    end: int = typer.Option(0, "--end", help="Last season. Defaults to current."),
    delay: float = typer.Option(1.0, "--delay", help="Seconds between teams."),
) -> None:
    """Ingest player-season pitching for all 30 teams, the pitching twin of league-seasons."""
    configure_logging()
    from padres_analytics.ingest.mlb_api import ingest_league_pitcher_seasons
    from padres_analytics.storage.db import connect
    from padres_analytics.storage.schemas import initialize

    ref_end = end or _default_season()
    rows = failed = 0
    with connect(migrate=True) as conn:
        initialize(conn)
        for season in range(start, ref_end + 1):
            tally = ingest_league_pitcher_seasons(conn, season, delay_seconds=delay)
            rows += tally["rows"]
            failed += tally["failed"]
            typer.echo(f"{season}: {tally['teams']} team(s), {tally['rows']:,} rows")
    typer.echo(f"Done. {rows:,} rows written, {failed} team failure(s).")
    if failed:
        raise typer.Exit(1)


@ingest_app.command("league-seasons")
def ingest_league_seasons_cmd(
    start: int = typer.Option(2015, "--start", help="First season."),
    end: int = typer.Option(0, "--end", help="Last season. Defaults to current."),
    delay: float = typer.Option(1.0, "--delay", help="Seconds between teams."),
) -> None:
    """Ingest player-season hitting for all 30 teams — the career-baseline cohort.

    Career-baseline detection judges a player's move against how much players in
    general move year to year. Sourced one team at a time that cohort was a
    handful of the subject's own teammates, which is why the detector ships
    gated off. This fills it.
    """
    configure_logging()
    from padres_analytics.ingest.mlb_api import ingest_league_player_seasons
    from padres_analytics.storage.db import connect
    from padres_analytics.storage.schemas import initialize

    ref_end = end or _default_season()
    typer.echo(f"League player seasons: {start}-{ref_end}, {delay}s between teams …")

    with connect(migrate=True) as conn:
        initialize(conn)
        tally = ingest_league_player_seasons(conn, start, ref_end, delay_seconds=delay)

    typer.echo(
        f"\nDone. {tally['teams']} team(s) ingested, {tally['failed']} failed, "
        f"{tally['rows']:,} rows written."
    )
