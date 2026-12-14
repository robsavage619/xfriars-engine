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


def test_cross_source_requires_c1_to_c5_and_the_capability(db):
    out = rl.release(db, "s", [], {**PASS, "C3": "fail"}, cross_source=True, now=NOW)
    assert out["problems"] == ["check_C3 fail", "capability_cross-source-person unsupported"]
    ok = rl.release(db, "s", [], PASS, {rl.CROSS_SOURCE: True}, cross_source=True, now=NOW)
    assert ok["verdict"] == "pass"
    gap = {k: v for k, v in PASS.items() if k != "C2"}
    out = rl.release(db, "s", [], gap, {rl.CROSS_SOURCE: True}, cross_source=True, now=NOW)
    assert out["problems"] == ["check_C2 absent"]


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
