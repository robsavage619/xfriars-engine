"""The cutting room lists rejects in plain words, with no new numbers, and passes its gate."""

from __future__ import annotations

import json
import re
from pathlib import Path

import duckdb
import pytest

from padres_analytics.export import ExportError, check_dir
from padres_analytics.export.cutting_room import (
    _REASONS,
    build_cutting_room,
    export_cutting_room,
    plain_reasons,
)


def _seed(
    conn: duckdb.DuckDBPyConnection, cid: str, headline: str, scope: str = "since_2015"
) -> None:
    facts = {
        "kind": "dataset",
        "headline": headline,
        "framing": "Statcast era",
        "facts": {"padre_percentile": 55, "population_size": 100},
    }
    conn.execute(
        "INSERT INTO stat_candidates (candidate_id, detector, subject, as_of, payload_kind,"
        " facts_json, provenance_json, coverage_window, claim_scope, novelty_score, status)"
        " VALUES (?, 'd', 'Tatis', '2026-06-09', 'dataset', ?, '[]',"
        " 'Statcast 2015+', ?, 0.5, 'new')",
        [cid, json.dumps(facts), scope],
    )


def test_every_reason_sentence_has_no_digit() -> None:
    assert not [s for _, s in _REASONS if re.search(r"\d", s)]


def test_reasons_map_flags_and_fall_back() -> None:
    assert plain_reasons(["unchanged since last emission"])[0].startswith("Nothing about it")
    assert plain_reasons(["something unmapped"]) == ["A fan would not repeat it or argue about it."]
    assert (
        len(plain_reasons(["jargon: woba", "headline over 120 chars", "three clauses to hold"]))
        == 2
    )


def test_boring_candidate_is_listed_and_exported(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    _seed(padres_db, "c1", "Tatis did a thing")
    page = build_cutting_room(padres_db)
    assert [i.record_id for i in page.items] == ["c1"] and page.items[0].reasons
    export_cutting_room(padres_db, tmp_path)
    assert check_dir(tmp_path) == 1


def test_headline_with_a_number_outside_the_facts_is_withheld_and_counted(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    _seed(padres_db, "c1", "Tatis did a thing 7731 times")
    page = build_cutting_room(padres_db)
    assert page.items == [] and page.withheld == 1


def test_scope_upgrade_is_withheld(padres_db: duckdb.DuckDBPyConnection) -> None:
    _seed(padres_db, "c1", "Tatis did a thing, best ever")
    assert build_cutting_room(padres_db).withheld == 1


def test_empty_board_fails_visibly(padres_db: duckdb.DuckDBPyConnection) -> None:
    with pytest.raises(ExportError, match="no candidates"):
        build_cutting_room(padres_db)


def test_unknown_field_fails_the_gate(tmp_path: Path) -> None:
    (tmp_path / "cutting-room.json").write_text(
        json.dumps({"through": "2026-06-09", "items": [], "score": 0.1})
    )
    with pytest.raises(ExportError, match="score"):
        check_dir(tmp_path)
