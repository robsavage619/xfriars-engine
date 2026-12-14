from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pytest

from padres_analytics.ingest import league_transactions as lt
from padres_analytics.ingest import roster_snapshots as rs
from padres_analytics.ingest.mlb_api import MlbApiError
from padres_analytics.storage.schemas import SCHEMA_VERSION, initialize

NOW = datetime(2026, 12, 14, 12, 0)


def leg(tid: int, player: int | None, desc: str = "x", **kw: Any) -> dict[str, Any]:
    base = {
        "transaction_id": tid, "txn_date": "2026-12-10", "effective_date": "2026-12-10",
        "resolution_date": None, "type_code": "TR", "type_desc": "Trade", "description": desc,
        "from_team_id": 135, "to_team_id": 119, "player_id": player, "player_name": "P",
    }  # fmt: skip
    return {**base, **kw}


class Stub:
    def __init__(self, by_window: dict[date, list[dict[str, Any]] | Exception]) -> None:
        self.by_window = by_window

    def league_transaction_legs(self, start: date, end: date) -> list[dict[str, Any]]:
        got = self.by_window.get(start, [])
        if isinstance(got, Exception):
            raise got
        return got


@pytest.fixture
def db(tmp_path: Path) -> duckdb.DuckDBPyConnection:
    conn = duckdb.connect(str(tmp_path / "p.db"))
    initialize(conn)
    return conn


def make_source(path: Path) -> Path:
    c = duckdb.connect(str(path))
    c.execute(
        "CREATE TABLE transactions (transaction_id INT, leg_index INT, date DATE, "
        "effective_date DATE, resolution_date DATE, type_code VARCHAR, type_desc VARCHAR, "
        "description VARCHAR, from_team_id INT, from_team_name VARCHAR, to_team_id INT, "
        "to_team_name VARCHAR, player_id INT, player_name VARCHAR, season INT, source VARCHAR, "
        "ingested_at TIMESTAMP)"
    )
    stamp = datetime(2026, 11, 29)

    def row(tid, day, eff, code, desc, src, frm: int | None = 135, to: int | None = 119, pid=7):
        return (tid, 0, day, eff, None, code, "d", desc, frm, "F", to, "T", pid, "P",
                int(day[:4]), src, stamp)  # fmt: skip

    api = "mlb-stats-api"
    rows = [
        row(1, "2012-07-31", "2012-07-31", "TR", "a", api),
        row(1, "2012-07-31", "2012-07-31", "TR", "b", api, 119, 135, 8),
        row(2, "2009-12-01", None, "SC", "old", api, 135, None, 9),
        row(3, "2011-01-01", None, "SC", "retro", "retrosheet", 135, None, 9),
        row(None, "2013-01-01", None, "SC", "nokey", api, 135, None, 9),
    ]
    c.executemany("INSERT INTO transactions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    c.close()
    return path


def test_leg_index_ignores_feed_order_and_hash_tracks_text():
    a, b = leg(1, 7, "a"), leg(1, 8, "b")
    one = {(r["player_id"], r["leg_index"]) for r in lt.index_legs([a, b])}
    two = {(r["player_id"], r["leg_index"]) for r in lt.index_legs([b, a])}
    assert one == two == {(7, 0), (8, 1)}
    assert lt.leg_hash(a) != lt.leg_hash(leg(1, 7, "corrected"))


def test_import_scope_counts_marks_retrospective_and_is_idempotent(db, tmp_path):
    src = make_source(tmp_path / "t.db")
    before = src.read_bytes()
    out = lt.import_from_trade_lab(db, src, NOW)
    assert (out["source_rows"], out["rejected"], out["new"]) == (3, 1, 2)
    rows = db.execute("SELECT observed_via, lag_days FROM transaction_legs").fetchall()
    assert {r[0] for r in rows} == {"trade_lab"} and min(r[1] for r in rows) > 5000
    again = lt.import_from_trade_lab(db, src, NOW)
    assert again["new"] == 0
    assert db.execute("SELECT count(*) FROM transaction_legs").fetchone()[0] == 2
    assert src.read_bytes() == before


def test_load_windows_idempotent_correction_quiet_and_failure(db):
    start = date(2026, 12, 1)
    second = start + timedelta(days=31)
    stub = Stub({start: [leg(10, 7, "a")], second: MlbApiError("boom")})
    out = lt.load_window_range(db, start, date(2026, 12, 14), stub, NOW, date(2026, 12, 14))
    assert out["failed"] == []
    out = lt.load_window_range(db, start, date(2026, 12, 14), stub, NOW, date(2026, 12, 14))
    assert db.execute("SELECT count(*) FROM transaction_legs").fetchone()[0] == 1
    stub.by_window[start] = [leg(10, 7, "corrected")]
    out = lt.load_window_range(db, start, date(2026, 12, 14), stub, NOW, date(2026, 12, 14))
    assert out["windows"][0]["changed"] == 1
    assert db.execute("SELECT count(*) FROM transaction_legs").fetchone()[0] == 2
    quiet = lt.load_window_range(
        db, date(2026, 12, 2), date(2026, 12, 3), Stub({}), NOW, date(2026, 12, 14)
    )
    assert quiet["windows"][0]["rows"] == 0
    assert (
        db.execute(
            "SELECT count(*) FROM transaction_loads WHERE row_count = 0 AND status = 'ok'"
        ).fetchone()[0]
        == 1
    )
    bad = Stub({date(2026, 11, 1): MlbApiError("boom"), date(2026, 12, 2): [leg(11, 7)]})
    out = lt.load_window_range(
        db, date(2026, 11, 1), date(2026, 12, 14), bad, NOW, date(2026, 12, 14)
    )
    assert out["failed"] == ["2026-11-01..2026-12-01"]
    assert (
        db.execute("SELECT count(*) FROM transaction_loads WHERE status='failed'").fetchone()[0]
        == 1
    )


def test_range_limits(db):
    stub = Stub({})
    for lo, hi in ((date(2026, 12, 1), date(2026, 12, 20)), (date(2009, 12, 1), date(2010, 1, 5))):
        with pytest.raises(lt.LegsError, match="BAD_RANGE"):
            lt.load_window_range(db, lo, hi, stub, NOW, date(2026, 12, 14))
    assert db.execute("SELECT count(*) FROM transaction_loads").fetchone()[0] == 0


def test_readers_separate_event_time_from_knowledge_time(db, tmp_path):
    lt.import_from_trade_lab(db, make_source(tmp_path / "t.db"), NOW)
    assert lt.known_by(db, date(2013, 1, 1)) == []
    assert len(lt.dated_by(db, date(2013, 1, 1))) == 2
    assert len(lt.known_by(db, date(2026, 11, 29))) == 2
    with pytest.raises(TypeError):
        lt.known_by(db)  # type: ignore[call-arg]


def test_checks_report_gaps_base_misses_one_sided_and_live_depth(db, tmp_path):
    lt.import_from_trade_lab(db, make_source(tmp_path / "t.db"), NOW)
    stub = Stub({date(2026, 12, 5): [leg(20, 7, to_team_id=None, effective_date="2026-12-13")]})
    lt.load_window_range(db, date(2026, 12, 5), date(2026, 12, 14), stub, NOW, date(2026, 12, 14))
    db.execute(
        "CREATE TABLE mlb_transactions_league (transaction_id INT, team_id INT, "
        "transaction_date DATE, type_code VARCHAR)"
    )
    db.execute("INSERT INTO mlb_transactions_league VALUES (1, 135, '2012-07-31', 'TR')")
    db.execute("INSERT INTO mlb_transactions_league VALUES (999, 135, '2014-01-01', 'TR')")
    out = lt.check(db)
    assert out["one_sided_trades"]["sample"] == [20]
    assert out["coverage_gaps"][0][0] == "2012-08-01"
    assert out["cross_checks"]["base_missing"]["sample"] == [999]
    assert out["live_vintage"]["days"] == 1 and out["live_vintage"]["first"] == "2026-12-14"
    assert [135, 2010] in out["missing_club_seasons"] and out["fail"] is True


def test_capture_all_survives_one_failing_club_and_check_all_flags_stale(db):
    players = [{"player_id": 1, "player_name": "A", "position_code": "P", "position_name": "P",
                "status": "Active", "jersey_number": "1"}]  # fmt: skip

    def fetch(club: int, kind: str) -> list[dict[str, Any]]:
        if club == 119:
            raise MlbApiError("down")
        return players

    out = rs.capture_all(db, ("40Man",), [135, 119, 108], fetch)
    assert len(out["captured"]) == 2 and out["failed"][0]["club"] == 119
    assert db.execute("SELECT count(*) FROM roster_snapshots").fetchone()[0] == 2
    problems = rs.check_all(db, 36, ("40Man",))
    assert {p["club"] for p in problems} == set(lt.CLUB_IDS) - {135, 108}
    later = rs._now() + timedelta(hours=100)
    assert any(p["club"] == 135 for p in rs.check_all(db, 36, ("40Man",), later))


def test_schema_v33_migrates_from_v32(db):
    for t in ("transaction_legs", "transaction_loads"):
        db.execute(f"DROP TABLE {t}")
    db.execute("DELETE FROM schema_version WHERE version > 32")
    db.execute("INSERT INTO schema_version (version) VALUES (32)")
    initialize(db)
    initialize(db)
    names = {
        r[0] for r in db.execute("SELECT table_name FROM information_schema.tables").fetchall()
    }
    assert {"transaction_legs", "transaction_loads"} <= names
    assert db.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] == SCHEMA_VERSION


def test_cli_import_and_check(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from padres_analytics.cli import app

    path = tmp_path / "cli.db"
    conn = duckdb.connect(str(path))
    initialize(conn)
    conn.close()
    monkeypatch.setattr("padres_analytics.storage.db.DUCKDB_PATH", path)
    run = CliRunner()
    done = run.invoke(
        app, ["lab", "import-transactions", "--db", str(make_source(tmp_path / "t.db"))]
    )
    assert done.exit_code == 0 and json.loads(done.output)["new"] == 2
    checked = run.invoke(app, ["lab", "transactions-check"])
    assert checked.exit_code == 0 and "live_vintage" in checked.output
    assert (
        run.invoke(app, ["lab", "import-transactions", "--db", str(tmp_path / "no.db")]).exit_code
        == 2
    )


def test_cli_load_requires_exactly_one_of_start_and_days(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from padres_analytics.cli import app

    path = tmp_path / "cli2.db"
    conn = duckdb.connect(str(path))
    initialize(conn)
    conn.close()
    monkeypatch.setattr("padres_analytics.storage.db.DUCKDB_PATH", path)
    run = CliRunner()
    assert run.invoke(app, ["lab", "load-transactions"]).exit_code == 2
    both = ["lab", "load-transactions", "--start", "2026-12-01", "--days", "3"]
    assert run.invoke(app, both).exit_code == 2
