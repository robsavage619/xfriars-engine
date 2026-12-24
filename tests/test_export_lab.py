"""The lab page says only what the question ledger says, in states a reader can tell apart."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import duckdb
import pytest

from padres_analytics.export import ExportError
from padres_analytics.export.lab import build_lab, standing

COPY = """
[[threads]]
id = "a"
cleared = false
question = "Q?"
argue = "Yes. No."
wrote_first = "We doubted it."
missing = "Games."
[[threads.looks]]
question_id = "q1"
title = "First"
note = "Of {n} hitters, some came back."
"""


def _file(conn: duckdb.DuckDBPyConnection, qid: str, *states: str) -> None:
    for i, state in enumerate(states, 1):
        conn.execute(
            "INSERT INTO lab_questions (question_id, revision, state, decision, intervention,"
            " comparison, population, outcome, horizon, disconfirming_result, simpler_explanation,"
            " decision_changing_fact, cohort, recorded_at)"
            " VALUES (?, ?, ?, 'd', 'i', 'c', 'p', 'o', 'h', 'x', 's', 'f', '50 hitters', ?)",
            [qid, i, state, datetime(2026, 12, 10 + i)],
        )


def _copy(tmp_path: Path, n: int) -> Path:
    path = tmp_path / "copy.toml"
    path.write_text(COPY.format(n=n), encoding="utf-8")
    return path


def test_the_page_carries_the_ledgers_states_and_dates(padres_db, tmp_path) -> None:
    _file(padres_db, "q1", "proposed", "exploratory", "exploratory", "registered", "inconclusive")
    _file(padres_db, "q2", "proposed")
    page = build_lab(padres_db, _copy(tmp_path, 50))
    look = page.threads[0].looks[0]
    assert (look.standing, look.reached) == ("unresolved", 3)
    assert [m.state for m in look.moves] == [
        "proposed", "exploratory", "registered", "inconclusive",
    ]  # fmt: skip
    assert page.not_shown == 1 and not page.threads[0].cleared


def test_a_number_the_ledger_does_not_hold_stops_the_export(padres_db, tmp_path) -> None:
    _file(padres_db, "q1", "proposed")
    with pytest.raises(ExportError, match="not in the ledger"):
        build_lab(padres_db, _copy(tmp_path, 51))


def test_missing_words_are_named_not_a_crash(padres_db, tmp_path) -> None:
    with pytest.raises(ExportError, match="private"):
        build_lab(padres_db, tmp_path / "none.toml")


def test_a_question_nobody_filed_stops_the_export(padres_db, tmp_path) -> None:
    with pytest.raises(ExportError, match="q1"):
        build_lab(padres_db, _copy(tmp_path, 50))


@pytest.mark.parametrize(
    ("states", "want"),
    [
        (["proposed", "exploratory", "blocked"], ("missing_evidence", 1)),
        (["proposed", "registered", "blocked"], ("waiting", 2)),
        (["proposed", "exploratory", "retired"], ("dropped", 1)),
        (["proposed", "registered", "supported"], ("supported", 4)),
    ],
)
def test_waiting_for_games_is_not_the_same_as_missing_records(states, want) -> None:
    assert standing(states) == want
