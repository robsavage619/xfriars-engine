from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import duckdb
import pytest

from padres_analytics.storage.schemas import SCHEMA_VERSION, initialize
from padres_analytics.study import rights_import as ri

LATE = datetime(2026, 11, 29, 12, 0)


def make_source(path: Path, *, payroll: int = 100, extra_contract: bool = False) -> Path:
    c = duckdb.connect(str(path))
    c.execute(
        "CREATE TABLE spotrac_player_contracts (spotrac_id INT, mlb_player_id INT, "
        "team_bref VARCHAR, season INT, table_type VARCHAR, base_salary BIGINT, "
        "cap_hit BIGINT, ingested_at TIMESTAMP)"
    )
    rows = [
        (1, 11, "SDP", 2026, "active", 60, 60, LATE),
        (2, 12, "SDP", 2026, "active", 40, 40, LATE),
        (3, None, "SDP", 2026, "active", 5, 5, LATE),
    ]
    if extra_contract:
        rows.append((4, 13, "SDP", 2026, "injured", 7, 7, LATE))
    c.executemany("INSERT INTO spotrac_player_contracts VALUES (?,?,?,?,?,?,?,?)", rows)
    c.execute(
        "CREATE TABLE spotrac_team_payroll (team_bref VARCHAR, season INT, active_payroll BIGINT, "
        "dead_money BIGINT, injured_payroll BIGINT, total_payroll BIGINT, ingested_at TIMESTAMP)"
    )
    c.execute(
        "INSERT INTO spotrac_team_payroll VALUES ('SDP', 2026, ?, 0, 0, ?, ?)",
        [payroll + 5, payroll + 5, LATE],
    )
    c.execute(
        "CREATE TABLE spotrac_contract_terms (mlb_player_id INT, season INT, "
        "contract_total BIGINT, contract_years INT, aav BIGINT, free_agent_year INT, "
        "ingested_at TIMESTAMP)"
    )
    c.execute("INSERT INTO spotrac_contract_terms VALUES (11, 2026, 300, 5, 60, 2030, ?)", [LATE])
    c.execute(
        "CREATE TABLE bref_contract_players (team_bref VARCHAR, as_of DATE, bref_id VARCHAR, "
        "mlb_player_id INT)"
    )
    c.execute("INSERT INTO bref_contract_players VALUES ('SDP', '2026-11-12', 'a', 11)")
    c.execute(
        "CREATE TABLE bref_contract_years (team_bref VARCHAR, as_of DATE, bref_id VARCHAR, "
        "season INT, kind VARCHAR, amount BIGINT, option_type VARCHAR, option_value BIGINT, "
        "status_if_declined VARCHAR)"
    )
    c.execute("INSERT INTO bref_contract_players VALUES ('SDP', '2026-08-01', 'a', 11)")
    c.execute(
        "INSERT INTO bref_contract_years VALUES "
        "('SDP','2026-11-12','a',2027,'option',10,'team',2,'fa')"
    )
    c.execute(
        "INSERT INTO bref_contract_years VALUES "
        "('SDP','2026-08-01','a',2027,'option',20,'team',2,'fa')"
    )
    c.execute(
        "CREATE TABLE prospect_rankings (rank_year INT, rank INT, player_name VARCHAR, "
        "fangraphs_player_id VARCHAR, org VARCHAR, position VARCHAR, fv INT, risk VARCHAR, "
        "eta INT, ingested_at TIMESTAMP)"
    )
    c.execute(
        "INSERT INTO prospect_rankings VALUES "
        "(2026, 1, 'P One', 'f1', 'SDP', 'SS', 60, 'high', 2027, ?)",
        [LATE],
    )
    c.execute(
        "CREATE TABLE draft_picks (draft_year INT, pick_round VARCHAR, pick_number INT, "
        "player_name VARCHAR, mlb_player_id INT, signing_bonus BIGINT, team_id INT, "
        "ingested_at TIMESTAMP)"
    )
    c.execute("INSERT INTO draft_picks VALUES (2025, '1', 5, 'P One', 11, 4000000, 135, ?)", [LATE])
    c.execute("INSERT INTO draft_picks VALUES (2025, '6', 165, NULL, NULL, NULL, 115, ?)", [LATE])
    c.close()
    return path


@pytest.fixture
def lab_db(tmp_path: Path) -> duckdb.DuckDBPyConnection:
    conn = duckdb.connect(str(tmp_path / "padres.db"))
    initialize(conn)
    return conn


def test_import_counts_rejects_and_leaves_source_untouched(lab_db, tmp_path):
    src = make_source(tmp_path / "trade.db")
    before = src.read_bytes()
    out = ri.import_trade_lab(lab_db, src)
    assert out["status"] == "imported"
    c = out["table_counts"]["spotrac_player_contracts"]
    assert c == {"source": 3, "imported": 2}
    assert out["rejected"]["spotrac_player_contracts"] == {"no_player_id": 1}
    assert lab_db.execute("SELECT COUNT(*) FROM contract_years").fetchone()[0] == 5
    assert out["rejected"]["draft_picks"] == {"no_player_name": 1}
    assert out["table_counts"]["draft_picks"] == {"source": 2, "imported": 1}
    assert src.read_bytes() == before


def test_second_import_of_same_data_writes_nothing(lab_db, tmp_path):
    src = make_source(tmp_path / "trade.db")
    first = ri.import_trade_lab(lab_db, src)
    second = ri.import_trade_lab(lab_db, src)
    assert second["status"] == "unchanged" and second["import_id"] == first["import_id"]
    assert lab_db.execute("SELECT COUNT(*) FROM rights_imports").fetchone()[0] == 1
    assert lab_db.execute("SELECT COUNT(*) FROM contract_years").fetchone()[0] == 5


def test_changed_source_adds_a_new_import_and_keeps_the_old(lab_db, tmp_path):
    ri.import_trade_lab(lab_db, make_source(tmp_path / "a.db"))
    out = ri.import_trade_lab(lab_db, make_source(tmp_path / "b.db", extra_contract=True))
    assert out["status"] == "imported"
    assert lab_db.execute("SELECT COUNT(*) FROM rights_imports").fetchone()[0] == 2


def test_payroll_gate_fails_outside_the_band_and_stores_nothing(lab_db, tmp_path):
    src = make_source(tmp_path / "trade.db", payroll=1000)
    with pytest.raises(ri.RightsImportError, match="PAYROLL_MISMATCH"):
        ri.import_trade_lab(lab_db, src)
    assert lab_db.execute("SELECT COUNT(*) FROM rights_imports").fetchone()[0] == 0


def test_modest_payroll_gap_passes_and_is_stored(lab_db, tmp_path):
    src = make_source(tmp_path / "trade.db", payroll=120)
    out = ri.import_trade_lab(lab_db, src)
    assert out["status"] == "imported"
    stored = lab_db.execute("SELECT payroll_ratios FROM rights_imports").fetchone()[0]
    assert "SDP-2026" in stored


def test_known_as_of_excludes_later_rows_and_is_never_substituted(lab_db, tmp_path):
    ri.import_trade_lab(lab_db, make_source(tmp_path / "trade.db"))
    assert ri.known_as_of(lab_db, "contract_years", date(2024, 6, 1)) == []
    late = ri.known_as_of(lab_db, "contract_years", date(2026, 12, 1))
    assert {r["source"] for r in late} == {"spotrac", "spotrac_terms", "bref"}
    mid = ri.known_as_of(lab_db, "contract_years", date(2026, 11, 20))
    assert {r["source"] for r in mid} == {"bref"} and mid[0]["amount"] == 10
    early = ri.known_as_of(lab_db, "contract_years", date(2026, 9, 1))
    assert [r["amount"] for r in early] == [20]
    with pytest.raises(TypeError):
        ri.known_as_of(lab_db, "contract_years")  # type: ignore[call-arg]


def test_consent_is_unknown_until_recorded_and_disputed_is_reported(lab_db, tmp_path):
    ri.import_trade_lab(lab_db, make_source(tmp_path / "trade.db"))
    now = datetime(2026, 12, 14)
    assert lab_db.execute("SELECT COUNT(*) FROM consent_terms").fetchone()[0] == 0
    assert ri.consent_state(lab_db, 11, "no_trade", now) == "unknown"
    lab_db.execute(
        "INSERT INTO consent_terms (player_id, term_kind, state, source, recorded_at) "
        "VALUES (11, 'no_trade', 'disputed', 'test', ?)",
        [now],
    )
    assert ri.consent_state(lab_db, 11, "no_trade", now) == "disputed"
    assert ri.consent_state(lab_db, 11, "no_trade", datetime(2026, 12, 1)) == "unknown"
    with pytest.raises(ValueError):
        ri.consent_state(lab_db, 11, "bogus", now)


def test_coverage_reports_roster_counts_and_thin_past(lab_db, tmp_path):
    ri.import_trade_lab(lab_db, make_source(tmp_path / "trade.db"))
    assert ri.coverage(lab_db)["roster"] == "no roster snapshot"
    lab_db.execute(
        "INSERT INTO roster_snapshots VALUES ('s', 135, 2026, '40Man', ?, 't', 2, 'h')",
        [datetime(2026, 12, 14)],
    )
    lab_db.execute(
        "INSERT INTO roster_snapshot_players VALUES ('s', 11, 'P One', 'P', 'P', 'A', '1')"
    )
    lab_db.execute(
        "INSERT INTO roster_snapshot_players VALUES ('s', 99, 'Nobody', 'P', 'P', 'A', '2')"
    )
    out = ri.coverage(lab_db, date(2024, 1, 1))
    r = out["roster"]
    assert r["players"] == 2 and r["with_contract_row"] == 1 and r["with_option_state"] == 1
    assert r["with_option_row"] == 1 and r["with_confirmed_consent"] == 0
    assert r["with_draft_record"] == 1 and r["with_prospect_record"] == 1
    assert "contract_years" in out["nothing_observed_by"]


def test_schema_v32_migrates_from_v31_and_init_is_idempotent(lab_db):
    new = (
        "rights_imports",
        "contract_years",
        "team_payroll",
        "prospect_evaluations",
        "draft_signings",
        "consent_terms",
    )
    for t in new:
        lab_db.execute(f"DROP TABLE {t}")
    lab_db.execute("DELETE FROM schema_version WHERE version = 33")
    lab_db.execute("INSERT INTO schema_version (version) VALUES (31)")
    initialize(lab_db)
    initialize(lab_db)
    have = {
        r[0] for r in lab_db.execute("SELECT table_name FROM information_schema.tables").fetchall()
    }
    assert set(new) <= have
    assert lab_db.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] == SCHEMA_VERSION


def test_cli_import_then_coverage(tmp_path, monkeypatch):
    import json

    from typer.testing import CliRunner

    from padres_analytics.cli import app

    path = tmp_path / "cli.db"
    conn = duckdb.connect(str(path))
    initialize(conn)
    conn.close()
    monkeypatch.setattr("padres_analytics.storage.db.DUCKDB_PATH", path)
    src = make_source(tmp_path / "trade.db")
    run = CliRunner()
    done = run.invoke(app, ["lab", "import-trade-lab", "--db", str(src)])
    assert done.exit_code == 0 and json.loads(done.output)["status"] == "imported"
    again = run.invoke(app, ["lab", "import-trade-lab", "--db", str(src)])
    assert json.loads(again.output)["status"] == "unchanged"
    cov = run.invoke(app, ["lab", "rights-coverage", "--as-of", "2024-01-01"])
    assert cov.exit_code == 0 and "nothing_observed_by" in cov.output
    bad = run.invoke(app, ["lab", "import-trade-lab", "--db", str(tmp_path / "missing.db")])
    assert bad.exit_code == 2


def _page(c: duckdb.DuckDBPyConnection, source: str, day: str, rows: list[tuple]) -> None:
    c.execute(
        "INSERT OR IGNORE INTO rights_imports VALUES "
        "('i', '2026-12-20', 'x', '{}', '{}', '{}', '{}', '{}')"
    )
    for team, pid, season, kind, amount in rows:
        c.execute(
            "INSERT INTO contract_years (import_id, source, team_bref, player_id, season, kind, "
            "amount, observed_on) VALUES ('i', ?, ?, ?, ?, ?, ?, ?)",
            [source, team, pid, season, kind, amount, day],
        )


def test_a_contract_leaves_a_club_when_its_newer_page_drops_it(lab_db):
    before = [("SDP", 1, 2026, "guaranteed", 5), ("SDP", 1, 2027, "guaranteed", 6)]
    before += [
        ("SDP", 2, 2027, "arb", 7),
        ("SDP", 2, 2030, "option", 9),
        ("SDP", 4, 2027, "arb", 1),
    ]
    _page(lab_db, "bref", "2026-11-12", [*before, ("NYY", 3, 2027, "arb", 8)])
    # 1 was traded to New York, 2 settled at a salary, 4 is untouched, and the page has moved on
    # from 2026
    _page(
        lab_db,
        "bref",
        "2026-12-20",
        [("SDP", 2, 2027, "guaranteed", 7), ("SDP", 4, 2027, "arb", 1)],
    )
    _page(
        lab_db,
        "bref",
        "2026-12-20",
        [("NYY", 1, 2027, "guaranteed", 6), ("NYY", 3, 2027, "arb", 8)],
    )

    def held(day: date) -> set[tuple]:
        rows = ri.known_as_of(lab_db, "contract_years", day)
        return {(r["team_bref"], r["player_id"], r["season"], r["kind"]) for r in rows}

    assert held(date(2026, 12, 21)) == {
        ("SDP", 1, 2026, "guaranteed"),
        ("SDP", 2, 2027, "guaranteed"),
        ("SDP", 4, 2027, "arb"),
        ("NYY", 1, 2027, "guaranteed"),
        ("NYY", 3, 2027, "arb"),
    }
    assert ("SDP", 1, 2027, "guaranteed") in held(date(2026, 12, 1))  # the older answer stands


def test_a_spotrac_page_speaks_only_for_its_own_season(lab_db):
    _page(lab_db, "spotrac", "2026-11-29", [("SDP", 1, 2025, "active", 5)])
    _page(
        lab_db,
        "spotrac",
        "2026-12-14",
        [("SDP", 1, 2026, "active", 6), ("SDP", 2, 2026, "active", 6)],
    )
    _page(lab_db, "spotrac", "2026-12-20", [("SDP", 1, 2026, "active", 6)])
    rows = ri.known_as_of(lab_db, "contract_years", date(2026, 12, 21))
    assert {(r["player_id"], r["season"]) for r in rows} == {(1, 2025), (1, 2026)}
