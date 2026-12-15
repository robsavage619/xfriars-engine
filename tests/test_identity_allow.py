from __future__ import annotations

from datetime import datetime

import duckdb
import pytest

from padres_analytics.study import identity_allow as ia

NOW = datetime(2026, 12, 15, 9, 0)


@pytest.fixture
def db() -> duckdb.DuckDBPyConnection:
    c = duckdb.connect()
    c.execute("ATTACH ':memory:' AS hist")
    c.execute(
        "CREATE TABLE xw_unmapped (source VARCHAR, id_column VARCHAR, source_id VARCHAR, "
        "rows BIGINT, first_season INTEGER, last_season INTEGER)"
    )
    c.execute(
        "CREATE TABLE xw_allowlist (source VARCHAR NOT NULL, source_id VARCHAR NOT NULL, "
        "reason VARCHAR NOT NULL CHECK (length(trim(reason)) > 0), "
        "reviewed_at TIMESTAMP DEFAULT now(), PRIMARY KEY (source, source_id))"
    )
    c.execute("CREATE TABLE retrosheet_events (GAME_ID VARCHAR, BAT_ID VARCHAR, PIT_ID VARCHAR)")
    c.execute(
        "CREATE TABLE retrosheet_event_games (GAME_ID VARCHAR, season INTEGER, game_class VARCHAR)"
    )
    c.execute(
        "CREATE TABLE xw_lahman_rejections (player_id VARCHAR, claim VARCHAR, evidence VARCHAR)"
    )
    c.execute("CREATE TABLE lahman_people (playerID VARCHAR, bbrefID VARCHAR, retroID VARCHAR)")
    c.execute("CREATE TABLE lahman_batting (playerID VARCHAR, lgID VARCHAR)")
    c.execute("CREATE TABLE lahman_pitching (playerID VARCHAR, lgID VARCHAR)")
    c.execute(
        "CREATE TABLE hist.bwar_player_seasons (bref_id VARCHAR, year_id INTEGER, lg_id VARCHAR)"
    )
    return c


def _un(c, source, col, sid):
    c.execute("INSERT INTO xw_unmapped VALUES (?, ?, ?, 1, 1930, 1940)", [source, col, sid])


def _retro(c):
    for g, s, cls in [
        ("G1", 1937, "unmatched"),
        ("G2", 1938, "unmatched"),
        ("G3", 1950, "regular_season"),
    ]:
        c.execute("INSERT INTO retrosheet_event_games VALUES (?, ?, ?)", [g, s, cls])
    for sid, col, games in [
        ("onlyneg1", "BAT_ID", ["G1", "G2"]),
        ("mixed001", "PIT_ID", ["G1", "G3"]),
    ]:
        _un(c, "retrosheet_events", col, sid)
        for g in games:
            c.execute(f"INSERT INTO retrosheet_events (GAME_ID, {col}) VALUES (?, ?)", [g, sid])
    _un(c, "retrosheet_game_logs", "hp_umpire_id", "umpire01")
    _un(c, "retrosheet_game_logs", "v_bat3_id", "spenu101")
    c.execute("INSERT INTO lahman_people VALUES ('spenc01', 'spenc01', 'spenu101')")
    _un(c, "retrosheet_game_logs", "v_bat3_id", "nolahman1")


def test_retrosheet_rules_match_what_they_say_and_leave_the_rest(db):
    _retro(db)
    out = ia.plan(db)
    by = {e["source_id"]: e["rule"] for e in out["entries"]}
    assert by == {
        "onlyneg1": "outside_game_logs",
        "umpire01": "umpire_only",
        "spenu101": "game_log_only_lahman_known",
    }
    assert out["unmatched"] == {"retrosheet": ["mixed001", "nolahman1"]}
    fact = next(e["fact"] for e in out["entries"] if e["source_id"] == "onlyneg1")
    assert "2 event games" in fact and "1937 to 1938" in fact


def test_lahman_rules_check_the_major_league_record(db):
    for pid in ("neg01", "exec99", "nl01", "withid01", "blank01"):
        _un(db, "lahman_people", "playerID", pid)
    db.execute(
        "INSERT INTO lahman_people VALUES ('neg01', NULL, NULL), ('exec99', NULL, NULL), "
        "('nl01', NULL, NULL), ('withid01', 'withid01', 'withi101'), ('blank01', '', ' ')"
    )
    db.execute(
        "INSERT INTO lahman_batting VALUES ('neg01', 'NAL'), ('nl01', 'NL'), ('blank01', 'IND')"
    )
    db.execute("INSERT INTO lahman_pitching VALUES ('neg01', 'NN2')")
    by = {e["source_id"]: e for e in ia.plan(db)["entries"]}
    assert by["neg01"]["rule"] == "no_id_no_major_record" and "NAL NN2" in by["neg01"]["fact"]
    assert by["exec99"]["rule"] == "no_id_no_major_record" and "none" in by["exec99"]["fact"]
    assert by["blank01"]["rule"] == "no_id_no_major_record"
    assert by["nl01"]["rule"] == "id_not_in_register"
    assert by["withid01"]["rule"] == "id_not_in_register" and "withi101" in by["withid01"]["fact"]


def test_bwar_needs_every_row_in_a_negro_league(db):
    for b in ("neg", "mixed", "blank"):
        _un(db, "bwar", "bref_id", b)
    db.execute(
        "INSERT INTO hist.bwar_player_seasons VALUES ('neg', 1930, 'NNL'), ('neg', 1931, 'NAL'), "
        "('mixed', 1930, 'NNL'), ('mixed', 1931, 'NL'), ('blank', 1872, NULL)"
    )
    by = {e["source_id"]: e["rule"] for e in ia.plan(db)["entries"]}
    assert by == {"neg": "negro_league_bwar", "mixed": "bwar_other", "blank": "bwar_other"}


def test_write_inserts_skips_the_same_and_refuses_a_different_reason(db):
    _retro(db)
    entries = ia.plan(db)["entries"]
    assert ia.write(db, entries, "Rob", NOW) == {"written": 3, "skipped": 0}
    row = db.execute("SELECT reason FROM xw_allowlist WHERE source_id = 'onlyneg1'").fetchone()
    assert row is not None and row[0].startswith("[outside_game_logs]")
    assert "Reviewed by Rob on 2026-12-15" in row[0] and ia.CAVEAT in row[0]
    assert ia.write(db, entries, "Rob", datetime(2027, 1, 1)) == {"written": 0, "skipped": 3}
    changed = [dict(e, fact="something else") for e in entries]
    with pytest.raises(ia.IdentityError, match="different reason"):
        ia.write(db, changed, "Rob", NOW)
    assert db.execute("SELECT count(*) FROM xw_allowlist").fetchone() == (3,)


def test_write_needs_a_reviewer_and_writes_nothing_without_one(db):
    _retro(db)
    with pytest.raises(ia.IdentityError, match="reviewer"):
        ia.write(db, ia.plan(db)["entries"], " ", NOW)
    assert db.execute("SELECT count(*) FROM xw_allowlist").fetchone() == (0,)


def test_a_rejected_record_gets_the_rejection_rule_first(db: duckdb.DuckDBPyConnection) -> None:
    db.execute("INSERT INTO lahman_people VALUES ('rej01', 'aaaaa01', 'aaaaa001')")
    db.execute("INSERT INTO xw_lahman_rejections VALUES ('rej01', 'both', 'class: two people')")
    _un(db, "lahman_people", "playerID", "rej01")
    out = ia.plan(db)
    (entry,) = [e for e in out["entries"] if e["source_id"] == "rej01"]
    assert entry["rule"] == "rejected_claim"
    assert "class: two people" in entry["fact"] and out["unmatched"] == {}


def test_an_existing_reason_that_lists_the_same_leagues_in_another_order_is_skipped(
    db: duckdb.DuckDBPyConnection,
) -> None:
    entry = {
        "allow_source": "bwar",
        "source_id": "x01",
        "rule": "negro_league_bwar",
        "fact": "bWAR has 4 rows, league NNL NSL; every row is in a Negro League",
    }
    text = ia.reason(entry, "Rob", NOW).replace("NNL NSL", "NSL NNL")
    db.execute(
        "INSERT INTO xw_allowlist (source, source_id, reason) VALUES ('bwar', 'x01', ?)", [text]
    )
    assert ia.write(db, [entry], "Rob", NOW) == {"written": 0, "skipped": 1}
    other = dict(entry, fact="bWAR has 5 rows, league NNL NSL; every row is in a Negro League")
    with pytest.raises(ia.IdentityError):
        ia.write(db, [other], "Rob", NOW)
