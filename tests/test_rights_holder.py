from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Any

import duckdb
import pytest

from padres_analytics.ingest import league_transactions as lt
from padres_analytics.ingest import roster_snapshots
from padres_analytics.storage.schemas import initialize
from padres_analytics.study import rights_holder as rh

SD, LAD, AAA = 135, 119, 4904


@pytest.fixture
def db(tmp_path: Path) -> duckdb.DuckDBPyConnection:
    conn = duckdb.connect(str(tmp_path / "p.db"))
    initialize(conn)
    conn.execute(
        "INSERT INTO milb_clubs VALUES (2026, ?, 'El Paso', 11, 'AAA', 1, 'PCL', ?, TRUE, NULL, ?)",
        [AAA, SD, datetime(2026, 4, 1)],
    )
    return conn


def put(
    db,
    tid: int,
    eff: str,
    code: str,
    frm: int | None,
    to: int | None,
    pid: int = 7,
    effective: str | None = None,
) -> None:
    leg: dict[str, Any] = {
        "transaction_id": tid, "txn_date": eff, "effective_date": effective or eff,
        "resolution_date": None,
        "type_code": code, "type_desc": code, "description": code, "from_team_id": frm,
        "to_team_id": to, "player_id": pid, "player_name": "P",
    }  # fmt: skip
    lt._store(db, lt.index_legs([leg]), datetime.fromisoformat(eff), "stats_api")


def state(db, as_of: str, pid: int = 7) -> tuple[str, int | None]:
    row = rh.resolve(db, date.fromisoformat(as_of), "dated")[pid]
    return row["state"], row["team_id"]


def test_midseason_trade_and_option_never_give_two_owners(db):
    put(db, 1, "2026-01-10", "SFA", None, AAA)  # minor-league deal resolves to the parent
    put(db, 2, "2026-07-30", "TR", SD, LAD)
    put(db, 3, "2026-08-02", "OPT", LAD, AAA)  # an option is not a rights move
    assert state(db, "2026-07-29") == ("held", SD)
    assert state(db, "2026-07-30") == ("held", LAD)
    assert state(db, "2026-09-01") == ("held", LAD)


def test_a_traded_player_has_left_before_his_reporting_day(db):
    put(db, 1, "2026-01-10", "SFA", None, SD)
    put(db, 2, "2026-07-30", "TR", SD, LAD, effective="2027-03-19")
    assert state(db, "2026-07-29") == ("held", SD)
    assert state(db, "2026-11-20") == ("held", LAD)


def test_release_then_unmapped_signing_then_nothing(db):
    put(db, 1, "2026-03-01", "REL", SD, None)
    assert state(db, "2026-03-02") == ("unsigned", None)
    put(db, 2, "2026-04-01", "SFA", None, 9999)  # a club with no known parent
    assert state(db, "2026-04-02") == ("unknown", None)
    assert 8 not in rh.resolve(db, date(2026, 5, 1), "dated")


def test_same_day_chain_is_followed_and_a_conflict_is_disputed(db):
    put(db, 1, "2026-07-30", "TR", SD, LAD)
    put(db, 2, "2026-07-30", "TR", LAD, 147)
    put(db, 3, "2026-07-30", "SFA", None, SD, pid=8)
    put(db, 4, "2026-07-30", "SFA", None, LAD, pid=8)
    assert state(db, "2026-07-30") == ("held", 147)
    assert state(db, "2026-07-30", pid=8) == ("disputed", None)


def test_a_newer_40_man_confirms_or_disputes(db, monkeypatch):
    def capture(team: int, when: str, *ids: int) -> None:
        monkeypatch.setattr(roster_snapshots, "_now", lambda: datetime.fromisoformat(when))
        players = [{"player_id": i, "player_name": "P"} for i in ids]
        roster_snapshots.capture(db, team, players=players)

    put(db, 1, "2026-05-01", "TR", SD, LAD)
    capture(SD, "2026-06-01", 7, 9, 10)
    capture(LAD, "2026-06-01", 10)
    assert state(db, "2026-06-02") == ("disputed", None)  # listed by SD after a trade to LAD
    assert state(db, "2026-06-02", pid=9) == ("held", SD)  # listing alone is evidence
    assert state(db, "2026-06-02", pid=10) == ("disputed", None)  # two clubs list him
    put(db, 2, "2026-06-01", "TR", SD, LAD)
    assert state(db, "2026-06-02") == ("held", LAD)  # a same-day move beats the listing


def test_rule_5_purchases_count_retirement_is_unknown_and_loans_are_ignored(db):
    put(db, 1, "2026-01-10", "SFA", None, SD)
    put(db, 2, "2026-02-01", "R5", SD, LAD)
    put(db, 3, "2026-03-01", "LON", LAD, 9999)  # a loan moves no rights
    assert state(db, "2026-03-02") == ("held", LAD)
    put(db, 4, "2026-04-01", "RET", None, LAD)  # a club may keep a retired player's rights
    assert state(db, "2026-04-02") == ("unknown", None)
    put(db, 5, "2026-05-01", "SFA", None, SD, pid=0)  # the feed's placeholder id
    assert 0 not in rh.resolve(db, date(2026, 5, 2), "dated")
