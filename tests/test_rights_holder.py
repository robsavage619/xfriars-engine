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


class Feed:
    """The league feed, returning whatever wording it holds today."""

    def __init__(self) -> None:
        self.legs: list[dict[str, Any]] = []

    def league_transaction_legs(self, start: date, end: date) -> list[dict[str, Any]]:
        return self.legs


def test_the_holder_follows_a_trade_through_correction_return_and_withdrawal(db):
    feed = Feed()

    def load(day: int, legs: list[dict[str, Any]]) -> dict[str, Any]:
        feed.legs = legs
        got = lt.load_window_range(
            db, date(2026, 12, 8), date(2026, 12, 12), feed,
            now=datetime(2026, 12, day), today=date(2026, 12, 20),
        )  # fmt: skip
        return got["windows"][0]

    def holder(day: int) -> int | None:
        got = rh.resolve(db, date(2026, 12, 20), "dated", known_at=datetime(2026, 12, day, 12)).get(
            7
        )
        return got["team_id"] if got else None

    def trade(to: int, tid: int = 1, pid: int = 7) -> dict[str, Any]:
        return {
            "transaction_id": tid, "txn_date": "2026-12-10", "effective_date": "2026-12-10",
            "resolution_date": None, "type_code": "TR", "type_desc": "Trade",
            "description": f"to {to}", "from_team_id": SD, "to_team_id": to,
            "player_id": pid, "player_name": "P",
        }  # fmt: skip

    others = [trade(LAD, tid, tid) for tid in range(100, 120)]
    put(db, 50, "2026-01-10", "SFA", None, SD)
    load(13, [*others, trade(LAD)])
    load(14, [*others, trade(142)])
    load(15, [*others, trade(LAD)])
    load(16, others)
    assert load(17, [])["suspect"]
    load(18, [*others, trade(LAD)])

    wanted = {13: LAD, 14: 142, 15: LAD, 16: SD, 17: SD, 18: LAD}
    assert {day: holder(day) for day in wanted} == wanted
    events = db.execute("SELECT count(*) FROM transaction_leg_events").fetchone()
    again = load(19, feed.legs)
    assert (again["new"], again["changed"], again["withdrawn"]) == (0, 0, 0)
    assert db.execute("SELECT count(*) FROM transaction_leg_events").fetchone() == events


def test_a_replay_before_the_first_observation_says_it_cannot_answer(db):
    put(db, 1, "2024-01-10", "SFA", None, SD)
    first = db.execute("SELECT min(first_observed_at) FROM transaction_legs").fetchone()[0]
    note = lt.basis_note(db, date(2024, 1, 9), "known")
    assert note["answerable"] is False
    assert str(first.date()) in str(note)
    assert lt.basis_note(db, first.date(), "known")["answerable"] is True


def test_the_command_says_what_a_players_answer_rests_on(db, monkeypatch):
    import json

    from typer.testing import CliRunner

    from padres_analytics.cli import app

    put(db, 1, "2026-01-10", "SFA", None, SD)
    path = db.execute("SELECT path FROM duckdb_databases() WHERE path IS NOT NULL").fetchone()[0]
    db.close()
    monkeypatch.setattr(
        "padres_analytics.storage.db.connect", lambda **_: duckdb.connect(path, read_only=True)
    )
    args = ["lab", "rights-holder", "--player", "7", "--as-of", "2026-07-01"]
    out = json.loads(CliRunner().invoke(app, args).stdout)
    assert (out["state"], out["team_id"]) == ("held", SD)
    assert "not what was known then" in out["note"] and out["known_from"] == "2026-01-10"
