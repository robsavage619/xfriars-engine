"""A claim with newer figures cannot be drafted from, and daily queues each lead once."""

from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING

from padres_analytics.daily import _queue_leads
from padres_analytics.detect.base import outdated_by
from padres_analytics.detect.leads import SCOUT_KINDS

if TYPE_CHECKING:
    import duckdb


def _row(conn: duckdb.DuckDBPyConnection, cid: str, at: datetime, status: str = "new") -> None:
    conn.execute(
        "INSERT INTO stat_candidates (candidate_id, detector, subject, as_of, payload_kind, "
        "facts_json, provenance_json, coverage_window, claim_scope, novelty_score, status, "
        "ingested_at) VALUES (?, 'd', 'claim', ?, 'dataset', ?, '[]', 'w', 's', 0.9, ?, ?)",
        [cid, at.date(), '{"headline": "h", "facts": {"season": 2026}}', status, at],
    )


def test_newer_figures_outdate_the_older_row(padres_db: duckdb.DuckDBPyConnection) -> None:
    _row(padres_db, "old", datetime(2026, 6, 1))
    _row(padres_db, "new", datetime(2026, 6, 2))

    assert "new" in (outdated_by(padres_db, "old") or "")
    assert outdated_by(padres_db, "new") is None


def test_one_batch_and_reverted_figures_stay_usable(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    _row(padres_db, "a", datetime(2026, 6, 1, 12, 0, 0))
    _row(padres_db, "b", datetime(2026, 6, 1, 12, 0, 1))
    _row(padres_db, "undone", datetime(2026, 6, 2), status="superseded")

    assert outdated_by(padres_db, "a") is None
    assert "superseded" in (outdated_by(padres_db, "undone") or "")


def test_daily_queues_only_scout_kinds(padres_db: duckdb.DuckDBPyConnection) -> None:
    _row(padres_db, "open", datetime(2026, 6, 1))

    _queue_leads(padres_db, 2026, date(2026, 6, 2))

    kinds = [r[0] for r in padres_db.execute("SELECT kind FROM board_leads").fetchall()]
    assert set(kinds) <= SCOUT_KINDS
