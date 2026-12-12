"""Typed history tables and the loaders' drift checks, on fixtures (no real data)."""

from __future__ import annotations

import duckdb
import pytest

from padres_analytics.storage import history_tables as ht
from padres_analytics.storage.schemas import initialize

STATCAST = ht.BY_NAME["statcast_all_pitches"]


def test_every_table_builds_in_declared_order() -> None:
    c = duckdb.connect()
    for spec in ht.TABLES:
        c.execute(spec.ddl())
        got = [r[0] for r in c.execute(f"DESCRIBE {spec.name}").fetchall()]
        assert got == list(spec.column_types), spec.name
    assert len(ht.TABLES) == 30


def test_initialize_builds_tables_and_views_once() -> None:
    c = duckdb.connect()
    initialize(c)
    initialize(c)
    names = {r[0] for r in c.execute("SELECT table_name FROM information_schema.tables").fetchall()}
    assert {t.name for t in ht.TABLES} <= names
    assert {"statcast_bat_tracking", "retrosheet_events_by_season"} <= names
    assert c.execute("SELECT count(*) FROM retrosheet_events_by_season").fetchall() == [(0,)]


def test_initialize_leaves_an_untyped_existing_table_alone() -> None:
    c = duckdb.connect()
    c.execute("CREATE TABLE lahman_people AS SELECT 'x' AS playerID")
    initialize(c)
    assert c.execute("SELECT count(*) FROM lahman_people").fetchall() == [(1,)]
    c.execute(ht.BY_NAME["lahman_people"].ddl(replace=True))
    assert c.execute("SELECT count(*) FROM lahman_people").fetchall() == [(0,)]


def test_a_primary_key_rejects_a_duplicate() -> None:
    c = duckdb.connect()
    c.execute(ht.BY_NAME["lahman_people"].ddl())
    c.execute("INSERT INTO lahman_people (playerID) VALUES ('a')")
    with pytest.raises(duckdb.ConstraintException):
        c.execute("INSERT INTO lahman_people (playerID) VALUES ('a')")


def test_schema_drift_names_each_problem() -> None:
    actual = dict(STATCAST.column_types)
    assert ht.schema_drift(STATCAST, actual, ignore=frozenset({"season"})) == []
    del actual["release_speed"]
    actual["surprise"] = "DOUBLE"
    actual["game_pk"] = "VARCHAR"
    problems = ht.schema_drift(STATCAST, actual, ignore=frozenset({"season"}))
    assert sorted(problems) == [
        "extra surprise",
        "game_pk is VARCHAR, DDL says BIGINT",
        "missing release_speed",
    ]


def test_an_allowed_gap_holds_only_up_to_its_last_season(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        ht, "SCHEMA_ALLOWED_GAPS", (("statcast_all_pitches", "bat_speed", 2022, "no bat tracking"),)
    )
    actual = {c: t for c, t in STATCAST.column_types.items() if c != "bat_speed"}
    ignore = frozenset({"season"})
    assert ht.schema_drift(STATCAST, actual, season=2022, ignore=ignore) == []
    assert ht.schema_drift(STATCAST, actual, season=2023, ignore=ignore) == ["missing bat_speed"]
    assert ht.schema_drift(STATCAST, actual, ignore=ignore) == ["missing bat_speed"]


def test_header_drift_catches_a_reordered_or_renamed_column() -> None:
    events = ht.BY_NAME["retrosheet_events"]
    header = tuple(c for c in events.column_types if c != "season")
    ignore = frozenset({"season"})
    assert ht.header_drift(events, header, ignore=ignore) == []
    assert ht.header_drift(events, (header[1], header[0], *header[2:]), ignore=ignore)
    assert ht.header_drift(events, header[:-1], ignore=ignore)


def test_duplicate_keys_names_the_repeated_key() -> None:
    c = duckdb.connect()
    c.execute(ht.BY_NAME["retrosheet_events"].ddl())
    c.execute(
        "INSERT INTO retrosheet_events (GAME_ID, EVENT_ID) "
        "VALUES ('A', 1), ('A', 1), ('A', 2), ('B', 1)"
    )
    assert ht.duplicate_keys(c, ht.BY_NAME["retrosheet_events"]) == [("A", 1, 2)]


def test_a_column_with_no_values_may_differ_in_type_but_one_with_values_may_not() -> None:
    actual = dict(STATCAST.column_types)
    actual["arm_angle"] = "BIGINT"
    actual["sv_id"] = "BIGINT"
    ignore = frozenset({"season"})
    assert len(ht.schema_drift(STATCAST, actual, ignore=ignore)) == 2
    quiet = frozenset({"arm_angle", "sv_id"})
    assert ht.schema_drift(STATCAST, actual, ignore=ignore, null_columns=quiet) == []
    assert ht.schema_drift(STATCAST, actual, ignore=ignore, null_columns=frozenset({"sv_id"})) == [
        "arm_angle is BIGINT, DDL says DOUBLE"
    ]


def test_exact_duplicates_collapse_but_differing_copies_stay_visible() -> None:
    c = duckdb.connect()
    spec = ht.BY_NAME["retrosheet_events"]
    c.execute(spec.ddl())
    c.execute(
        "INSERT INTO retrosheet_events (GAME_ID, EVENT_ID, EVENT_TX) VALUES "
        "('A', 1, 'S8'), ('A', 1, 'S8'), ('A', 2, 'K'), "
        "('B', 1, 'S8'), ('B', 1, 'D7'), ('C', 1, 'HR')"
    )
    assert ht.drop_exact_duplicates(c, spec) == 1
    assert c.execute("SELECT count(*) FROM retrosheet_events").fetchall() == [(5,)]
    assert ht.duplicate_keys(c, spec) == [("B", 1, 2)]


def test_a_game_with_disagreeing_copies_is_excluded_with_a_reason() -> None:
    assert "PRG193512012" in ht.EVENTS_EXCLUDED_GAMES
    assert all(reason.strip() for reason in ht.EVENTS_EXCLUDED_GAMES.values())
