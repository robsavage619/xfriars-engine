from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import duckdb
import pytest

from padres_analytics.storage.schemas import initialize
from padres_analytics.study import release as rl

NOW = datetime(2027, 6, 1, 9, 0)
PASS = {f"C{i}": "pass" for i in range(1, 6)}


@pytest.fixture
def db(tmp_path: Path) -> duckdb.DuckDBPyConnection:
    conn = duckdb.connect(str(tmp_path / "p.db"))
    initialize(conn)
    conn.execute(
        "CREATE TABLE xw_ids_seen (source VARCHAR, id_column VARCHAR, source_id VARCHAR, "
        "rows BIGINT, first_season INTEGER, last_season INTEGER, person_key VARCHAR)"
    )
    conn.execute(
        "CREATE TABLE xw_ambiguous (kind VARCHAR, source VARCHAR, source_id VARCHAR, "
        "detail VARCHAR)"
    )
    conn.executemany(
        "INSERT INTO xw_ids_seen VALUES ('statcast', 'batter', ?, 10, 2020, 2024, ?)",
        [("1", "pA"), ("2", "pB"), ("3", None), ("4", "pD"), ("5", "pE")],
    )
    conn.execute("INSERT INTO xw_ambiguous VALUES ('source_id_maps_to_many_people', "
                 "'statcast', '4', '2')")  # fmt: skip
    conn.execute("INSERT INTO xw_ambiguous VALUES ('person_has_many_ids_in_source', "
                 "'statcast', 'pE', '2')")  # fmt: skip
    conn.execute(
        "CREATE TABLE xw_register_ids (key_kind VARCHAR, key_value VARCHAR, person_key VARCHAR)"
    )
    conn.execute("CREATE TABLE games (game_date DATE, batter INTEGER)")
    conn.execute("INSERT INTO games VALUES ('2024-04-01', 1), ('2024-09-30', 2)")
    return conn


def test_lookup_classifies_every_id_and_drops_none(db):
    out = rl.lookup(db, "statcast", ["1", "2", "3", "4", "5", "9", "1"])
    assert [m["source_id"] for m in out["mapped"]] == ["1", "2"]
    reasons = {e["source_id"]: e["reason"] for e in out["excluded"]}
    assert reasons == {"3": "unmapped", "4": "ambiguous", "5": "ambiguous", "9": "unseen"}
    assert out["counts"] == {"cohort": 7, "distinct": 6, "mapped": 2, "excluded": 4}
    assert "10 rows" in next(e for e in out["excluded"] if e["source_id"] == "3")["detail"]


def test_omitted_or_unrun_checks_fail_the_release(db):
    out = rl.release(db, "s1", ["C1", "C6"], {"C1": "pass", "C6": "not_run"}, now=NOW)
    assert out["verdict"] == "fail" and out["problems"] == ["check_C6 not_run"]
    out = rl.release(db, "s1", ["C1", "C6"], {"C1": "pass"}, now=NOW)
    assert out["problems"] == ["check_C6 absent"]
    assert db.execute("SELECT COUNT(*) FROM lab_releases").fetchone()[0] == 2


MAPPED = {"source": "statcast", "ids": ["1"]}


def test_cross_source_requires_c1_to_c5_and_the_capability(db):
    out = rl.release(db, "s", [], {**PASS, "C3": "fail"}, cross_source=True, cohort=MAPPED, now=NOW)
    assert out["problems"] == ["check_C3 fail", "capability_cross-source-person unsupported"]
    ok = rl.release(
        db, "s", [], PASS, {rl.CROSS_SOURCE: True}, cohort=MAPPED, cross_source=True, now=NOW
    )
    assert ok["verdict"] == "pass"
    gap = {k: v for k, v in PASS.items() if k != "C2"}
    out = rl.release(
        db, "s", [], gap, {rl.CROSS_SOURCE: True}, cohort=MAPPED, cross_source=True, now=NOW
    )
    assert out["problems"] == ["check_C2 absent"]


def test_a_release_that_checks_nothing_fails(db):
    out = rl.release(db, "s", [], {}, now=NOW)
    assert out["verdict"] == "fail" and out["problems"] == ["no_requirements: nothing was checked"]


def test_a_cross_source_release_without_a_cohort_fails(db):
    out = rl.release(db, "s", [], PASS, {rl.CROSS_SOURCE: True}, cross_source=True, now=NOW)
    assert out["verdict"] == "fail"
    assert out["problems"] == ["cross_source_needs_cohort: no cohort was looked up"]


def test_excluded_players_fail_until_excepted_and_counts_are_kept(db):
    cohort = {"source": "statcast", "ids": ["1", "2", "3", "9"]}
    out = rl.release(db, "s", [], {}, cohort=cohort, now=NOW)
    assert out["verdict"] == "fail" and out["problems"] == ["unaccepted_exclusions 2 of 4"]
    assert out["counts"]["mapped"] == 2 and len(out["excluded"]) == 2
    rl.accept_exception(db, "s", "statcast", "3", "no MLB career", "rob", NOW)
    rl.accept_exception(db, "s", "statcast", "9", "retired before 2015", "rob", NOW)
    out = rl.release(db, "s", [], {}, cohort=cohort, now=datetime(2027, 6, 2))
    assert out["verdict"] == "pass" and out["counts"]["excluded_accepted"] == 2
    assert all(e["accepted"] for e in out["excluded"])
    other = rl.release(db, "other-study", [], {}, cohort=cohort, now=datetime(2027, 6, 3))
    assert other["verdict"] == "fail"


def test_exception_needs_the_lookup_to_show_the_id_excluded(db):
    with pytest.raises(rl.ReleaseError, match="maps cleanly"):
        rl.accept_exception(db, "s", "statcast", "1", "because", "rob", NOW)
    with pytest.raises(rl.ReleaseError, match="reason"):
        rl.accept_exception(db, "s", "statcast", "3", " ", "rob", NOW)
    assert db.execute("SELECT COUNT(*) FROM lab_release_exceptions").fetchone()[0] == 0


def test_fields_and_date_coverage_are_checked_separately(db):
    span = {"games.game_date": (date(2024, 4, 1), date(2024, 9, 30))}
    ok = rl.release(db, "s", [], {}, fields=["games.batter"], dates=span, now=NOW)
    assert ok["verdict"] == "pass"
    wide = {"games.game_date": (date(2023, 1, 1), date(2024, 9, 30))}
    bad = rl.release(db, "s", [], {}, fields=["games.nope"], dates=wide, now=NOW)
    assert bad["problems"][0] == "field_missing games.nope"
    assert bad["problems"][1].startswith("dates_short games.game_date")
    with pytest.raises(rl.ReleaseError):
        rl.release(db, "s", [], {}, fields=["games; DROP TABLE games.x"], now=NOW)


def test_release_row_is_stored_with_the_pin_and_latest_reads_it(db, tmp_path):
    f = tmp_path / "trades.db"
    f.write_bytes(b"x" * 10)
    pin = rl.trade_lab_version(f)
    assert pin.startswith("trades.db 10 bytes modified ")
    rl.release(db, "s", ["C1"], {"C1": "pass"}, trade_lab=pin, now=NOW)
    row = rl.latest(db, "s")
    assert row is not None and row["trade_lab_version"] == pin and row["verdict"] == "pass"
    assert rl.latest(db, "none") is None


def _seen(db, source: str, rows: list[tuple[str, str | None]]) -> None:
    db.executemany(f"INSERT INTO xw_ids_seen VALUES ('{source}', 'id', ?, 5, 2020, 2024, ?)", rows)


def test_a_person_merged_in_lahman_is_ambiguous_for_a_statcast_cohort(db):
    # the referee's case: the conflict is filed under lahman_people, the cohort is statcast
    _seen(db, "lahman_people", [("mcclubo01", "pM"), ("mcclubo02", "pM")])
    _seen(db, "statcast", [("600", "pM"), ("601", "pClean")])
    db.execute("INSERT INTO xw_ambiguous VALUES ('person_has_many_ids_in_source', "
               "'lahman_people', 'pM', '2')")  # fmt: skip
    out = rl.lookup(db, "statcast", ["600", "601"])
    assert [m["source_id"] for m in out["mapped"]] == ["601"]
    assert out["excluded"] == [{"source_id": "600", "reason": "ambiguous", "detail": "person pM"}]


def test_a_bbref_retro_disagreement_taints_both_people_in_any_source(db):
    _seen(db, "lahman_people", [("hughesa01", "pBbref")])
    _seen(db, "retrosheet_game_logs", [("hughs101", "pRetro"), ("other001", "pOther")])
    db.execute("INSERT INTO xw_ambiguous VALUES ('lahman_bbref_retro_disagree', "
               "'lahman_people', 'hughesa01', 'bbref -> pBbref, retro -> pRetro')")  # fmt: skip
    out = rl.lookup(db, "retrosheet_game_logs", ["hughs101", "other001"])
    assert [m["source_id"] for m in out["mapped"]] == ["other001"]
    assert [e["source_id"] for e in out["excluded"]] == ["hughs101"]


def test_a_shared_register_id_taints_every_person_who_holds_it(db):
    db.executemany("INSERT INTO xw_register_ids VALUES ('mlbam', '777', ?)", [("pX",), ("pY",)])
    _seen(db, "bwar", [("xx01", "pX"), ("yy01", "pY"), ("zz01", "pZ")])
    db.execute("INSERT INTO xw_ambiguous VALUES ('register_id_shared', 'mlbam', '777', '2')")
    out = rl.lookup(db, "bwar", ["xx01", "yy01", "zz01"])
    assert [m["source_id"] for m in out["mapped"]] == ["zz01"]


def test_a_bwar_mlb_id_disagreement_taints_that_person_elsewhere(db):
    _seen(db, "bwar", [("pierzaj01", "pPierz")])
    _seen(db, "statcast", [("800", "pPierz")])
    db.execute("INSERT INTO xw_ambiguous VALUES ('bwar_mlb_id_disagrees', 'bwar', "
               "'pierzaj01', 'bWAR mlb_id 1 vs register 2')")  # fmt: skip
    assert rl.lookup(db, "statcast", ["800"])["excluded"][0]["reason"] == "ambiguous"
