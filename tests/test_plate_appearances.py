from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import duckdb
import pytest

from padres_analytics.ingest import league_append
from padres_analytics.storage.schemas import SCHEMA_VERSION, initialize
from padres_analytics.study import plate_appearances as pa

SEASON = 2025


@pytest.fixture
def db(tmp_path: Path) -> duckdb.DuckDBPyConnection:
    conn = duckdb.connect(str(tmp_path / "p.db"))
    initialize(conn)
    return conn


def pitch(
    db, game, ab, n, batter, event=None, day="2025-06-01", half="Top", w=(None, None), gt="R"
):
    db.execute(
        "INSERT INTO statcast_all_pitches (game_pk, at_bat_number, pitch_number, batter, pitcher, "
        "events, game_date, season, game_type, inning_topbot, home_team, away_team, woba_value, "
        "woba_denom) VALUES (?, ?, ?, ?, 99, ?, ?, ?, ?, ?, 'SD', 'LAD', ?, ?)",
        [game, ab, n, batter, event, day, SEASON, gt, half, *w],
    )


def sched(db, game, status="F", day="2025-06-01", gt="R"):
    db.execute(
        "INSERT INTO game_schedule (game_pk, season, game_date, game_type, status, "
        "home_team_abbr, away_team_abbr, ingested_at) VALUES (?, ?, ?, ?, ?, 'SD', 'LAD', ?)",
        [game, SEASON, day, gt, status, datetime(2025, 10, 1)],
    )


def official(db, pid, **kw):
    db.execute(
        "CREATE TABLE IF NOT EXISTS player_season_batting (player_id INTEGER, season INTEGER, "
        "team_id INTEGER, pa INTEGER, ab INTEGER, hits INTEGER, doubles INTEGER, triples INTEGER, "
        "hr INTEGER, bb INTEGER, so INTEGER, ingested_at TIMESTAMP)"
    )
    cols = {"pa": 0, "ab": 0, "hits": 0, "doubles": 0, "triples": 0, "hr": 0, "bb": 0, "so": 0}
    cols.update(kw)
    db.execute(
        "INSERT INTO player_season_batting (player_id, season, team_id, pa, ab, hits, doubles, "
        "triples, hr, bb, so, ingested_at) VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [pid, SEASON, *cols.values(), datetime(2025, 10, 1)],
    )


def test_view_uses_last_pitch_and_flags_denominators(db):
    for n in (1, 2, 3):
        pitch(
            db,
            1,
            1,
            n,
            10,
            event="single" if n == 3 else None,
            w=(0.9, 1) if n == 3 else (None, None),
        )
    pitch(db, 1, 2, 1, 11, event="walk", w=(0.7, 1))
    pitch(db, 1, 3, 1, 12, event="sac_fly", half="Bot")
    pitch(db, 1, 4, 1, 13, event="truncated_pa")
    pitch(db, 1, 5, 1, 14)  # incomplete: no event
    rows = {
        r[0]: r
        for r in db.execute(
            "SELECT at_bat_number, last_pitch_number, is_pa, is_ab, batting_team "
            "FROM league_plate_appearances"
        ).fetchall()
    }
    assert set(rows) == {1, 2, 3, 4}
    assert rows[1][1] == 3 and rows[1][4] == "LAD"
    assert (rows[2][2], rows[2][3]) == (True, False)
    assert rows[3][4] == "SD" and rows[3][3] is False
    assert (rows[4][2], rows[4][3]) == (False, False)


def test_daily_totals(db):
    pitch(db, 1, 1, 1, 10, event="single", w=(0.9, 1))
    pitch(db, 1, 2, 1, 10, event="strikeout", w=(0.0, 1))
    row = db.execute(
        "SELECT pa, ab, h, so, woba_num, woba_denom FROM league_hitter_days WHERE batter = 10"
    ).fetchone()
    assert row == (2, 2, 1, 1, 0.9, 2)


def test_missing_game_offset_by_extra_fails_and_through_date(db):
    sched(db, 1)
    sched(db, 2)
    sched(db, 3, day="2025-09-01")
    pitch(db, 1, 1, 1, 10, event="single")
    pitch(db, 77, 1, 1, 10, event="single")
    g = pa.games(db, SEASON)
    assert g["missing_count"] == 2 and g["extra_count"] == 1 and g["extra"] == [77]
    assert pa.games(db, SEASON, date(2025, 6, 30))["missing_count"] == 1
    sched(db, 5, status="P")
    assert pa.games(db, SEASON)["scheduled"] == 3


def test_duplicates_incomplete_and_off_last_pitch(db):
    pitch(db, 1, 1, 1, 10, event="single")
    pitch(db, 1, 1, 1, 10, event="single")
    pitch(db, 1, 2, 1, 11)
    pitch(db, 1, 3, 1, 12, event="walk")
    pitch(db, 1, 3, 2, 12)
    out = pa.pitch_integrity(db, SEASON)
    assert out["duplicate_pitch_keys"] == 1 and out["incomplete_at_bats"] == 2
    assert out["events_off_last_pitch"] == 1


def test_reconcile_match_and_one_batter_off(db):
    for ab, ev in ((1, "single"), (2, "strikeout")):
        pitch(db, 1, ab, 1, 10, event=ev)
    official(db, 10, pa=2, ab=2, hits=1, so=1)
    rec = pa.reconcile_players(db, SEASON)
    assert rec["exact_matches"] == 1 and rec["league_pa_gap_ratio"] == 0
    official(db, 20, pa=5, ab=5)
    rec = pa.reconcile_players(db, SEASON)
    assert rec["largest_pa_differences"][0] == {"player_id": 20, "derived": 0, "official": 5}
    assert pa.check(db, SEASON)["fail"] is True


def test_append_checks_complete_missing_and_unverifiable(db):
    day = date(2025, 6, 1)
    pitch(db, 1, 1, 1, 10, event="single")
    assert (
        pa.append_checks(db, day, day)["games_complete"]["detail"]
        == "unverifiable: pitches but no schedule rows"
    )
    sched(db, 1)
    out = pa.append_checks(db, day, day)
    assert out["games_complete"]["ok"] and out["no_duplicates"]["ok"]
    sched(db, 2)
    out = pa.append_checks(db, day, day)
    assert not out["games_complete"]["ok"] and "[2]" in out["games_complete"]["detail"]


def test_append_run_records_the_checks(db):
    import pandas as pd

    sched(db, 1, day="2025-06-01")
    frame = pd.DataFrame(
        {"game_pk": [1], "at_bat_number": [1], "pitch_number": [1], "batter": [10], "pitcher": [9],
         "events": ["single"], "game_date": ["2025-06-01"], "game_type": ["R"], "season": [SEASON]}
    )  # fmt: skip
    league_append.run_append(db, date(2025, 6, 1), date(2025, 6, 1), lambda d: frame)
    row = db.execute(
        "SELECT checks_json FROM ingest_runs WHERE source = 'baseball-savant/league-pitches-append'"
    ).fetchone()
    assert row and '"games_complete": {"ok": true' in row[0]


def test_reconcile_without_official_table(db):
    assert "does not exist" in pa.reconcile_players(db, SEASON)["status"]


def lahman(db, ab, h, bb, so, hbp=0, sf=0, sh=0):
    db.execute(
        "INSERT INTO lahman_batting (playerID, yearID, stint, AB, H, BB, SO, HBP, SF, SH, HR) "
        "VALUES ('x', ?, 1, ?, ?, ?, ?, ?, ?, ?, 0)",
        [SEASON, ab, h, bb, so, hbp, sf, sh],
    )


def test_league_reconcile_gates_on_lahman(db):
    sched(db, 1)
    for ab, ev in ((1, "single"), (2, "strikeout"), (3, "walk")):
        pitch(db, 1, ab, 1, 10, event=ev)
    lahman(db, ab=2, h=1, bb=1, so=1)
    league = pa.reconcile_league(db, SEASON)
    assert league["official"]["pa"] == 3 and league["league_pa_gap_ratio"] == 0
    assert pa.check(db, SEASON)["gate"] == "lahman_batting"
    pitch(db, 1, 4, 1, 11, event="single")
    assert pa.reconcile_league(db, SEASON)["league_pa_gap_ratio"] > pa.PA_TOLERANCE
    assert pa.check(db, SEASON)["fail"] is True


def test_player_gap_alone_does_not_fail_when_lahman_matches(db):
    sched(db, 1)
    pitch(db, 1, 1, 1, 10, event="single")
    lahman(db, ab=1, h=1, bb=0, so=0)
    official(db, 10, pa=1, ab=1, hits=1)
    official(db, 20, pa=400, ab=380)
    out = pa.check(db, SEASON)
    assert out["players"]["largest_pa_differences"] and out["fail"] is False


def test_views_exist_after_init_and_version(db):
    names = {
        r[0] for r in db.execute("SELECT table_name FROM information_schema.tables").fetchall()
    }
    assert {"league_plate_appearances", "league_hitter_days"} <= names
    assert db.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] == SCHEMA_VERSION


def test_woba_and_xwoba_reconcile_and_a_missing_estimate_blocks(db):
    def ball(batter, ab, value, estimate):
        pitch(db, 1, ab, 1, batter, event="single", w=(value, 1))
        db.execute(
            "UPDATE statcast_all_pitches SET estimated_woba_using_speedangle = ? "
            "WHERE at_bat_number = ?",
            [estimate, ab],
        )

    ball(10, 1, 0.9, 0.5)
    pitch(db, 1, 2, 1, 10, event="walk", w=(0.7, 1))
    ball(11, 3, 0.9, None)  # no estimate: xwOBA is blocked for this batter, never filled
    ball(12, 4, 0.9, 0.9)  # published PA differs, so not compared
    for pid, n, woba, xwoba in [(10, 2, 0.800, 0.600), (11, 1, 0.900, 0.400), (12, 7, 0.1, 0.1)]:
        db.execute(
            "INSERT INTO statcast_batting_expected (player_id, player_name, year, pa, woba, "
            "est_woba, ingested_at) VALUES (?, 'x', ?, ?, ?, ?, '2025-10-01')",
            [pid, SEASON, n, woba, xwoba],
        )
    out = pa.reconcile_expected(db, SEASON)
    assert (out["published_batters"], out["same_pa"]) == (3, 2)
    assert (out["woba"]["compared"], out["woba"]["within_rounding"]) == (2, 2)
    assert (out["xwoba"]["compared"], out["xwoba"]["blocked"]) == (1, 1)
    assert out["xwoba"]["within_rounding"] == 1


def test_derived_woba_does_not_credit_an_error_or_a_bunt(db):
    pitch(db, 1, 1, 1, 10, event="field_error", w=(0.9, 1))
    pitch(db, 1, 2, 1, 10, event="sac_bunt", w=(0.2, 0))
    pitch(db, 1, 3, 1, 10, event="single", w=(0.9, 1))
    db.execute(
        "INSERT INTO statcast_batting_expected (player_id, player_name, year, pa, woba, "
        "est_woba, ingested_at) VALUES (10, 'x', ?, 3, 0.45, 0.45, '2025-10-01')",
        [SEASON],
    )
    out = pa.reconcile_expected(db, SEASON)["woba"]
    assert (out["compared"], out["within_rounding"]) == (1, 1)


def test_a_postponed_game_is_not_missing_or_extra(db):
    """The schedule keeps the first date; the pitches carry the day it was played."""
    sched(db, 1, day="2025-05-05")
    pitch(db, 1, 1, 1, 10, "single", day="2025-07-07")
    for through in (date(2025, 6, 1), date(2025, 7, 31), None):
        g = pa.games(db, SEASON, through)
        assert (g["scheduled"], g["missing_count"], g["extra_count"]) == (1, 0, 0)
    first, played = date(2025, 5, 5), date(2025, 7, 7)
    assert pa.append_checks(db, first, first)["games_complete"]["ok"]
    assert pa.append_checks(db, played, played)["games_complete"]["ok"]
    sched(db, 2, day="2025-05-05")
    assert pa.games(db, SEASON, date(2025, 6, 1))["missing_count"] == 1
    assert not pa.append_checks(db, first, first)["games_complete"]["ok"]


def test_the_nightly_check_notices_a_makeup_game_with_no_pitches(db):
    sched(db, 1, day="2025-07-07")
    pitch(db, 1, 1, 1, 10, "single", day="2025-07-07")
    sched(db, 2, day="2025-05-05")  # made up July 7, still under its first date
    night = date(2025, 7, 7)
    got = pa.append_checks(db, night, night)["games_complete"]
    assert not got["ok"] and "[2]" in got["detail"]
    pitch(db, 2, 1, 1, 10, "single", day="2025-07-07")
    assert pa.append_checks(db, night, night)["games_complete"]["ok"]
    sched(db, 3, day="2025-07-08")  # after the days appended
    assert pa.append_checks(db, night, night)["games_complete"]["ok"]
