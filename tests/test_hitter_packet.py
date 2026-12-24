"""The private hitter page keeps each kind of evidence to its own claim (offline)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import duckdb
import numpy as np
import pytest

from padres_analytics.storage.schemas import initialize
from padres_analytics.study import hitter_packet as hp
from padres_analytics.study.forecast_ledger import Ledger, LedgerError, baseball_day

OPENING = date(2026, 4, 1)
NOW = datetime(2026, 8, 10, 12, tzinfo=UTC)


@pytest.fixture
def conn() -> duckdb.DuckDBPyConnection:
    """Player 1 goes from .300 to .600 on-base at game 60; player 2 never moves."""
    c = duckdb.connect()
    initialize(c)
    c.execute(
        "CREATE TABLE player_game_batting (player_id INTEGER, player_name VARCHAR, season INTEGER, "
        "game_date DATE, game_pk INTEGER, ab INTEGER, hits INTEGER, bb INTEGER, hbp INTEGER)"
    )
    c.execute(
        "CREATE TABLE team_rosters (team_id INTEGER, season INTEGER, roster_type VARCHAR, "
        "player_id INTEGER, player_name VARCHAR, status VARCHAR)"
    )
    rng = np.random.default_rng(4)
    rows = []
    for pid, after in ((1, 0.60), (2, 0.30)):
        for g in range(150):
            hits = int(rng.binomial(4, after if g >= 60 else 0.30))
            rows.append((pid, f"P{pid}", 2026, OPENING + timedelta(days=g), g, 4, hits, 0, 0))
    c.executemany(
        "INSERT INTO player_game_batting (player_id, player_name, season, game_date, game_pk, ab, "
        "hits, bb, hbp) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        rows,
    )
    for pid in (1, 2):
        c.execute(
            "INSERT INTO team_rosters (team_id, season, roster_type, player_id, player_name, "
            "status) VALUES (135, 2026, '40Man', ?, 'x', 'Active')",
            [pid],
        )
    c.execute(
        "INSERT INTO game_schedule (game_pk, season, game_date, status, home_team_id, ingested_at) "
        "SELECT DISTINCT game_pk, season, game_date, 'F', 135, TIMESTAMP '2027-01-01' "
        "FROM player_game_batting"
    )
    return c


def _packet(conn: duckdb.DuckDBPyConnection, as_of: date) -> dict:
    return hp.hitter_packet(
        conn, 2026, as_of, prevalence=0.05, snapshot_sha256="a" * 64, made_at=NOW
    )


def test_a_real_change_is_named_and_a_steady_hitter_stays_unresolved(conn) -> None:
    changed, steady = _packet(conn, NOW.date())["hitters"]

    assert changed["claim"].startswith("possible change, check it: on_base")
    assert changed["watchlist_place"] == 1
    assert steady["claim"].startswith("unresolved")
    reached, pa = conn.execute(
        "SELECT sum(hits), sum(ab) FROM player_game_batting WHERE player_id = 2 AND game_date <= ?",
        [NOW.date()],
    ).fetchone()
    assert steady["forecast"]["prediction"]["p"] == pytest.approx(reached / pa)


def test_later_games_do_not_move_an_earlier_page(conn) -> None:
    before = _packet(conn, date(2026, 7, 1))
    conn.execute("UPDATE player_game_batting SET hits = 4 WHERE game_date > DATE '2026-07-01'")

    assert _packet(conn, date(2026, 7, 1)) == before


def test_the_approach_reading_never_becomes_a_claim_about_results() -> None:
    assert hp.conclude([], True).startswith("approach reading cleared")
    assert "none is forecast" in hp.conclude([], True)
    assert "possible change" not in hp.conclude([], True)


def test_a_hitter_with_few_plate_appearances_is_not_called_tested(conn) -> None:
    assert _packet(conn, date(2026, 4, 20))["hitters"][0]["claim"].startswith("not tested")


def test_the_ledger_takes_a_fresh_forecast_and_refuses_a_late_one(conn, tmp_path: Path) -> None:
    ledger = Ledger(tmp_path, "real")
    fresh = _packet(conn, NOW.date())["hitters"][0]["forecast"]
    ledger.start_run(NOW.date(), hp.MODEL_VERSION, [1], NOW)
    ledger.add(fresh, NOW)
    late = _packet(conn, date(2026, 7, 1))["hitters"][0]["forecast"]

    assert ledger.verify() == 2
    with pytest.raises(LedgerError, match="too late"):
        ledger.add(late, NOW)


def test_every_hitter_on_the_page_is_recorded_once(conn, tmp_path: Path) -> None:
    ledger, page = Ledger(tmp_path, "real"), _packet(conn, NOW.date())
    assert hp.record(ledger, page, NOW) == 2
    size, head = ledger.verify(), ledger.head()

    later = NOW + timedelta(hours=2)
    again = hp.hitter_packet(
        conn, 2026, NOW.date(), prevalence=0.05, snapshot_sha256="a" * 64, made_at=later
    )
    assert hp.record(ledger, again, later) == 2
    assert (ledger.verify(), ledger.head()) == (size, head)
    got = ledger.report(later)
    assert (got["runs"], got["forecasts"], got["gaps"]) == (1, 2, 0)


def test_a_page_about_the_past_is_not_recorded(conn, tmp_path: Path) -> None:
    ledger = Ledger(tmp_path, "real")
    with pytest.raises(LedgerError, match="too late"):
        hp.record(ledger, _packet(conn, date(2026, 7, 1)), NOW)
    assert ledger.verify() == 0


def test_a_hitter_yet_to_bat_is_named_on_the_page(conn) -> None:
    conn.execute(
        "INSERT INTO team_rosters (team_id, season, roster_type, player_id, player_name, status) "
        "VALUES (135, 2026, '40Man', 3, 'x', 'Active')"
    )
    page = _packet(conn, NOW.date())
    assert page["not_batted"] == [3]
    assert [h["player_id"] for h in page["hitters"]] == [1, 2]


@pytest.mark.parametrize(("age", "code", "lines"), [(0, 0, 3), (30, 1, 0)])
def test_the_command_records_only_when_asked_and_keeps_the_page(
    conn, tmp_path: Path, monkeypatch, age: int, code: int, lines: int
) -> None:
    from contextlib import nullcontext

    from typer.testing import CliRunner

    from padres_analytics import cli

    today = baseball_day(datetime.now(UTC))
    conn.execute("UPDATE player_game_batting SET game_date = game_date + ?", [(today - NOW.date()).days])  # noqa: E501  # fmt: skip
    store, out, book = tmp_path / "store.db", tmp_path / "page.json", tmp_path / "book"
    store.write_bytes(b"x")
    monkeypatch.setattr(cli, "DUCKDB_PATH", store)
    monkeypatch.setattr("padres_analytics.storage.db.connect", lambda **_: nullcontext(conn))
    args = ["lab", "hitter-packet", "2026", str(today - timedelta(days=age)), "--out", str(out)]

    assert CliRunner().invoke(cli.app, args).exit_code == 0
    assert not book.exists()
    got = CliRunner().invoke(cli.app, [*args, "--record", str(book)])
    assert got.exit_code == code, got.output
    assert out.exists() and Ledger(book, "real").verify() == lines


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ("DELETE FROM player_game_batting WHERE game_pk = 131", "1 finished games"),
        ("UPDATE game_schedule SET ingested_at = '2026-08-10'", "last refreshed 2026-08-10"),
        ("DELETE FROM game_schedule", "no 2026 schedule"),
        # A refresh just after midnight cannot see a late game that was still being played.
        ("UPDATE game_schedule SET ingested_at = '2026-08-11 00:20'", "last refreshed 2026-08-11"),
    ],
)
def test_a_page_from_an_old_store_is_not_recorded(conn, tmp_path: Path, change, why) -> None:
    conn.execute(change)
    ledger, page = Ledger(tmp_path, "real"), _packet(conn, NOW.date())
    with pytest.raises(LedgerError, match=why):
        hp.record(ledger, page, NOW)
    assert ledger.verify() == 0


def test_a_found_change_adds_a_second_answer(conn) -> None:
    conn.execute(
        "CREATE TABLE player_season_batting (player_id INTEGER, season INTEGER, pa INTEGER, "
        "obp VARCHAR, bb INTEGER, so INTEGER)"
    )
    conn.execute(
        "INSERT INTO player_season_batting (player_id, season, pa, obp, bb, so) "
        "SELECT 100 + i, 2025, 500, '.330', 40, 100 FROM range(400) t(i)"
    )
    one = _packet(conn, NOW.date())["hitters"][0]
    assert [a["name"] for a in one["forecast"]["alternatives"]] == [
        "last_season_only",
        "after_change",
    ]
    after = one["forecast"]["alternatives"][1]["p"]
    assert after > one["forecast"]["prediction"]["p"] + 0.02
