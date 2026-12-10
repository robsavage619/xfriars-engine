"""The Board — where Claude-generated cards and scout leads land for review.

The engine (Claude running the CLI / skills) writes here: ``add_card`` records a
rendered infographic + its reasoning, ``add_leads`` records the scout's threads.
The app only *reads* the board and flips statuses — no analytical logic lives in
the frontend. This is the surface where the generated images show up.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import duckdb

    from padres_analytics.detect.angles import StoryAngle
    from padres_analytics.detect.leads import Lead

_CARD_STATUSES = ("new", "queued", "dismissed")
_LEAD_STATUSES = ("new", "exploring", "dismissed")


def _id(*parts: str) -> str:
    return hashlib.md5("|".join(parts).encode()).hexdigest()[:12]


def add_card(
    conn: duckdb.DuckDBPyConnection,
    angle: StoryAngle,
    image_path: str,
    *,
    kind: str,
    reconciled: bool,
    caption: str | None = None,
) -> str:
    """Record a rendered card on the board (idempotent on kind+subject+title).

    Args:
        conn: Write connection to padres.db.
        angle: The rendered story angle (carries the reasoning to display).
        image_path: Path to the rendered PNG.
        kind: "season_story" or "live_moment".
        reconciled: Whether the numbers were reconciled vs source (False for live).
        caption: Suggested post text; defaults to the headline.

    Returns:
        The card id.
    """
    cid = _id(kind, angle.subject, angle.title)
    now = datetime.now(UTC)
    conn.execute("DELETE FROM board_cards WHERE card_id = ?", [cid])
    conn.execute(
        "INSERT INTO board_cards (card_id, kind, angle_key, subject, title, headline, rank_note, "
        "confidence, reconciled, source, image_path, caption, status, created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [
            cid,
            kind,
            angle.key,
            angle.subject,
            angle.title,
            angle.headline,
            angle.rank_note,
            angle.confidence,
            reconciled,
            angle.source,
            image_path,
            caption or angle.headline,
            "new",
            now,
        ],
    )
    return cid


def facts_card_id(kind: str, game_pk: int, pitcher_id: int | None) -> str:
    """The stable id of a facts card: one per kind, game and pitcher."""
    return _id(kind, str(game_pk), "" if pitcher_id is None else str(pitcher_id))


def facts_digest(facts: dict[str, Any]) -> str:
    """Hash of the facts a card was drawn from, so a later change to them can be detected."""
    return hashlib.sha256(json.dumps(facts, sort_keys=True, default=str).encode()).hexdigest()


def add_facts_card(
    conn: duckdb.DuckDBPyConnection,
    kind: str,
    game_pk: int,
    pitcher_id: int | None,
    facts: dict[str, Any],
    png_path: str,
    caption: str,
    *,
    subject: str | None = None,
    title: str | None = None,
    headline: str | None = None,
    source: str | None = None,
) -> str | None:
    """Queue a card built from a facts dict, once per kind, game and pitcher.

    Unlike :func:`add_card` this never deletes: a re-run leaves an existing card,
    and the status a human gave it, alone. ``facts_hash`` records the facts the
    card was drawn from, so a later change to them can be detected.

    Args:
        conn: Write connection to padres.db.
        kind: Card kind, e.g. ``"game_card"`` or ``"start_card"``.
        game_pk: MLB game id.
        pitcher_id: MLB pitcher id, or None for a per-game card.
        facts: The facts dict the card was rendered from.
        png_path: Path to the rendered PNG.
        caption: The audited post text; every card ships with one.
        subject: Who or what the card is about, for the Board.
        title: Board title.
        headline: Board headline.
        source: Where the card's numbers come from.

    Returns:
        The card id when inserted, None when the card was already on the Board.

    Raises:
        ValueError: If ``caption`` is empty.
    """
    if not caption.strip():
        raise ValueError(f"{kind} for game {game_pk} has no caption")
    cid = facts_card_id(kind, game_pk, pitcher_id)
    digest = facts_digest(facts)
    row = conn.execute(
        "INSERT INTO board_cards (card_id, kind, angle_key, subject, title, headline, "
        "reconciled, source, image_path, caption, status, created_at, facts_hash) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING RETURNING card_id",
        [
            cid,
            kind,
            kind,
            subject,
            title,
            headline,
            False,
            source,
            png_path,
            caption,
            "new",
            datetime.now(UTC),
            digest,
        ],
    ).fetchone()
    return row[0] if row else None


def add_leads(conn: duckdb.DuckDBPyConnection, leads: list[Lead], *, lane: str = "scout") -> int:
    """Refresh one writer's open leads, leaving reviewed leads and the other lane alone.

    Two things write here: the scout and the daily run's engine candidates. Each
    refresh used to delete every open lead first, so whichever ran last erased
    the other, and a lead marked "exploring" was wiped mid-investigation.

    A lead is the same lead while its subject and kind are the same. Keying it
    on the headline text meant a dismissed "Machado: .609 OPS" came back the
    next day as "Machado: .611 OPS".

    Args:
        conn: Write connection.
        leads: This writer's current leads.
        lane: ``"scout"`` for scout output, ``"candidates"`` for engine candidates.

    Returns:
        Number of leads written.
    """
    from padres_analytics.detect.leads import SCOUT_KINDS

    now = datetime.now(UTC)
    kinds = ",".join("?" * len(SCOUT_KINDS))
    # ponytail: the lane is inferred from the kind; give board_leads a lane
    # column if a third writer appears.
    mine = f"kind {'IN' if lane == 'scout' else 'NOT IN'} ({kinds})"
    conn.execute(f"DELETE FROM board_leads WHERE status = 'new' AND {mine}", sorted(SCOUT_KINDS))
    # ponytail: a dismissal lasts as long as the row does; add an expiry if
    # stale dismissals start hiding stories that have grown.
    reviewed = {
        (r[0], r[1]) for r in conn.execute("SELECT subject, kind FROM board_leads").fetchall()
    }
    n = 0
    for lead in leads:
        if (lead.subject, lead.kind) in reviewed:
            continue
        conn.execute(
            "INSERT INTO board_leads (lead_id, subject, kind, headline, explore, interest, "
            "status, created_at) VALUES (?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING",
            [
                _id(lead.subject, lead.kind),
                lead.subject,
                lead.kind,
                lead.headline,
                lead.explore,
                # Stored 0-100: the Studio prints this column as a whole number.
                round(lead.interest * 100, 1),
                "new",
                now,
            ],
        )
        n += 1
    return n


def list_cards(conn: duckdb.DuckDBPyConnection, status: str | None = None) -> list[dict[str, Any]]:
    """Cards on the board, newest first (optionally filtered by status)."""
    sql = (
        "SELECT card_id, kind, angle_key, subject, title, headline, rank_note, confidence, "
        "reconciled, source, image_path, caption, status, created_at FROM board_cards"
    )
    params: list[Any] = []
    if status:
        sql += " WHERE status = ?"
        params.append(status)
    sql += " ORDER BY created_at DESC"
    cols = [
        "card_id",
        "kind",
        "angle_key",
        "subject",
        "title",
        "headline",
        "rank_note",
        "confidence",
        "reconciled",
        "source",
        "image_path",
        "caption",
        "status",
        "created_at",
    ]
    return [dict(zip(cols, r, strict=True)) for r in conn.execute(sql, params).fetchall()]


def list_leads(conn: duckdb.DuckDBPyConnection, status: str | None = None) -> list[dict[str, Any]]:
    """Leads on the board, strongest first (optionally filtered by status)."""
    sql = (
        "SELECT lead_id, subject, kind, headline, explore, interest, status, created_at "
        "FROM board_leads"
    )
    params: list[Any] = []
    if status:
        sql += " WHERE status = ?"
        params.append(status)
    sql += " ORDER BY interest DESC"
    cols = ["lead_id", "subject", "kind", "headline", "explore", "interest", "status", "created_at"]
    return [dict(zip(cols, r, strict=True)) for r in conn.execute(sql, params).fetchall()]


def set_card_status(conn: duckdb.DuckDBPyConnection, card_id: str, status: str) -> bool:
    """Flip a card's status (queued/dismissed/new). Returns False on unknown status."""
    if status not in _CARD_STATUSES:
        return False
    conn.execute("UPDATE board_cards SET status = ? WHERE card_id = ?", [status, card_id])
    return True


def set_lead_status(conn: duckdb.DuckDBPyConnection, lead_id: str, status: str) -> bool:
    """Flip a lead's status (exploring/dismissed/new). Returns False on unknown status."""
    if status not in _LEAD_STATUSES:
        return False
    conn.execute("UPDATE board_leads SET status = ? WHERE lead_id = ?", [status, lead_id])
    return True
