"""Render and queue the start card and the game card after each Padres final.

For every final in ``game_box`` that is missing a card of either kind: make sure
the boxscore pitching lines are ingested, build the facts, audit the card's text
against them, render the PNG and queue it on the Board as ``new`` for a human to
approve, with a template caption that passes the same audits. Nothing posts.
A card that cannot be built, audited or rendered is a failure in the result,
never a quiet skip.
"""

from __future__ import annotations

import html
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

from padres_analytics.board import add_facts_card, facts_card_id, facts_digest
from padres_analytics.caption import caption_audit
from padres_analytics.config import CARDS_DIR, PADRES_TEAM_ID
from padres_analytics.detect.game_card import build_game_facts
from padres_analytics.detect.start_card import build_start_facts
from padres_analytics.ingest.mlb_api import MlbApiError
from padres_analytics.render.cards import RenderError
from padres_analytics.render.game_card import game_card_html
from padres_analytics.render.start_card import start_card_html
from padres_analytics.tweets.claims import check_claims, refusals
from padres_analytics.tweets.verify import check_scope_upgrade, digit_audit

if TYPE_CHECKING:
    import duckdb

logger = logging.getLogger(__name__)

GAME = "game_card"
START = "start_card"
# Every fact on both cards is one game of one season; nothing earns a wider claim.
SCOPE_FRAMING = "this season"
# Long enough to retry a week of failures every morning, short enough not to
# flood the Board with a backfill; use `pad final-cards --since` for that.
DAILY_LOOKBACK_DAYS = 7

RenderFn = Callable[[str, dict[str, Any], Path], Path]


class CardFailure(NamedTuple):
    """One card that was not queued, and why."""

    kind: str
    game_pk: int
    pitcher_id: int | None
    reason: str


@dataclass
class FinalCardsResult:
    """What one run did. ``ok`` is True only when no card failed."""

    queued: list[str] = field(default_factory=list)
    audited: list[str] = field(default_factory=list)
    already: int = 0
    failures: list[CardFailure] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """True when nothing failed or was skipped."""
        return not self.failures

    def summary(self) -> str:
        """One line for the CLI and the job log."""
        return (
            f"final cards: {len(self.queued)} queued, {len(self.audited)} audited only, "
            f"{self.already} already on the Board, {len(self.failures)} failed"
        )


_AXIS_FEET = re.compile(r"\b[1-4] ft\b")


def card_text(page: str) -> str:
    """The visible text of a card's HTML: text nodes only, styles and scripts dropped."""
    page = re.sub(r"(?is)<(style|script)\b.*?</\1>", " ", page)
    return " ".join(html.unescape(t).strip() for t in re.findall(r">([^<]+)<", page) if t.strip())


def audit_card(page: str, facts: dict[str, Any]) -> list[str]:
    """Run the digit audit and the scope guard on a card's visible text."""
    # The start chart prints its own height scale and a count of the swings it draws.
    text = _AXIS_FEET.sub(" ", card_text(page))
    held = {**facts, "swings_drawn": len(facts.get("swings") or [])}
    problems = [f"digit audit: {tok}" for tok in digit_audit(text, held)]
    return problems + check_scope_upgrade(SCOPE_FRAMING, text)


def render_card(kind: str, facts: dict[str, Any], out_path: Path) -> Path:
    """Render a card PNG with Playwright (needs Chromium)."""
    from padres_analytics.render.game_card import render_game_card
    from padres_analytics.render.start_card import render_start_card

    fn = render_game_card if kind == GAME else render_start_card
    return fn(facts, out_path)


def _has_card(conn: duckdb.DuckDBPyConnection, kind: str, pk: int, pid: int | None) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM board_cards WHERE card_id = ?", [facts_card_id(kind, pk, pid)]
        ).fetchone()
        is not None
    )


def _starters(conn: duckdb.DuckDBPyConnection, pk: int) -> list[int]:
    return [
        r[0]
        for r in conn.execute(
            "SELECT player_id FROM player_game_logs WHERE game_pk = ? AND team_id = ? "
            "AND group_type = 'pitching' "
            "AND CAST(json_extract(stats_json, '$.gamesStarted') AS INTEGER) = 1 "
            "ORDER BY player_id",
            [pk, PADRES_TEAM_ID],
        ).fetchall()
    ]


def _has_lines(conn: duckdb.DuckDBPyConnection, pk: int) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM player_game_logs WHERE game_pk = ? AND team_id = ? "
            "AND group_type = 'pitching' LIMIT 1",
            [pk, PADRES_TEAM_ID],
        ).fetchone()
        is not None
    )


def _ensure_lines(conn: duckdb.DuckDBPyConnection, games: list[tuple[int, date]]) -> dict[int, str]:
    """Ingest pitching lines for seasons with a game missing them.

    Returns:
        ``{game_pk: reason}`` for games that still have no Padres pitching lines.
    """
    from padres_analytics.ingest.pitching_lines import ingest_pitching_lines

    missing = [(pk, d) for pk, d in games if not _has_lines(conn, pk)]
    errors: dict[int, str] = {}
    # ponytail: ingest_pitching_lines refetches the whole season's boxscores;
    # give it a game_pks filter if the daily run gets slow.
    for season in sorted({d.year for _, d in missing}):
        try:
            ingest_pitching_lines(conn, season)
        except MlbApiError as exc:
            for pk, d in missing:
                if d.year == season:
                    errors[pk] = f"pitching-lines ingest failed: {exc}"
    return {
        pk: errors.get(pk, "no Padres pitching lines after ingest (boxscore unreadable)")
        for pk, _ in missing
        if not _has_lines(conn, pk)
    }


def _headline(kind: str, facts: dict[str, Any]) -> tuple[str, str, str]:
    """Subject, title and headline for the Board, copied from the facts."""
    if kind == GAME:
        opp = facts["opponent"]["abbrev"] or facts["opponent"]["name"]
        site = "vs" if facts["is_home"] else "at"
        return (
            f"SD {site} {opp}",
            f"Game card · {facts['game_date']}",
            f"{facts['result']} {site} {opp}, {facts['padres_runs']}-{facts['opponent_runs']}",
        )
    site = "vs" if facts["home_away"] == "home" else "at"
    name = facts["pitcher_name"] or str(facts["pitcher_id"])
    return (
        name,
        f"Start card · {facts['game_date']}",
        f"{name} {site} {facts['opponent']}",
    )


def _name(raw: str | None) -> str | None:
    """Statcast stores "Last, First"; a caption reads "First Last"."""
    if raw and "," in raw:
        last, first = (part.strip() for part in raw.split(",", 1))
        return f"{first} {last}"
    return raw


def _plural(n: Any, one: str, many: str) -> str:
    return f"{n} {one if str(n) == '1' else many}"


def game_caption(facts: dict[str, Any]) -> str:
    """The post for a game card: result, score, the Padres decision and the record.

    Every number is copied from ``facts``; nothing is computed.

    Raises:
        ValueError: If the Padres pitcher of record has no name.
    """
    won = facts["result"] == "W"
    opp = facts["opponent"]["name"] or facts["opponent"]["abbrev"]
    score = (
        f"{facts['padres_runs']}-{facts['opponent_runs']}"
        if won
        else f"{facts['opponent_runs']}-{facts['padres_runs']}"
    )
    where = f" in {facts['extra_innings']} innings" if facts.get("extra_innings") else ""
    if facts.get("venue"):
        where += f" at {facts['venue']}"
    pitcher = facts["decisions"]["W" if won else "L"]
    name = _name(pitcher["name"]) if pitcher else None
    if name is None:
        raise ValueError(f"no name for the Padres pitcher of record in game {facts['game_pk']}")
    rec = facts["record_after"]
    record = f"{rec['w']}-{rec['l']} after game {rec['game_number']}"
    # Two shapes, picked by game, so a week of posts doesn't read as one template.
    if facts["game_pk"] % 2:
        if won:
            lead = f"{name} got the win as the Padres beat the {opp} {score}{where}."
            return f"{lead} San Diego is {record}."
        lead = f"The {opp} beat the Padres {score}{where}."
        return f"{lead} {name} took the loss, and San Diego is {record}."
    lead = f"Padres {'beat' if won else 'fell to'} the {opp} {score}{where}."
    return f"{lead} {name} {'got the win' if won else 'took the loss'}, and San Diego is {record}."


def start_caption(facts: dict[str, Any]) -> str:
    """The post for a start card: the line, plus the finding when all pitches moved one way.

    Every number is copied from ``facts``; nothing is computed.
    """
    line = facts["line"]
    name = _name(facts["pitcher_name"]) or str(facts["pitcher_id"])
    site = "vs" if facts["home_away"] == "home" else "at"
    text = (
        f"{name} {site} {facts['opponent']}: {line['ip']} innings, "
        f"{_plural(line['h'], 'hit', 'hits')}, {_plural(line['r'], 'run', 'runs')} "
        f"({line['er']} earned), {_plural(line['bb'], 'walk', 'walks')} and "
        f"{_plural(line['k'], 'strikeout', 'strikeouts')} on {line['pitches']} pitches"
    )
    # Same rule and words as the card's highlighted clause (render/start_card.py).
    fin = facts.get("finding") or {}
    if fin.get("all_faster"):
        text += ", with every pitch faster than his earlier starts"
    elif fin.get("all_slower"):
        text += ", with every pitch slower than his earlier starts"
    text += "."
    decision = {"W": " He got the win.", "L": " He took the loss."}.get(line["decision"] or "")
    return text + (decision or "")


def audit_caption(caption: str, facts: dict[str, Any]) -> list[str]:
    """Digit audit, scope guard, claim check and the post lint on a caption."""
    problems = [f"caption digit audit: {tok}" for tok in digit_audit(caption, facts)]
    problems += [f"caption {v}" for v in check_scope_upgrade(SCOPE_FRAMING, caption)]
    problems += [f"caption claim: {c}" for c in refusals(check_claims(caption, facts))]
    return problems + [f"caption: {v}" for v in caption_audit(caption)]


def _prepare(
    conn: duckdb.DuckDBPyConnection, kind: str, pk: int, pid: int | None
) -> tuple[dict[str, Any], str] | str:
    """Build, caption and audit one card; the facts and caption, or why it cannot ship."""
    try:
        if kind == GAME:
            facts = build_game_facts(conn, pk)
            page = game_card_html(facts)
        else:
            assert pid is not None
            facts = build_start_facts(conn, pk, pid)
            page = start_card_html(facts)
    except ValueError as exc:
        return f"facts: {exc}"
    try:
        caption = game_caption(facts) if kind == GAME else start_caption(facts)
    except ValueError as exc:
        return f"caption: {exc}"
    if problems := audit_card(page, facts) + audit_caption(caption, facts):
        return "; ".join(problems)
    return facts, caption


def queue_final_cards(
    conn: duckdb.DuckDBPyConnection,
    since_date: date | None = None,
    *,
    render: bool = True,
    render_fn: RenderFn = render_card,
    out_dir: Path = CARDS_DIR,
) -> FinalCardsResult:
    """Render and queue the game card and the start card for each Padres final.

    Args:
        conn: Write connection to padres.db.
        since_date: Only finals on or after this date; None means every final in
            ``game_box``.
        render: When False, build and audit only: nothing is rendered or queued.
        render_fn: ``(kind, facts, out_path) -> png path``; the Playwright seam.
        out_dir: Where PNGs are written.

    Returns:
        Queued card ids, cards already on the Board, and every failure.
    """
    games: list[tuple[int, date]] = conn.execute(
        "SELECT game_pk, game_date FROM game_box WHERE (home_team_id = ? OR away_team_id = ?) "
        "AND game_date >= ? ORDER BY game_date, game_pk",
        [PADRES_TEAM_ID, PADRES_TEAM_ID, since_date or date.min],
    ).fetchall()
    result = FinalCardsResult()

    def fail(kind: str, pk: int, pid: int | None, reason: str) -> None:
        logger.warning("%s for game %s pitcher %s not queued: %s", kind, pk, pid, reason)
        result.failures.append(CardFailure(kind, pk, pid, reason))

    def done(pk: int) -> bool:
        starters = _starters(conn, pk)
        return (
            bool(starters)
            and _has_card(conn, GAME, pk, None)
            and all(_has_card(conn, START, pk, s) for s in starters)
        )

    todo = [(pk, d) for pk, d in games if not done(pk)]
    no_lines = _ensure_lines(conn, todo)

    for pk, _ in todo:
        if pk in no_lines:
            fail(GAME, pk, None, no_lines[pk])
            fail(START, pk, None, no_lines[pk])
            continue
        starters = _starters(conn, pk)
        if not starters:
            fail(START, pk, None, "no Padres pitcher has gamesStarted = 1 in the boxscore line")
        jobs: list[tuple[str, int | None]] = [(GAME, None)]
        jobs += [(START, s) for s in starters]
        for kind, pid in jobs:
            if _has_card(conn, kind, pk, pid):
                result.already += 1
                continue
            prepared = _prepare(conn, kind, pk, pid)
            if isinstance(prepared, str):
                fail(kind, pk, pid, prepared)
                continue
            facts, caption = prepared
            label = f"{kind} {pk}" + (f" pitcher {pid}" if pid else "")
            if not render:
                result.audited.append(label)
                continue
            stem = f"game_{pk}" if kind == GAME else f"start_{pk}_{pid}"
            try:
                png = render_fn(kind, facts, out_dir / f"{stem}.png")
            except (RenderError, OSError) as exc:
                fail(kind, pk, pid, f"render: {exc}")
                continue
            subject, title, headline = _headline(kind, facts)
            source = "MLB Stats API" if kind == GAME else "MLB Stats API · Statcast"
            if add_facts_card(
                conn,
                kind,
                pk,
                pid,
                facts,
                str(png),
                caption,
                subject=subject,
                title=title,
                headline=headline,
                source=source,
            ):
                result.queued.append(label)
            else:
                result.already += 1
    logger.info(result.summary())
    return result


def refresh_final_cards(
    conn: duckdb.DuckDBPyConnection,
    since_date: date | None = None,
    *,
    render_fn: RenderFn = render_card,
) -> FinalCardsResult:
    """Re-render queued final cards in place so they match the current renderer.

    A card still ``new`` also takes the current facts and caption. A card a human has
    reviewed is only redrawn when its facts are unchanged; otherwise it is left alone,
    because the decision was made on different numbers. ``queued`` lists the cards
    redrawn, ``already`` counts the ones left alone.
    """
    games: list[tuple[int, date]] = conn.execute(
        "SELECT game_pk, game_date FROM game_box WHERE (home_team_id = ? OR away_team_id = ?) "
        "AND game_date >= ? ORDER BY game_date, game_pk",
        [PADRES_TEAM_ID, PADRES_TEAM_ID, since_date or date.min],
    ).fetchall()
    result = FinalCardsResult()
    for pk, _ in games:
        jobs: list[tuple[str, int | None]] = [(GAME, None)]
        jobs += [(START, s) for s in _starters(conn, pk)]
        for kind, pid in jobs:
            row = conn.execute(
                "SELECT image_path, status, facts_hash FROM board_cards WHERE card_id = ?",
                [facts_card_id(kind, pk, pid)],
            ).fetchone()
            if row is None:
                continue
            path, status, old_hash = row
            prepared = _prepare(conn, kind, pk, pid)
            if isinstance(prepared, str):
                result.failures.append(CardFailure(kind, pk, pid, prepared))
                continue
            facts, caption = prepared
            fresh = status == "new"
            if not fresh and facts_digest(facts) != old_hash:
                logger.warning(
                    "%s game %s pitcher %s reviewed, facts changed: left alone", kind, pk, pid
                )
                result.already += 1
                continue
            try:
                render_fn(kind, facts, Path(path))
            except (RenderError, OSError) as exc:
                result.failures.append(CardFailure(kind, pk, pid, f"render: {exc}"))
                continue
            if fresh:
                subject, title, headline = _headline(kind, facts)
                conn.execute(
                    "UPDATE board_cards SET facts_hash = ?, caption = ?, subject = ?, title = ?, "
                    "headline = ? WHERE card_id = ?",
                    [
                        facts_digest(facts),
                        caption,
                        subject,
                        title,
                        headline,
                        facts_card_id(kind, pk, pid),
                    ],
                )
            result.queued.append(f"{kind} {pk}" + (f" pitcher {pid}" if pid else ""))
    logger.info(result.summary())
    return result
