"""The Board — where Claude-generated cards and scout leads land for review.

The engine (Claude running the CLI / skills) writes here: ``add_card`` records a
rendered infographic + its reasoning, ``add_leads`` records the scout's threads.
The app only *reads* the board and flips statuses — no analytical logic lives in
the frontend. This is the surface where the generated images show up.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any

from padres_analytics.storage.coverage import STALE_AFTER, data_through

if TYPE_CHECKING:
    import duckdb

    from padres_analytics.detect.angles import StoryAngle
    from padres_analytics.detect.leads import Lead

_CARD_STATUSES = ("new", "queued", "dismissed")
_LEAD_STATUSES = ("new", "exploring", "dismissed")
# Cards that argue something. Game and start cards restate a box score and have
# their own digit and scope audit, so they queue without a panel.
ARGUED_KINDS = ("season_story", "live_moment")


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

    Raises:
        ValueError: If the caption or the card holds a number none of the angle's stats back.
    """
    from padres_analytics.detect.angles import unbacked_numbers

    if offenders := unbacked_numbers(angle, caption or ""):
        raise ValueError(f"The card's text holds numbers its stats do not: {offenders}")
    cid = _id(kind, angle.subject, angle.title)
    now = datetime.now(UTC)
    conn.execute("DELETE FROM board_cards WHERE card_id = ?", [cid])
    conn.execute(
        "INSERT INTO board_cards (card_id, kind, angle_key, subject, title, headline, rank_note, "
        "confidence, reconciled, source, image_path, caption, status, created_at, call_json, "
        "review_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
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
            _call_json(angle),
            _review_json(angle, data_through(conn, angle.as_of.year)),
        ],
    )
    return cid


def _review_json(angle: StoryAngle, through: date | None) -> str:
    """What the referee needs to judge the card's argument, as it stood when rendered."""
    return json.dumps(
        {
            "as_of": angle.as_of.isoformat(),
            "data_through": through.isoformat() if through else None,
            "facts": {
                "thesis": angle.thesis,
                "direction": angle.direction,
                "effect": angle.effect,
                "stats": [
                    {"key": s.key, "label": s.label, "value": s.value, "unit": s.unit, "n": s.n}
                    for s in angle.stats
                ],
                "caveats": angle.caveats,
                "supports": angle.supports,
            },
            "searched": angle.searched,
        },
        default=str,
    )


def _call_json(angle: StoryAngle) -> str | None:
    """The luck call a card prints, kept so approval can log exactly what was shown."""
    from padres_analytics.predict import gradable_spec

    spec = gradable_spec(angle.key)
    if spec is None or angle.subject_id is None:
        return None
    keep = (spec.baseline_key, spec.target_key)
    stats = {st.key: st.value for st in angle.stats if st.key in keep}
    return json.dumps({"subject_id": angle.subject_id, "season": angle.as_of.year, "stats": stats})


def log_published_call(
    conn: duckdb.DuckDBPyConnection, card_id: str, *, as_of: date | None = None
) -> None:
    """Log the luck call a story card prints once the Board approves it for posting.

    A rendered card is a draft; approval is the point a human decides it ships.
    The call is replayed from the facts stored with the card, through
    ``log_predictions``, so the season gate, the maturity window, idempotency and
    skip counts are the same ones ``pad daily`` gets. A story that is not a luck
    claim, or a card that predates stored facts, logs nothing and says why in a
    ``board/prediction-log`` run record.

    Args:
        conn: Write connection to padres.db.
        card_id: The approved card.
        as_of: Publication date; defaults to today.
    """
    from padres_analytics.detect.angles import Stat, StoryAngle
    from padres_analytics.ingest.runs import record_run
    from padres_analytics.predict import gradable_spec, log_predictions

    row = conn.execute(
        "SELECT kind, angle_key, subject, title, headline, confidence, call_json "
        "FROM board_cards WHERE card_id = ?",
        [card_id],
    ).fetchone()
    if row is None or row[0] != "season_story":
        return
    _, key, subject, title, headline, confidence, call_json = row
    today = as_of or date.today()
    skipped: dict[str, int] = {}
    logged = 0
    with record_run(conn, "board/prediction-log", note=card_id) as run:
        if gradable_spec(key) is None:
            skipped["not_a_luck_claim"] = 1
        elif not call_json:
            skipped["no_call_facts"] = 1
        else:
            call = json.loads(call_json)
            angle = StoryAngle(
                key=key,
                subject=subject,
                title=title,
                headline=headline,
                thesis="",
                direction="flat",
                effect=0.0,
                reliability=0.0,
                interest=0.0,
                confidence=confidence,
                as_of=today,
                subject_id=call["subject_id"],
                stats=[Stat(k, v, "", k) for k, v in call["stats"].items()],
            )
            logged = log_predictions(
                conn, [angle], int(call["season"]), as_of=today, skipped=skipped
            )
        run["rows_written"] = logged
        run["coverage_through"] = today
        run["counts"] = {
            "card_id": card_id,
            "angle_key": key,
            "predictions_logged": logged,
            "predictions_skipped": skipped,
        }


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


_CLAIMS_PER_SUBJECT = 3


def _blank_figures(headline: str) -> str:
    return re.sub(r"[-+]?\.?\d[\d.,]*", "#", headline)


def add_leads(conn: duckdb.DuckDBPyConnection, leads: list[Lead], *, lane: str = "scout") -> int:
    """Refresh one writer's open leads, leaving reviewed leads and the other lane alone.

    Two things write here: the scout and the daily run's engine candidates. Each
    refresh used to delete every open lead first, so whichever ran last erased
    the other, and a lead marked "exploring" was wiped mid-investigation.

    A lead is one claim. Engine claims are keyed by detector, subject and scope;
    the scout's own flags by their headline with the figures blanked, so ".609
    OPS" moving to ".611" stays dismissed while a new metric is a new claim. A
    dismissal never covers a player's other claims.

    Args:
        conn: Write connection.
        leads: This writer's current leads.
        lane: ``"scout"`` for scout output, ``"candidates"`` for engine candidates.

    The refresh is one transaction, so a failure part way leaves the last good list.

    Returns:
        Number of leads written.
    """
    from padres_analytics.detect.leads import in_order

    ordered = in_order(conn, leads)
    conn.begin()
    try:
        n = _refresh_leads(conn, ordered, lane)
    except Exception:
        conn.rollback()
        raise
    conn.commit()
    return n


def _refresh_leads(conn: duckdb.DuckDBPyConnection, leads: list[Lead], lane: str) -> int:
    from padres_analytics.detect.leads import SCOUT_KINDS

    now = datetime.now(UTC)
    kinds = ",".join("?" * len(SCOUT_KINDS))
    # ponytail: the lane is inferred from the kind; give board_leads a lane
    # column if a third writer appears.
    mine = f"kind {'IN' if lane == 'scout' else 'NOT IN'} ({kinds})"
    conn.execute(f"DELETE FROM board_leads WHERE status = 'new' AND {mine}", sorted(SCOUT_KINDS))
    # ponytail: a dismissal lasts as long as the row does; add an expiry if
    # stale dismissals start hiding stories that have grown.
    reviewed: set[str] = set()
    legacy: set[tuple[str, str, str]] = set()
    for lead_id, subject, kind, headline in conn.execute(
        "SELECT lead_id, subject, kind, headline FROM board_leads"
    ).fetchall():
        reviewed.add(lead_id)
        # Rows from before claims had keys (by kind, or earlier by headline): match
        # the one claim they showed.
        if lead_id in (_id(subject, kind), _id(subject, headline)):
            legacy.add((subject, kind, _blank_figures(headline)))
    n = 0
    shown: dict[str, int] = {}
    for lead in leads:
        lead_id = _id("claim", lead.subject, lead.claim or _blank_figures(lead.headline))
        if (
            lead_id in reviewed
            or (lead.subject, lead.kind, _blank_figures(lead.headline)) in legacy
            or shown.get(lead.subject, 0) >= _CLAIMS_PER_SUBJECT
        ):
            continue
        reviewed.add(lead_id)
        shown[lead.subject] = shown.get(lead.subject, 0) + 1
        conn.execute(
            "INSERT INTO board_leads (lead_id, subject, kind, headline, explore, interest, "
            "status, created_at) VALUES (?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING",
            [
                lead_id,
                lead.subject,
                lead.kind,
                lead.headline,
                lead.explore,
                # Stored 0-100: the Studio prints this column as a whole number.
                round(lead.interest * 100, 1),
                "new",
                # ponytail: the position rides in the microseconds, so the challenger order
                # needs no schema change; add a position column if it becomes the default.
                now.replace(microsecond=min(n, 999_999)),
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
    from padres_analytics.detect.leads import by_information

    if by_information():  # as written by the last refresh
        sql += " ORDER BY microsecond(created_at), interest DESC"
    else:  # Every player's strongest claim before anyone's second.
        sql += (
            " ORDER BY row_number() OVER (PARTITION BY subject ORDER BY interest DESC),"
            " interest DESC"
        )
    cols = ["lead_id", "subject", "kind", "headline", "explore", "interest", "status", "created_at"]
    return [dict(zip(cols, r, strict=True)) for r in conn.execute(sql, params).fetchall()]


def set_card_status(conn: duckdb.DuckDBPyConnection, card_id: str, status: str) -> bool:
    """Flip a card's status (queued/dismissed/new). Returns False on unknown status.

    Raises:
        NotClearedError: If a card that argues something is queued without a current
            clearance from the full referee panel.
    """
    if status not in _CARD_STATUSES:
        return False
    if status == "queued":
        _require_card_clearance(conn, card_id)
    conn.execute("UPDATE board_cards SET status = ? WHERE card_id = ?", [status, card_id])
    if status == "queued":
        log_published_call(conn, card_id)
    return True


def _require_card_clearance(conn: duckdb.DuckDBPyConnection, card_id: str) -> None:
    from padres_analytics.review.gate import NotClearedError, require_clearance
    from padres_analytics.review.packet import packet_for
    from padres_analytics.review.store import latest

    row = conn.execute("SELECT kind FROM board_cards WHERE card_id = ?", [card_id]).fetchone()
    if row is None or row[0] not in ARGUED_KINDS:
        return
    try:
        packet = packet_for(conn, "card", card_id)
    except ValueError as exc:
        raise NotClearedError(str(exc)) from exc
    require_clearance(latest(conn, "card", card_id), packet)
    if row[0] == "season_story":
        _require_current_data(conn, card_id)


def _require_current_data(conn: duckdb.DuckDBPyConnection, card_id: str) -> None:
    """Refuse a story card once the season's games have moved on from the ones it was drawn on."""
    from padres_analytics.review.gate import NotClearedError

    row = conn.execute(
        "SELECT review_json FROM board_cards WHERE card_id = ?", [card_id]
    ).fetchone()
    stored = json.loads(row[0]) if row and row[0] else {}
    if "data_through" not in stored:
        raise NotClearedError(f"Card {card_id} has no data date. Render it again.")
    now = data_through(conn, date.fromisoformat(stored["as_of"]).year)
    then = date.fromisoformat(stored["data_through"]) if stored["data_through"] else None
    if now and (then is None or now - then > STALE_AFTER):
        raise NotClearedError(
            f"Card {card_id} was drawn on games through {then or 'an unknown date'} and the store "
            f"now runs through {now}. Render it again."
        )


def set_lead_status(conn: duckdb.DuckDBPyConnection, lead_id: str, status: str) -> bool:
    """Flip a lead's status (exploring/dismissed/new). Returns False on unknown status."""
    if status not in _LEAD_STATUSES:
        return False
    conn.execute("UPDATE board_leads SET status = ? WHERE lead_id = ?", [status, lead_id])
    return True
