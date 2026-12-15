"""History-layer views and join checks against small fixtures (no real data)."""

from __future__ import annotations

import duckdb
import pytest

from padres_analytics.storage.history import create_views, run_checks
from padres_analytics.storage.schemas import initialize

NO_BWAR = "xw_ids_seen without hist.bwar_player_seasons"


@pytest.fixture
def conn() -> duckdb.DuckDBPyConnection:
    c = duckdb.connect(":memory:")
    initialize(c)
    c.execute("CREATE TABLE batting_stance (player_id INTEGER, season INTEGER)")
    c.execute(
        "INSERT INTO lahman_teams (yearID, lgID, teamID, franchID, teamIDBR, teamIDretro, W, L) "
        "SELECT y.range, 'NL', f.franch_id, f.franch_id, f.franch_id, f.franch_id, 81, 81 "
        "FROM team_franchise_seed f, range(2010, 2026) y"
    )
    c.execute(
        "CREATE TABLE standings (team_id INTEGER, season INTEGER, wins INTEGER, losses INTEGER)"
    )
    c.execute(
        "INSERT INTO standings SELECT f.mlb_team_id, y.range, 81, 81 "
        "FROM team_franchise_seed f, range(2010, 2026) y"
    )
    return c


def c6(conn: duckdb.DuckDBPyConnection):
    assert create_views(conn, temporary=True) == [NO_BWAR]
    (result,) = run_checks(conn, ("C6",))
    return result


def test_seed_is_thirty_distinct_franchises(conn: duckdb.DuckDBPyConnection) -> None:
    row = conn.execute(
        "SELECT count(*), count(DISTINCT mlb_team_id), count(DISTINCT statcast_abbr) "
        "FROM team_franchise_seed"
    ).fetchone()
    assert row == (30, 30, 30)
    assert conn.execute(
        "SELECT mlb_team_id, statcast_abbr FROM team_franchise_seed WHERE franch_id = 'SDP'"
    ).fetchone() == (135, "SD")


def test_c6_passes_on_matching_records(conn: duckdb.DuckDBPyConnection) -> None:
    assert c6(conn).status == "pass"


def test_c6_names_a_wl_difference(conn: duckdb.DuckDBPyConnection) -> None:
    conn.execute("UPDATE standings SET wins = 82 WHERE team_id = 135 AND season = 2024")
    result = c6(conn)
    assert result.status == "fail"
    assert result.sample == [(2024, 135, "W-L 82-81 vs Lahman 81-81")]


def test_c6_fails_on_an_unseeded_franchise(conn: duckdb.DuckDBPyConnection) -> None:
    conn.execute("DELETE FROM team_franchise_seed WHERE franch_id = 'SDP'")
    result = c6(conn)
    assert result.status == "fail"
    assert any("Lahman SDP has no standings row" in str(r[2]) for r in result.sample)


def test_c6_fails_on_a_missing_season(conn: duckdb.DuckDBPyConnection) -> None:
    conn.execute("DELETE FROM standings WHERE season = 2020")
    conn.execute("DELETE FROM lahman_teams WHERE yearID = 2020")
    result = c6(conn)
    assert result.status == "fail"
    assert result.sample == [(2020, None, "0 standings rows, 0 Lahman rows (want 30 each)")]


def test_c6_fails_when_two_lahman_teams_share_a_franchise(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    conn.execute(
        "INSERT INTO lahman_teams (yearID, lgID, teamID, franchID, teamIDBR, teamIDretro, W, L) "
        "VALUES (2015, 'NL', 'SD2', 'SDP', 'x', 'x', 81, 81)"
    )
    assert c6(conn).status == "fail"


def test_missing_inputs_mean_not_run_never_pass() -> None:
    c = duckdb.connect(":memory:")
    assert "xw_team_season" in create_views(c, temporary=True)
    (result,) = run_checks(c, ("C6",))
    assert result.status == "not_run"


REG = (
    "INSERT INTO people_register (person_key, mlbam_id, retro_id, bbref_id, register_commit) "
    "VALUES (?, ?, ?, ?, 'c')"
)


def people(
    conn: duckdb.DuckDBPyConnection, *rows: tuple[str, int | None, str | None, str | None]
) -> None:
    for row in rows:
        conn.execute(REG, list(row))


def failing(conn: duckdb.DuckDBPyConnection, name: str):
    create_views(conn, temporary=True)
    (result,) = run_checks(conn, (name,))
    return result


def test_statcast_ids_map_through_mlbam_and_an_unknown_one_is_named(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    people(conn, ("p1", 100, "aaaaa001", "aaaaa01"))
    conn.execute(
        "INSERT INTO statcast_all_pitches (batter, pitcher, fielder_2, season) "
        "VALUES (100, 100, 100, 2024), (100, 999, NULL, 2025)"
    )
    result = failing(conn, "C1")
    assert result.status == "fail"
    assert [r[:3] for r in result.sample] == [("statcast", "pitcher", "999")]
    conn.execute("DELETE FROM statcast_all_pitches WHERE pitcher = 999")
    assert failing(conn, "C1").status == "pass"


def test_retrosheet_unmapped_must_equal_the_allowlist_both_ways(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    people(conn, ("p1", 100, "aaaaa001", "aaaaa01"))
    conn.execute(
        "INSERT INTO retrosheet_events (GAME_ID, EVENT_ID, BAT_ID, PIT_ID, season) "
        "VALUES ('A', 1, 'aaaaa001', 'qqqqq111', 1940)"
    )
    conn.execute(
        "INSERT INTO retrosheet_game_logs (game_date, season, source_file, hp_umpire_id) "
        "VALUES ('1940-04-01', 1940, '1940', 'umpir101')"
    )
    new = failing(conn, "C2")
    assert (new.status, [r[:2] for r in new.sample]) == (
        "fail",
        [("not allowlisted", "qqqqq111"), ("not allowlisted", "umpir101")],
    )
    conn.execute(
        "INSERT INTO xw_allowlist (source, source_id, reason) VALUES "
        "('retrosheet', 'qqqqq111', 'not in the register'), "
        "('retrosheet', 'umpir101', 'umpire, not a player')"
    )
    assert failing(conn, "C2").status == "pass"
    conn.execute("DELETE FROM retrosheet_events")
    stale = failing(conn, "C2")
    assert (stale.status, stale.sample[0][:2]) == ("fail", ("stale allowlist entry", "qqqqq111"))


def test_a_missing_or_empty_id_is_not_an_unmapped_person(conn: duckdb.DuckDBPyConnection) -> None:
    people(conn, ("p1", 100, "aaaaa001", "aaaaa01"))
    conn.execute(
        "INSERT INTO retrosheet_events (GAME_ID, EVENT_ID, BAT_ID, PIT_ID, season) "
        "VALUES ('A', 1, 'aaaaa001', '', 2000), ('A', 2, 'aaaaa001', NULL, 2000)"
    )
    assert failing(conn, "C2").status == "pass"


def test_retrosheet_game_log_and_event_ids_are_checked_by_column(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    people(conn, ("p1", 100, "aaaaa001", "aaaaa01"))
    conn.execute(
        "INSERT INTO retrosheet_game_logs (game_date, season, source_file, hp_umpire_id) "
        "VALUES ('2000-04-01', 2000, '2000', 'zzzzz999')"
    )
    conn.execute(
        "INSERT INTO retrosheet_events (GAME_ID, EVENT_ID, BAT_ID, season) "
        "VALUES ('A', 1, 'aaaaa001', 2000), ('A', 2, 'qqqqq111', 2000)"
    )
    create_views(conn, temporary=True)
    rows = conn.execute(
        "SELECT source, id_column, source_id FROM xw_unmapped ORDER BY 1"
    ).fetchall()
    assert rows == [
        ("retrosheet_events", "BAT_ID", "qqqqq111"),
        ("retrosheet_game_logs", "hp_umpire_id", "zzzzz999"),
    ]


def lahman(conn: duckdb.DuckDBPyConnection, pid: str, bbref: str | None, retro: str | None) -> None:
    conn.execute(
        "INSERT INTO lahman_people (playerID, bbrefID, retroID, debut, finalGame) "
        "VALUES (?, ?, ?, '2000-04-01', '2010-09-30')",
        [pid, bbref, retro],
    )


def test_lahman_maps_by_bbref_then_falls_back_to_retro(conn: duckdb.DuckDBPyConnection) -> None:
    people(conn, ("p1", None, "aaaaa001", "aaaaa01"), ("p2", None, "bbbbb002", None))
    lahman(conn, "aaaaa01", "aaaaa01", None)
    lahman(conn, "bbbbb02", None, "bbbbb002")
    create_views(conn, temporary=True)
    got = dict(
        conn.execute(
            "SELECT source_id, person_key FROM xw_person WHERE source = 'lahman_people'"
        ).fetchall()
    )
    assert got == {"aaaaa01": "p1", "bbbbb02": "p2"}


def test_lahman_unmapped_must_equal_the_allowlist_both_ways(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    people(conn, ("p1", None, "aaaaa001", "aaaaa01"))
    lahman(conn, "aaaaa01", "aaaaa01", None)
    lahman(conn, "ghost01", "ghost01", None)
    new = failing(conn, "C3")
    assert (new.status, new.sample[0][:2]) == ("fail", ("not allowlisted", "ghost01"))
    conn.execute(
        "INSERT INTO xw_allowlist (source, source_id, reason) "
        "VALUES ('lahman_people', 'ghost01', 'no register row')"
    )
    assert failing(conn, "C3").status == "pass"
    conn.execute(
        "INSERT INTO xw_allowlist (source, source_id, reason) "
        "VALUES ('lahman_people', 'old01', 'was unmapped')"
    )
    stale = failing(conn, "C3")
    assert (stale.status, stale.sample[0][:2]) == ("fail", ("stale allowlist entry", "old01"))


def test_an_allowlist_entry_needs_a_reason(conn: duckdb.DuckDBPyConnection) -> None:
    with pytest.raises(duckdb.ConstraintException):
        conn.execute(
            "INSERT INTO xw_allowlist (source, source_id, reason) VALUES ('bwar', 'x01', '  ')"
        )


def test_two_people_sharing_an_id_are_ambiguous(conn: duckdb.DuckDBPyConnection) -> None:
    people(conn, ("p1", 100, "aaaaa001", "aaaaa01"), ("p2", 100, "bbbbb002", "bbbbb02"))
    conn.execute("INSERT INTO statcast_all_pitches (batter, season) VALUES (100, 2024)")
    result = failing(conn, "C5")
    kinds = {r[0] for r in result.sample}
    assert result.status == "fail"
    assert kinds == {"source_id_maps_to_many_people", "register_id_shared"}


def test_a_lahman_player_whose_bbref_and_retro_disagree_is_ambiguous(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    people(conn, ("p1", None, "aaaaa001", "aaaaa01"), ("p2", None, "bbbbb002", "bbbbb02"))
    lahman(conn, "mixed01", "aaaaa01", "bbbbb002")
    result = failing(conn, "C5")
    assert result.status == "fail"
    assert result.sample[0][:3] == ("lahman_bbref_retro_disagree", "lahman_people", "mixed01")


def test_bwar_checks_do_not_run_without_the_attached_history_database(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    assert failing(conn, "C4").status == "not_run"


def reject(conn: duckdb.DuckDBPyConnection, pid: str, claim: str) -> None:
    conn.execute(
        "INSERT INTO xw_lahman_rejections (player_id, claim, evidence, reviewer) "
        "VALUES (?, ?, 'class: two different people', 'Rob')",
        [pid, claim],
    )


def lahman_keys(conn: duckdb.DuckDBPyConnection) -> dict[str, str | None]:
    create_views(conn, temporary=True)
    return dict(
        conn.execute(
            "SELECT source_id, person_key FROM xw_person WHERE source = 'lahman_people'"
        ).fetchall()
    )


def test_a_rejected_claim_is_dropped_and_the_other_claim_keeps_the_key(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    people(conn, ("p1", None, "aaaaa001", "aaaaa01"), ("p2", None, "bbbbb002", "bbbbb02"))
    lahman(conn, "mixed01", "aaaaa01", "bbbbb002")
    reject(conn, "mixed01", "retro")
    assert lahman_keys(conn) == {"mixed01": "p1"}


def test_rejecting_both_claims_leaves_the_record_unmapped(conn: duckdb.DuckDBPyConnection) -> None:
    people(conn, ("p1", None, "aaaaa001", "aaaaa01"))
    lahman(conn, "wrong01", "aaaaa01", "aaaaa001")
    reject(conn, "wrong01", "both")
    assert lahman_keys(conn) == {"wrong01": None}
    unmapped = conn.execute("SELECT source_id FROM xw_unmapped").fetchall()
    assert unmapped == [("wrong01",)]


def test_rejecting_one_of_two_records_on_a_person_separates_the_people(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    people(conn, ("p1", None, "aaaaa001", "aaaaa01"))
    lahman(conn, "aaaaa01", "aaaaa01", None)
    lahman(conn, "other01", None, "aaaaa001")
    before = failing(conn, "C5")
    assert (before.status, before.sample[0][0]) == ("fail", "person_has_many_ids_in_source")
    reject(conn, "other01", "retro")
    assert lahman_keys(conn) == {"aaaaa01": "p1", "other01": None}
    assert failing(conn, "C5").status == "pass"


def test_a_rejection_resolves_its_disagreement_and_others_remain(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    people(conn, ("p1", None, "aaaaa001", "aaaaa01"), ("p2", None, "bbbbb002", "bbbbb02"))
    lahman(conn, "mixed01", "aaaaa01", "bbbbb002")
    lahman(conn, "mixed02", "aaaaa01", "bbbbb002")
    reject(conn, "mixed01", "retro")
    result = failing(conn, "C5")
    assert [r[:3] for r in result.sample if r[0] == "lahman_bbref_retro_disagree"] == [
        ("lahman_bbref_retro_disagree", "lahman_people", "mixed02")
    ]


def test_a_rejection_needs_evidence_and_a_known_claim(conn: duckdb.DuckDBPyConnection) -> None:
    with pytest.raises(duckdb.ConstraintException):
        conn.execute(
            "INSERT INTO xw_lahman_rejections (player_id, claim, evidence, reviewer) "
            "VALUES ('x01', 'retro', '  ', 'Rob')"
        )
    with pytest.raises(duckdb.ConstraintException):
        conn.execute(
            "INSERT INTO xw_lahman_rejections (player_id, claim, evidence, reviewer) "
            "VALUES ('x01', 'mlbam', 'e', 'Rob')"
        )
