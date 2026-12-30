"""Tests for the data-coverage preflight."""

from __future__ import annotations

from datetime import date

import duckdb
import pytest

from padres_analytics.storage.coverage import (
    APPROACH_TREND,
    BATTING_STANCE,
    CONTRACT,
    GAME_HISTORY,
    HISTORICAL_TRANSACTIONS,
    LEAGUE_TRANSACTIONS,
    NEGRO_LEAGUE_HISTORY,
    PLAY_BY_PLAY_HISTORY,
    SEASON_LUCK,
    STATCAST_HISTORY,
    SWING_PATH_CHANGE,
    TEAM_SEASON_HISTORY,
    CoverageReport,
    DomainSpec,
    StaleDataError,
    _classify,
    audit,
    can_support,
    default_season,
    expected_through,
    require_fresh,
)


def _spec(**kw: object) -> DomainSpec:
    base: dict[str, object] = {
        "domain": "D",
        "table": "t",
        "granularity": "season-agg",
        "needs_current": True,
        "needs_baseline": False,
        "min_players": 100,
        "supports": (SEASON_LUCK,),
    }
    base.update(kw)
    return DomainSpec(**base)  # type: ignore[arg-type]


def test_classify_empty() -> None:
    status, _ = _classify(_spec(), 2026, rows=0, seasons=(), n_players=0)
    assert status == "EMPTY"


def test_classify_stale_when_current_season_missing() -> None:
    status, reason = _classify(_spec(), 2026, rows=10, seasons=(2024,), n_players=200)
    assert status == "STALE"
    assert "2024" in reason and "2026" in reason


def test_classify_partial_when_too_few_players() -> None:
    status, reason = _classify(_spec(), 2026, rows=10, seasons=(2026,), n_players=1)
    assert status == "PARTIAL"
    assert "1 players" in reason


def test_classify_ok_state_only_flags_missing_baseline() -> None:
    spec = _spec(needs_baseline=True)
    status, reason = _classify(spec, 2026, rows=500, seasons=(2026,), n_players=500)
    assert status == "OK"
    assert "no prior-year baseline" in reason


def test_audit_runs_against_real_schema(padres_db: duckdb.DuckDBPyConnection) -> None:
    """Empty (freshly initialized) DB: one report per domain, nothing supported."""
    reports = audit(padres_db)
    assert len(reports) == len(CONTRACT)
    # Every domain is empty, so no capability is backed.
    assert all(not r.supports for r in reports)
    ok, _ = can_support(reports, SEASON_LUCK)
    assert ok is False


def test_can_support_gates_change_claims() -> None:
    """A change claim with no prior-season baseline is blocked, even if OK."""
    reports = [
        CoverageReport(
            domain="Pitch-level",
            table="statcast_batter_pitches",
            granularity="pitch",
            rows=2000,
            seasons=(2026,),  # current only — no baseline
            latest_date=None,
            n_players=200,
            status="OK",
            supports=(),
            blocks=(APPROACH_TREND,),
            reason="current only",
        )
    ]
    ok, why = can_support(reports, APPROACH_TREND)
    assert ok is False
    assert "blocked" in why


def test_can_support_unknown_capability() -> None:
    ok, why = can_support([], SWING_PATH_CHANGE)
    assert ok is False
    assert "no domain" in why


# ── staleness by date ────────────────────────────────────────────────────────


def _season(wins: int, losses: int, games: int, last: date) -> duckdb.DuckDBPyConnection:
    conn = duckdb.connect()
    conn.execute("CREATE TABLE standings (season INT, team_id INT, wins INT, losses INT)")
    conn.execute("INSERT INTO standings VALUES (2026, 135, ?, ?)", [wins, losses])
    conn.execute("CREATE TABLE game_box (game_date DATE)")
    conn.executemany("INSERT INTO game_box VALUES (?)", [[last]] * games)
    return conn


def test_a_finished_season_is_not_stale_in_winter() -> None:
    conn = _season(91, 71, 162, date(2026, 9, 27))
    require_fresh(conn, 2026, date(2027, 1, 1))


def test_a_replay_of_august_does_not_expect_september() -> None:
    conn = _season(91, 71, 162, date(2026, 9, 27))
    assert expected_through(conn, 2026, date(2026, 8, 15)) == date(2026, 8, 15)
    assert expected_through(conn, 2026, date(2026, 12, 29)) == date(2026, 9, 27)


def test_a_season_that_stopped_syncing_is_stale() -> None:
    conn = _season(50, 48, 98, date(2026, 7, 18))
    with pytest.raises(StaleDataError):
        require_fresh(conn, 2026, date(2026, 12, 8))


def test_default_season_rolls_over_at_opening_day() -> None:
    assert default_season(date(2027, 1, 1)) == 2026
    assert default_season(date(2027, 4, 1)) == 2027


# ── closed historical record (Negro Leagues, 1920-1948) ─────────────────────


def _load_negro_leagues(conn: duckdb.DuckDBPyConnection, seasons: range) -> None:
    rows = [
        (pid, season, 1, "hitting", "-", 430, "{}")
        for season in seasons
        for pid in range(season * 100, season * 100 + 80)
    ]
    conn.executemany(
        "INSERT INTO negro_league_season_stats "
        "(player_id, season, team_id, group_type, position, league_id, stats_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        rows,
    )


def test_negro_league_record_backs_history_only_when_every_season_is_in(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    _load_negro_leagues(padres_db, range(1920, 1949))
    ok, why = can_support(audit(padres_db), NEGRO_LEAGUE_HISTORY)
    assert ok, why

    padres_db.execute("DELETE FROM negro_league_season_stats WHERE season = 1931")
    ok, why = can_support(audit(padres_db), NEGRO_LEAGUE_HISTORY)
    assert not ok
    assert "1931" in why


def test_negro_league_record_is_not_stale_in_a_later_year(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    _load_negro_leagues(padres_db, range(1920, 1949))
    ok, why = can_support(audit(padres_db, date(2030, 7, 1)), NEGRO_LEAGUE_HISTORY)
    assert ok, why


def _load_league_transactions(conn: duckdb.DuckDBPyConnection, seasons: range) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS mlb_transactions_league (transaction_id INTEGER, "
        "team_id INTEGER, transaction_date DATE, type_code VARCHAR, type_desc VARCHAR, "
        "description VARCHAR, player_ids INTEGER[], player_names VARCHAR[], "
        "ingested_at TIMESTAMP DEFAULT now(), PRIMARY KEY (transaction_id, team_id))"
    )
    conn.executemany(
        "INSERT INTO mlb_transactions_league (transaction_id, team_id, transaction_date) "
        "VALUES (?, ?, ?)",
        [
            (season * 100 + team, 108 + team, date(season, 6, 1))
            for season in seasons
            for team in range(30)
        ],
    )


def test_league_transactions_back_the_capability_only_when_every_club_season_is_in(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    _load_league_transactions(padres_db, range(2010, 2026))
    ok, why = can_support(audit(padres_db, date(2030, 7, 1)), LEAGUE_TRANSACTIONS)
    assert ok, why

    padres_db.execute(
        "DELETE FROM mlb_transactions_league WHERE team_id = 120 AND year(transaction_date) = 2017"
    )
    ok, why = can_support(audit(padres_db), LEAGUE_TRANSACTIONS)
    assert not ok
    assert "2017 (29)" in why

    padres_db.execute("DELETE FROM mlb_transactions_league WHERE year(transaction_date) = 2012")
    ok, why = can_support(audit(padres_db), LEAGUE_TRANSACTIONS)
    assert not ok
    assert "2012" in why


def _load_retrosheet_transactions(conn: duckdb.DuckDBPyConnection, seasons: range) -> None:
    conn.executemany(
        "INSERT INTO retrosheet_transactions "
        "(line_no, season, primary_date, transaction_id, player, type, source) "
        "VALUES (?, ?, ?, ?, ?, 'T', 'test')",
        [(i, s, f"{s}0601", i, f"play{i:04d}") for i, s in enumerate(seasons)],
    )


def test_retrosheet_transactions_back_history_only_when_1880_to_2009_is_in(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    _load_retrosheet_transactions(padres_db, range(1880, 2010))
    ok, why = can_support(audit(padres_db, date(2030, 7, 1)), HISTORICAL_TRANSACTIONS)
    assert ok, why

    padres_db.execute("DELETE FROM retrosheet_transactions WHERE season = 1943")
    ok, why = can_support(audit(padres_db), HISTORICAL_TRANSACTIONS)
    assert not ok
    assert "1943" in why


@pytest.mark.parametrize(
    ("table", "season_col", "first", "last", "capability", "rows"),
    [
        ("retrosheet_game_logs", "season", 1871, 2025, GAME_HISTORY, 2430),
        ("statcast_all_pitches", "season", 2015, 2026, STATCAST_HISTORY, 700_000),
        ("statcast_bat_tracking", "season", 2023, 2026, SWING_PATH_CHANGE, 1),
        ("lahman_teams", "yearID", 1871, 2025, TEAM_SEASON_HISTORY, 30),
        ("retrosheet_events", "season", 1908, 2025, PLAY_BY_PLAY_HISTORY, 180_000),
    ],
)
def test_history_tables_back_their_capability_only_when_every_season_is_whole(
    padres_db: duckdb.DuckDBPyConnection,
    table: str,
    season_col: str,
    first: int,
    last: int,
    capability: str,
    rows: int,
) -> None:
    kind = padres_db.execute(
        "SELECT table_type FROM information_schema.tables WHERE table_name = ?", [table]
    ).fetchall()
    if kind:
        padres_db.execute(f"DROP {'VIEW' if kind[0][0] == 'VIEW' else 'TABLE'} {table}")
    padres_db.execute(
        f"CREATE TABLE {table} AS SELECT s::INTEGER AS {season_col} "
        f"FROM range({first}, {last + 1}) y(s), range({rows})"
    )
    ok, why = can_support(audit(padres_db, date(2030, 7, 1)), capability)
    assert ok, why

    gap = (first + last) // 2
    if rows > 1:  # one row is a season to a row count, not to a schedule
        padres_db.execute(
            f"DELETE FROM {table} WHERE {season_col} = {gap} AND rowid <> "
            f"(SELECT min(rowid) FROM {table} WHERE {season_col} = {gap})"
        )
        ok, why = can_support(audit(padres_db, date(2030, 7, 1)), capability)
        assert not ok
        assert f"{gap} league: 1 of " in why
    padres_db.execute(f"DELETE FROM {table} WHERE {season_col} = ?", [gap])
    ok, why = can_support(audit(padres_db, date(2030, 7, 1)), capability)
    assert not ok
    assert str(gap) in why


def test_batting_stance_backs_the_capability_only_when_every_season_is_in(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    padres_db.execute("CREATE TABLE batting_stance (player_id INTEGER, season INTEGER)")
    padres_db.executemany(
        "INSERT INTO batting_stance VALUES (?, ?)",
        [(p, s) for s in range(2023, 2027) for p in range(600)],
    )
    ok, why = can_support(audit(padres_db, date(2030, 7, 1)), BATTING_STANCE)
    assert ok, why

    padres_db.execute("DELETE FROM batting_stance WHERE season = 2024")
    ok, why = can_support(audit(padres_db, date(2030, 7, 1)), BATTING_STANCE)
    assert not ok
    assert "2024" in why


def test_window_flags_seasons_outside_the_record() -> None:
    spec = _spec(needs_current=False, min_players=0, window=(1920, 1948))
    status, reason = _classify(spec, 2026, rows=5, seasons=(*range(1920, 1949), 1949), n_players=5)
    assert status == "PARTIAL"
    assert "1949" in reason


def test_a_failing_join_proof_blocks_the_capability_it_backs(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    padres_db.execute("INSERT INTO people_register (person_key, register_commit) VALUES ('p', 'c')")
    plain = audit(padres_db)
    assert can_support(plain, "cross-source-person")[0]
    proofs = {name: "pass" for name in ("C1", "C2", "C3", "C4", "C5")}
    assert can_support(audit(padres_db, checks=proofs), "cross-source-person")[0]
    proofs["C2"] = "fail"
    ok, why = can_support(audit(padres_db, checks=proofs), "cross-source-person")
    assert not ok and "C2 fail" in why
    ok, why = can_support(audit(padres_db, checks={}), "cross-source-person")
    assert not ok and "not_run" in why


def test_the_club_crosswalk_backs_nothing_until_it_is_reviewed(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    ok, why = can_support(audit(padres_db), "negro-league-clubs")
    assert not ok and "no rows" in why


def test_audit_gives_a_date_when_the_table_stores_text(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """The laptop and iMac pitch tables hold game dates as text; the Studio desk failed on it."""
    padres_db.execute("DROP TABLE statcast_batted_balls")
    padres_db.execute(
        "CREATE TABLE statcast_batted_balls AS "
        "SELECT 1 AS player_id, 2026 AS season, '2026-09-27' AS game_date"
    )
    report = next(r for r in audit(padres_db) if r.table == "statcast_batted_balls")
    assert report.latest_date == date(2026, 9, 27)
