from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import duckdb
import pytest

from padres_analytics.storage.schemas import SCHEMA_VERSION, initialize
from padres_analytics.study import consent as cs
from padres_analytics.study.rights_import import consent_state

T0 = datetime(2026, 12, 14, 12, 0)


@pytest.fixture
def db(tmp_path: Path) -> duckdb.DuckDBPyConnection:
    conn = duckdb.connect(str(tmp_path / "p.db"))
    initialize(conn)
    return conn


def lab(tmp_path: Path, rows: list[tuple[int | None, float | None, date]]) -> Path:
    path = tmp_path / "trades.db"
    with duckdb.connect(str(path)) as c:
        c.execute(
            "CREATE TABLE bref_contract_players (mlb_player_id INTEGER, service_time DOUBLE, "
            "as_of DATE)"
        )
        c.executemany("INSERT INTO bref_contract_players VALUES (?, ?, ?)", rows)
    return path


def test_version_and_default_unknown(db):
    assert db.execute("SELECT max(version) FROM schema_version").fetchone() == (SCHEMA_VERSION,)
    assert consent_state(db, 1, "no_trade", T0) == "unknown"


def test_confirmed_needs_source_and_evidence(db):
    with pytest.raises(cs.ConsentError):
        cs.record(db, 1, "no_trade", "confirmed_present", "", "x", now=T0)
    with pytest.raises(cs.ConsentError):
        cs.record(db, 1, "no_trade", "confirmed_present", "club notes", " ", now=T0)
    assert db.execute("SELECT count(*) FROM consent_terms").fetchone() == (0,)
    cs.record(db, 1, "no_trade", "confirmed_present", "club notes", "full NTC", now=T0)
    assert consent_state(db, 1, "no_trade", T0) == "confirmed_present"


def test_recorded_now_is_invisible_to_the_past(db):
    cs.record(db, 1, "no_trade", "confirmed_none", "src", "ev", now=T0)
    assert consent_state(db, 1, "no_trade", datetime(2026, 6, 30)) == "unknown"


def test_expiry_does_not_fall_back(db):
    cs.record(
        db, 1, "no_trade", "confirmed_present", "old", "ev", date(2026, 6, 1), datetime(2025, 1, 1)
    )
    cs.record(db, 1, "no_trade", "confirmed_none", "new", "ev", date(2027, 3, 1), T0)
    assert consent_state(db, 1, "no_trade", datetime(2027, 3, 1)) == "confirmed_none"
    assert consent_state(db, 1, "no_trade", datetime(2027, 3, 2)) == "unknown"


def test_opposite_confirmation_is_disputed(db):
    cs.record(db, 1, "no_trade", "confirmed_none", "a", "ev", now=T0)
    out = cs.record(db, 1, "no_trade", "confirmed_present", "b", "ev", now=datetime(2026, 12, 15))
    assert out["stored_state"] == "disputed" and out["conflict"]["prior_source"] == "a"
    assert consent_state(db, 1, "no_trade", datetime(2026, 12, 16)) == "disputed"
    same = cs.record(db, 2, "no_trade", "confirmed_none", "a", "ev", now=T0)
    again = cs.record(db, 2, "no_trade", "confirmed_none", "b", "ev", now=datetime(2026, 12, 15))
    assert same["conflict"] is None and again["stored_state"] == "confirmed_none"


def test_csv_is_all_or_nothing(db, tmp_path):
    head = "player_id,term_kind,state,source,evidence,valid_through\n"
    good = "1,no_trade,confirmed_present,src,quote,\n"
    bad = "2,no_trade,confirmed_present,,quote,\n"
    path = tmp_path / "c.csv"
    path.write_text(head + good + bad)
    with pytest.raises(cs.ConsentError, match="line 3"):
        cs.import_csv(db, path, T0)
    assert db.execute("SELECT count(*) FROM consent_terms").fetchone() == (0,)
    path.write_text(head + good)
    assert cs.import_csv(db, path, T0)["recorded"] == 1


def test_ten_and_five_rule_expiry_margin_and_rerun(db, tmp_path):
    snap = date(2026, 11, 12)
    src = lab(tmp_path, [(1, 6.1, snap), (2, 9.6, snap), (3, None, snap), (4, 12.0, snap),
                         (5, 9.4, snap), (None, 5.0, snap)])  # fmt: skip
    out = cs.derive_ten_and_five(db, src, T0)
    assert out["recorded"] == 2 and out["at_or_above_margin"] == 2 and out["no_service_time"] == 1
    assert consent_state(db, 1, "ten_and_five", datetime(2030, 2, 28)) == "confirmed_none"
    assert consent_state(db, 1, "ten_and_five", datetime(2030, 3, 2)) == "unknown"
    assert consent_state(db, 5, "ten_and_five", datetime(2027, 2, 28)) == "confirmed_none"
    assert consent_state(db, 5, "ten_and_five", datetime(2027, 3, 2)) == "unknown"
    assert consent_state(db, 2, "ten_and_five", T0) == "unknown"
    assert consent_state(db, 1, "no_trade", datetime(2026, 12, 20)) == "unknown"
    assert cs.derive_ten_and_five(db, src, T0)["already_recorded"] == 2
    assert db.execute("SELECT count(*) FROM consent_terms").fetchone() == (2,)


def test_in_season_snapshot_that_could_reach_ten_is_skipped(db, tmp_path):
    src = lab(tmp_path, [(1, 9.2, date(2027, 6, 1))])
    assert cs.derive_ten_and_five(db, src, T0)["could_reach_this_season"] == 1


def test_summary_counts_expired(db):
    cs.record(db, 1, "no_trade", "confirmed_present", "a", "ev", now=T0)
    cs.record(db, 2, "ten_and_five", "confirmed_none", "b", "ev", date(2027, 3, 1), T0)
    out = cs.summary(db, datetime(2027, 4, 1))
    assert out["expired"] == 1
    assert out["players_by_term_and_state"]["ten_and_five"] == {"unknown": 1}
    assert out["players_by_term_and_state"]["no_trade"] == {"confirmed_present": 1}
