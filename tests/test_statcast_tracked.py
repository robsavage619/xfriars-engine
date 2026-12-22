"""Migration 2: tracked-player membership, same-population views, C9, cutover, nightly append."""

from __future__ import annotations

from datetime import date

import duckdb
import pandas as pd
import pytest

from padres_analytics.ingest.league_append import append_league_pitches, run_append
from padres_analytics.storage.history import c9_revisions, create_views, run_checks
from padres_analytics.storage.schemas import initialize
from padres_analytics.storage.tracked import (
    CutoverRefusedError,
    cutover,
    is_table,
    record_tracked,
    seed_tracked,
    untrack,
)


@pytest.fixture(autouse=True)
def no_accepted_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    """The two real accepted keys aren't in these fixtures; tests that need some set their own."""
    from padres_analytics.storage import history

    monkeypatch.setattr(history, "C9_ACCEPTED", ())


def league(
    conn: duckdb.DuckDBPyConnection, day: str, pk: int, ab: int, pitch: int, **kw: object
) -> None:
    row: dict[str, object] = {
        "game_date": day, "game_pk": pk, "at_bat_number": ab, "pitch_number": pitch,
        "pitcher": 111, "batter": 222, "pitch_type": "FF", "game_type": "R", "type": "B",
        "description": "ball", "release_speed": 95.5, "plate_x": 0.1, "plate_z": 2.0,
        "stand": "R", "p_throws": "R", "game_year": int(day[:4]), "season": int(day[:4]),
    }  # fmt: skip
    row.update(kw)
    cols = ", ".join(row)
    conn.execute(
        f"INSERT INTO statcast_all_pitches ({cols}) VALUES ({', '.join('?' * len(row))})",
        list(row.values()),
    )


@pytest.fixture
def conn() -> duckdb.DuckDBPyConnection:
    c = duckdb.connect(":memory:")
    initialize(c)
    league(c, "2025-06-01", 1, 1, 1)
    league(c, "2025-06-01", 1, 1, 2, type="X", launch_speed=101.0, launch_angle=25, hc_x=100.0)
    league(c, "2025-06-01", 1, 2, 1, pitcher=999, batter=888)  # an untracked player's pitch
    league(c, "2025-06-01", 1, 3, 1, pitch_type=None)  # no pitch type: no ingest keeps it
    league(c, "2025-01-15", 2, 1, 1)  # outside the March-November window the ingests fetch
    return c


def old_tables(conn: duckdb.DuckDBPyConnection) -> None:
    """What the ingests would have stored for pitcher 111 and batter 222 in 2025."""
    conn.execute(
        "INSERT INTO statcast_pitches (pitcher_id, pitcher_name, season, game_type, game_date, "
        "game_pk, at_bat_number, pitch_number, pitch_type, release_speed, plate_x, plate_z, "
        "description, stand, p_throws) VALUES "
        "(111, 'Pitcher, A', 2025, 'R', '2025-06-01', 1, 1, 1, 'FF', 95.5, 0.1, 2.0, "
        "'ball', 'R', 'R'),"
        "(111, 'Pitcher, A', 2025, 'R', '2025-06-01', 1, 1, 2, 'FF', 95.5, 0.1, 2.0, "
        "'ball', 'R', 'R')"
    )
    conn.execute(
        "INSERT INTO statcast_batter_pitches (batter_id, batter_name, season, game_type, "
        "game_date, "
        "game_pk, at_bat_number, pitch_number, pitch_type, plate_x, plate_z, description, type, "
        "stand, p_throws) VALUES "
        "(222, 'Batter, B', 2025, 'R', '2025-06-01', 1, 1, 1, 'FF', 0.1, 2.0, "
        "'ball', 'B', 'R', 'R'),"
        "(222, 'Batter, B', 2025, 'R', '2025-06-01', 1, 1, 2, 'FF', 0.1, 2.0, "
        "'ball', 'X', 'R', 'R')"
    )
    conn.execute(
        "INSERT INTO statcast_batted_balls (player_id, player_name, season, game_type, game_date, "
        "game_pk, at_bat_number, pitch_number, description, stand, p_throws, hc_x, plate_x, "
        "plate_z, launch_speed, launch_angle) VALUES "
        "(222, 'Batter, B', 2025, 'R', '2025-06-01', 1, 1, 2, 'ball', 'R', 'R', 100.0, 0.1, 2.0, "
        "101.0, 25.0)"
    )


def c9(conn: duckdb.DuckDBPyConnection):
    create_views(conn, temporary=True)
    return run_checks(conn, ("C9",))[0]


def test_record_merges_sources_and_keeps_the_last_name(conn: duckdb.DuckDBPyConnection) -> None:
    record_tracked(conn, "statcast_pitches", 111, 2025, "roster", "Old Name")
    record_tracked(conn, "statcast_pitches", 111, 2025, "pitch_staff", "New Name")
    record_tracked(conn, "statcast_pitches", 111, 2025, "roster", "New Name")
    row = conn.execute("SELECT sources, display_name FROM statcast_tracked_players").fetchall()
    assert row == [(["pitch_staff", "roster"], "New Name")]
    untrack(conn, "statcast_pitches", 111, 2025)
    assert conn.execute("SELECT count(*) FROM statcast_tracked_players").fetchone() == (0,)
    with pytest.raises(ValueError):
        record_tracked(conn, "statcast_nope", 1, 2025, "x", None)


def test_seed_fills_each_table_on_its_own_and_is_idempotent(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    old_tables(conn)
    assert seed_tracked(conn) == {
        "statcast_pitches": 1, "statcast_batter_pitches": 1, "statcast_batted_balls": 1,
    }  # fmt: skip
    assert sum(seed_tracked(conn).values()) == 0
    names = conn.execute(
        "SELECT target_table, display_name, sources FROM statcast_tracked_players ORDER BY 1"
    ).fetchall()
    assert names[0] == ("statcast_batted_balls", "Batter, B", ["seed"])


def test_c9_passes_when_the_views_reproduce_the_tables(conn: duckdb.DuckDBPyConnection) -> None:
    old_tables(conn)
    seed_tracked(conn)
    result = c9(conn)
    assert (result.status, result.sample) == ("pass", [])


def test_c9_catches_a_doubled_row_a_missing_row_and_a_changed_value(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    old_tables(conn)
    seed_tracked(conn)
    league(conn, "2025-06-01", 1, 5, 1, pitcher=111)  # the view gains a row the table lacks
    conn.execute("UPDATE statcast_batted_balls SET launch_speed = 99.0")  # a changed value
    conn.execute("DELETE FROM statcast_batter_pitches WHERE pitch_number = 2")  # a missing row
    result = c9(conn)
    assert result.status == "fail"
    assert {(r[0], r[5]) for r in result.sample} == {
        ("statcast_pitches", "row count"),
        ("statcast_batted_balls", "values differ"),
        ("statcast_batter_pitches", "row count"),
    }


def test_cutover_refuses_without_c10_then_runs_and_survives_initialize(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    old_tables(conn)
    seed_tracked(conn)
    with pytest.raises(CutoverRefusedError, match="C10"):
        cutover(conn)
    assert is_table(conn, "statcast_pitches")
    conn.execute("ATTACH ':memory:' AS hist")
    conn.execute(
        "CREATE TABLE hist.game_logs (season INT, home_team_bref VARCHAR, "
        "visitor_team_bref VARCHAR, home_score INT, visitor_score INT)"
    )
    assert len(cutover(conn)) == 3
    assert not is_table(conn, "statcast_pitches") and is_table(conn, "statcast_pitches_retired")
    assert conn.execute("SELECT count(*) FROM statcast_pitches").fetchone() == (2,)
    initialize(conn)  # must not try to create the retired tables again
    with pytest.raises(CutoverRefusedError, match="already ran"):
        cutover(conn)


def test_after_cutover_an_ingest_records_membership_and_fetches_nothing(
    conn: duckdb.DuckDBPyConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    from padres_analytics.ingest import statcast_events

    old_tables(conn)
    seed_tracked(conn)
    conn.execute("ATTACH ':memory:' AS hist")
    conn.execute(
        "CREATE TABLE hist.game_logs (season INT, home_team_bref VARCHAR, "
        "visitor_team_bref VARCHAR, home_score INT, visitor_score INT)"
    )
    cutover(conn)
    monkeypatch.setattr("pybaseball.statcast_pitcher", lambda *a: pytest.fail("fetched"))
    n = statcast_events.ingest_pitches(conn, 2025, 111, "Renamed, A", source="pitch_staff")
    assert n == 2
    assert conn.execute(
        "SELECT sources, display_name FROM statcast_tracked_players "
        "WHERE target_table = 'statcast_pitches'"
    ).fetchall() == [(["pitch_staff", "seed"], "Renamed, A")]


def day_frame(day: str, pks: tuple[int, ...] = (7,)) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {"game_date": day, "game_pk": pk, "at_bat_number": 1, "pitch_number": n,
             "pitcher": 1, "batter": 2, "pitch_type": "FF", "game_year": int(day[:4]),
             "launch_speed": float("nan"), "not_a_column": 1}
            for pk in pks for n in (1, 2)
        ]
    )  # fmt: skip


def test_append_is_idempotent_and_replaces_a_day(conn: duckdb.DuckDBPyConnection) -> None:
    frames = {date(2026, 4, 1): day_frame("2026-04-01"), date(2026, 4, 2): day_frame("2026-04-02")}
    first = append_league_pitches(conn, date(2026, 4, 1), date(2026, 4, 2), frames.__getitem__)
    again = append_league_pitches(conn, date(2026, 4, 1), date(2026, 4, 2), frames.__getitem__)
    assert first.days == again.days == {"2026-04-01": 2, "2026-04-02": 2}
    assert conn.execute(
        "SELECT count(*) FROM statcast_all_pitches WHERE game_date >= '2026-04-01'"
    ).fetchone() == (4,)
    assert conn.execute(
        "SELECT launch_speed IS NULL, season FROM statcast_all_pitches WHERE game_pk = 7 LIMIT 1"
    ).fetchone() == (True, 2026)
    frames[date(2026, 4, 1)] = day_frame("2026-04-01", (7, 8))  # Statcast added a game
    append_league_pitches(conn, date(2026, 4, 1), date(2026, 4, 1), frames.__getitem__)
    assert conn.execute(
        "SELECT count(*) FROM statcast_all_pitches WHERE game_date = '2026-04-01'"
    ).fetchone() == (4,)


def test_an_empty_day_is_left_alone_and_a_failed_day_is_loud(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    append_league_pitches(
        conn, date(2026, 4, 1), date(2026, 4, 1), lambda d: day_frame("2026-04-01")
    )

    def fetch(day: date) -> pd.DataFrame:
        if day == date(2026, 4, 2):
            raise ConnectionError("savant down")
        return pd.DataFrame()

    result = append_league_pitches(conn, date(2026, 4, 1), date(2026, 4, 3), fetch)
    assert result.empty == ["2026-04-01", "2026-04-03"]
    assert list(result.failed) == ["2026-04-02"]
    assert conn.execute(
        "SELECT count(*) FROM statcast_all_pitches WHERE game_date = '2026-04-01'"
    ).fetchone() == (2,)  # the empty fetch did not delete what was there
    with pytest.raises(RuntimeError, match="failed"):
        run_append(conn, date(2026, 4, 1), date(2026, 4, 3), fetch)
    assert conn.execute(
        "SELECT complete FROM ingest_runs WHERE source = 'baseball-savant/league-pitches-append'"
    ).fetchone() == (False,)


def test_default_start_follows_the_stored_data(conn: duckdb.DuckDBPyConnection) -> None:
    got = []
    run_append(conn, None, date(2025, 6, 5), lambda d: got.append(d) or pd.DataFrame())
    assert got[0] == date(2025, 5, 29)  # last stored 2025-06-01, minus the 3-day overlap
    empty = duckdb.connect(":memory:")
    initialize(empty)
    with pytest.raises(ValueError, match="--start"):
        run_append(empty, None, date(2026, 4, 1), lambda d: pd.DataFrame())


def test_an_ingest_before_cutover_writes_rows_and_membership(
    conn: duckdb.DuckDBPyConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    from padres_analytics.ingest import statcast_events
    from padres_analytics.ingest.runs import ShortReplyError

    frame = pd.DataFrame(
        [
            {"game_type": "R", "game_date": "2025-06-01", "game_pk": 1, "at_bat_number": 1,
             "pitch_number": n, "pitch_type": "FF", "player_name": "Pitcher, A",
             **dict.fromkeys(("release_speed", "pfx_x", "pfx_z", "plate_x", "plate_z", "sz_top",
                              "sz_bot", "release_pos_x", "release_pos_z"), float("nan"))}
            for n in (1, 2)
        ]
    )  # fmt: skip
    monkeypatch.setattr("pybaseball.statcast_pitcher", lambda *a: frame)
    assert statcast_events.ingest_pitches(conn, 2025, 111, source="roster") == 2
    assert conn.execute(
        "SELECT sources, display_name FROM statcast_tracked_players"
    ).fetchall() == [(["roster"], "Pitcher, A")]
    monkeypatch.setattr("pybaseball.statcast_pitcher", lambda *a: pd.DataFrame())
    with pytest.raises(ShortReplyError):  # an empty reply does not take a pitcher's season away
        statcast_events.ingest_pitches(conn, 2025, 111)
    assert conn.execute("SELECT count(*) FROM statcast_tracked_players").fetchone() == (1,)
    assert conn.execute(
        "SELECT count(*) FROM statcast_pitches WHERE pitcher_id = 111"
    ).fetchone() == (2,)


def test_a_day_that_fails_to_parse_is_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    import importlib

    from padres_analytics.ingest import league_append

    calls: list[object] = []

    def flaky(start: date, end: date) -> pd.DataFrame:
        calls.append(start)
        if len(calls) < 3:
            raise pd.errors.ParserError("Error tokenizing data")
        return day_frame("2026-04-01")

    module = importlib.import_module("pybaseball.statcast")
    monkeypatch.setattr(module, "_small_request", flaky)
    monkeypatch.setattr(league_append.time, "sleep", lambda s: None)
    assert len(league_append._fetch_day(date(2026, 4, 1))) == 2
    calls.clear()
    monkeypatch.setattr(
        module, "_small_request", lambda *a: calls.append(1) or (_ for _ in ()).throw(OSError("x"))
    )
    with pytest.raises(OSError):
        league_append._fetch_day(date(2026, 4, 1))
    assert len(calls) == 3


def test_an_early_spring_day_reaches_savant(monkeypatch: pytest.MonkeyPatch) -> None:
    import importlib

    from padres_analytics.ingest import league_append

    asked: list[date] = []
    monkeypatch.setattr(
        importlib.import_module("pybaseball.statcast"),
        "_small_request",
        lambda start, end: asked.append(start) or day_frame("2026-03-05"),
    )
    assert len(league_append._fetch_day(date(2026, 3, 5))) == 2
    assert asked == [date(2026, 3, 5)]


def test_c9_ignores_float_noise_and_reports_savant_revisions(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    old_tables(conn)
    seed_tracked(conn)
    conn.execute("UPDATE statcast_pitches SET plate_z = 2.0000000000000004")  # CSV round-trip
    conn.execute("UPDATE statcast_batter_pitches SET pitch_type = 'SL', delta_run_exp = -0.2")
    result = c9(conn)
    assert (result.status, result.sample) == ("pass", [])
    assert {(t, col, s) for t, col, s, _, _ in c9_revisions(conn)} == {
        ("statcast_batter_pitches", "pitch_type", 2025),
        ("statcast_batter_pitches", "delta_run_exp", 2025),
    }


def test_c9_stays_strict_on_type_and_on_real_numeric_gaps(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    old_tables(conn)
    seed_tracked(conn)
    conn.execute("UPDATE statcast_batter_pitches SET type = 'S' WHERE pitch_number = 1")
    conn.execute("UPDATE statcast_pitches SET plate_z = 2.001")
    result = c9(conn)
    assert result.status == "fail"
    assert {row[0] for row in result.sample} == {"statcast_batter_pitches", "statcast_pitches"}


def test_c9_skips_only_the_accepted_pitches(
    conn: duckdb.DuckDBPyConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    from padres_analytics.storage import history

    def failing() -> list[tuple[object, ...]]:
        return conn.execute(history._c9_sql()).fetchall()

    old_tables(conn)
    seed_tracked(conn)
    conn.execute("DELETE FROM statcast_batter_pitches WHERE pitch_number = 2")  # view-only row
    create_views(conn, temporary=True)
    accept = ("statcast_batter_pitches", 222, 1, 1, 2)
    monkeypatch.setattr(history, "C9_ACCEPTED", ((*accept, 0, 1),))
    assert failing() == []
    monkeypatch.setattr(history, "C9_ACCEPTED", ((*accept, 1, 0),))  # recorded the other way
    assert len(failing()) == 2
    monkeypatch.setattr(history, "C9_ACCEPTED", (("statcast_batter_pitches", 222, 1, 1, 1, 0, 1),))
    assert len(failing()) == 2  # a third discrepancy, and an exception that no longer holds
    league(conn, "2025-06-01", 1, 6, 1)  # a new pitch: view-only for pitcher 111 and batter 222
    monkeypatch.setattr(history, "C9_ACCEPTED", ((*accept, 0, 1),))
    assert {r[0] for r in failing()} == {"statcast_pitches", "statcast_batter_pitches"}
