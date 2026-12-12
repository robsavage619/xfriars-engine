"""Dry-run post writer (Phase 1). Live posting via tweepy added in Phase 3."""

from __future__ import annotations

import logging
import shutil
from pathlib import Path
from typing import TYPE_CHECKING

from padres_analytics.detect.base import outdated_by
from padres_analytics.render import review_receipt
from padres_analytics.tweets.draft import StateTransitionError, transition

if TYPE_CHECKING:
    import duckdb

logger = logging.getLogger(__name__)


class PostError(RuntimeError):
    """Raised when a post attempt hard-fails."""


class DuplicatePostError(PostError):
    """Raised when attempting to post an already-posted candidate."""


def _alt_text_for(facts_json: str | dict | None) -> str | None:
    """Build audited alt text for the card, or None when there's no payload.

    The alt text goes through the same digit audit as the caption. It is
    generated from ``facts_json`` so it should pass by construction; if it ever
    doesn't, that is a real defect in the generator and the post must stop
    rather than ship an image description the facts don't support.

    Raises:
        PostError: If the generated alt text cites a number absent from facts.
    """
    import json

    from padres_analytics.tweets.alt_text import build_alt_text
    from padres_analytics.tweets.verify import digit_audit

    if not facts_json:
        return None
    payload = json.loads(facts_json) if isinstance(facts_json, str) else facts_json
    if not isinstance(payload, dict):
        return None

    alt = build_alt_text(payload)
    offenders = digit_audit(alt, payload)
    if offenders:
        raise PostError(
            f"Alt text cites numbers absent from facts_json: {', '.join(offenders)}. "
            "This is a generator bug — the alt text is built from those same facts."
        )
    return alt


def post(
    conn: duckdb.DuckDBPyConnection,
    draft_id: str,
    out_dir: Path,
    dry_run: bool = True,
) -> Path:
    """Write a caption + copy the PNG card to out_dir.

    In Phase 1, this is always a dry run. Phase 3 adds the ``--live`` path.

    Args:
        conn: Write-mode padres.db connection.
        draft_id: The approved draft to post.
        out_dir: Destination directory for caption.txt + card PNG.
        dry_run: If False, requires Phase 3 tweepy integration (raises PostError).

    Returns:
        Path to the output directory for this post.

    Raises:
        PostError: If draft is not in 'approved' state, or live mode is invoked.
        DuplicatePostError: If the candidate was already posted.
    """
    row = conn.execute(
        """
        SELECT td.status, td.text, td.media_path, td.candidate_id,
               sc.candidate_id as sc_cid, sc.facts_json
        FROM tweet_drafts td
        LEFT JOIN stat_candidates sc ON sc.candidate_id = td.candidate_id
        WHERE td.draft_id = ?
        """,
        [draft_id],
    ).fetchone()

    if row is None:
        raise PostError(f"Draft {draft_id!r} not found.")

    status, text, media_path, candidate_id, _sc_cid, facts_json = row

    if status != "approved":
        raise PostError(f"Draft {draft_id!r} is in status {status!r}; must be 'approved' to post.")

    if reason := outdated_by(conn, candidate_id):
        raise PostError(reason)

    try:
        review_receipt.require_ship(media_path)
    except review_receipt.ReviewError as exc:
        raise PostError(str(exc)) from exc

    # Duplicate guard — check if this candidate was already posted
    already = conn.execute(
        """
        SELECT draft_id FROM tweet_drafts
        WHERE candidate_id = ? AND status = 'posted'
        """,
        [candidate_id],
    ).fetchone()
    if already:
        raise DuplicatePostError(
            f"Candidate {candidate_id} was already posted (draft {already[0]}). "
            "Use --force to override (not yet implemented)."
        )

    if not dry_run:
        raise PostError(
            "Live posting requires Phase 3 (tweepy integration). Run without --live to dry-run."
        )

    # Write output
    out_dir.mkdir(parents=True, exist_ok=True)
    post_dir = out_dir / draft_id

    post_dir.mkdir(exist_ok=True)
    caption_path = post_dir / "caption.txt"
    caption_path.write_text(text, encoding="utf-8")

    if media_path and Path(media_path).exists():
        dest = post_dir / "card.png"
        shutil.copy2(media_path, dest)
        logger.info("[DRY RUN] Would post card: %s", dest)
        # A card without alt text is a post whose numbers exist only as pixels.
        # Generated from facts_json and audited against it, so it can never
        # become a second, unchecked channel for a claim.
        alt = _alt_text_for(facts_json)
        if alt:
            (post_dir / "alt.txt").write_text(alt, encoding="utf-8")
            logger.info("[DRY RUN] Alt text:\n%s", alt)
        else:
            logger.warning(
                "No facts_json for draft %s — card will post without alt text.", draft_id
            )
    else:
        logger.warning("No card PNG found at %s", media_path)

    logger.info("[DRY RUN] Caption:\n%s", text)

    # Transition to posted
    try:
        transition(conn, draft_id, "posted")
    except StateTransitionError as exc:
        raise PostError(f"State transition failed: {exc}") from exc

    return post_dir
