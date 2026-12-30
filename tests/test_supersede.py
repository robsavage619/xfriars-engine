"""A changed figure supersedes the older unshipped card instead of adding one."""

from __future__ import annotations

from datetime import date

import duckdb
import pytest

from padres_analytics.detect.base import emit
from padres_analytics.detect.candidates import StatCandidate, make_candidate_id
from padres_analytics.detect.interest import Interest


def _card(
    hr: int,
    *,
    subject: str = "SDP|career_hr|592518|2026",
    kind: str = "dataset",
    coverage: str = "1969-2026",
) -> StatCandidate:
    facts = {"headline": f"{hr} HR", "facts": {"career_hr": hr}}
    return StatCandidate(
        candidate_id=make_candidate_id("career_chase", f"{subject}|{coverage}", facts),
        detector="career_chase",
        subject=subject,
        as_of=date(2026, 7, 19),
        category="career",
        payload_kind=kind,  # type: ignore[arg-type]
        facts_json=facts,
        provenance_json=[],
        coverage_window=coverage,
        claim_scope="since 2010",
        novelty_score=0.0,
    )


def _statuses(conn: duckdb.DuckDBPyConnection) -> dict[str, str]:
    rows = conn.execute("SELECT facts_json->>'headline', status FROM stat_candidates").fetchall()
    return dict(rows)


def test_new_figure_supersedes_older_card(padres_db) -> None:
    emit(padres_db, [_card(206)])
    emit(padres_db, [_card(1, subject="SDP|career_sb|665487|2026")])
    assert emit(padres_db, [_card(213)]) == 1

    assert _statuses(padres_db) == {
        "206 HR": "superseded",
        "213 HR": "new",
        "1 HR": "new",
    }


def test_figure_that_reverts_revives_its_row(padres_db) -> None:
    emit(padres_db, [_card(206)])
    emit(padres_db, [_card(213)])
    assert emit(padres_db, [_card(206)]) == 0

    assert _statuses(padres_db) == {"206 HR": "new", "213 HR": "superseded"}


def test_re_emitting_current_card_clears_existing_duplicates(padres_db) -> None:
    emit(padres_db, [_card(206)])
    padres_db.execute("UPDATE stat_candidates SET status = 'superseded'")
    emit(padres_db, [_card(213)])
    padres_db.execute("UPDATE stat_candidates SET status = 'new'")  # the pair already on the board
    emit(padres_db, [_card(213)])

    assert _statuses(padres_db) == {"206 HR": "superseded", "213 HR": "new"}


def test_rejected_and_drafted_rows_are_left_alone(padres_db) -> None:
    emit(padres_db, [_card(200)])
    padres_db.execute("UPDATE stat_candidates SET status = 'rejected'")
    shipped = _card(206)
    emit(padres_db, [shipped])
    padres_db.execute(
        "INSERT INTO tweet_drafts (draft_id, candidate_id, text, status) "
        "VALUES ('d1', ?, 'x', 'posted')",
        [shipped.candidate_id],
    )
    emit(padres_db, [_card(213)])

    assert _statuses(padres_db) == {
        "200 HR": "rejected",
        "206 HR": "new",
        "213 HR": "new",
    }


def test_spatial_cards_for_other_seasons_both_stay(padres_db) -> None:
    for hr, season in ((30, "2025 season"), (20, "2026 season")):
        emit(
            padres_db,
            [_card(hr, subject="Machado|spray", kind="spatial", coverage=season)],
        )

    assert set(_statuses(padres_db).values()) == {"new"}


def test_two_figures_for_one_claim_in_one_batch_leave_one_card(padres_db) -> None:
    emit(padres_db, [_card(206), _card(213)])

    assert sorted(_statuses(padres_db).values()) == ["new", "superseded"]


def test_one_batch_keeps_a_card_for_each_distinct_claim(padres_db) -> None:
    emit(padres_db, [_card(206), _card(1, subject="SDP|career_sb|665487|2026")])

    assert set(_statuses(padres_db).values()) == {"new"}


def test_a_dull_restatement_still_retires_the_stale_card(
    padres_db, monkeypatch: pytest.MonkeyPatch
) -> None:
    emit(padres_db, [_card(206)])
    monkeypatch.setattr(
        "padres_analytics.detect.interest.score_candidate",
        lambda *a, **k: Interest(score=0.0, surprise_bits=0.0, search_bits=0.0, scored=True),
    )

    assert emit(padres_db, [_card(213)]) == 0
    assert _statuses(padres_db) == {"206 HR": "superseded"}


def test_a_replay_of_an_earlier_date_leaves_the_later_claim_alone(padres_db) -> None:
    emit(padres_db, [_card(213)])
    earlier = _card(206)
    earlier.as_of = date(2026, 6, 1)
    emit(padres_db, [earlier])

    assert _statuses(padres_db)["213 HR"] == "new"
