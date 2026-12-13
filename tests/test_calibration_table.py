from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import duckdb
import pytest

from padres_analytics.storage.schemas import initialize
from padres_analytics.study import calibrate, series
from padres_analytics.study import calibration_table as ct

PAIRS = [("AAA", "BBB"), ("CCC", "DDD"), ("AAA", "CCC"), ("BBB", "DDD")]


@pytest.fixture
def db(tmp_path):
    conn = duckdb.connect(str(tmp_path / "t.db"))
    initialize(conn)
    yield conn
    conn.close()


def add_game(conn, season, day, home, away, number=0, runs_bonus=0, tag=""):
    gid = f"{home}{day:%Y%m%d}{number}"
    conn.execute(
        "INSERT INTO retrosheet_game_logs (game_date, season, source_file, h_team, game_number) "
        "VALUES (?, ?, ?, ?, ?)",
        [day, season, str(season), home, number],
    )
    for team in (home, away):
        pen = [("p1", 6, 1), ("p2", 3, 0 + runs_bonus), (f"{team}x", 3, 1)]
        rows = [(f"{team}s", 15, 2, True)] + [(f"{team}{n}{tag}", o, r, False) for n, o, r in pen]
        for pit, outs, runs, starter in rows:
            conn.execute(
                "INSERT INTO retrosheet_events (GAME_ID, season, HOME_TEAM_ID, AWAY_TEAM_ID, "
                "FLD_TEAM_ID, PIT_ID, PIT_START_FL, EVENT_OUTS_CT, EVENT_RUNS_CT) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [gid, season, home, away, team, pit, starter, outs, runs],
            )


def add_series(conn, season, start, home, away, games=3, runs_bonus=0):
    for g in range(games):
        add_game(conn, season, start + timedelta(days=g), home, away, runs_bonus=runs_bonus)


@pytest.fixture
def full(db):
    for season, base in ((2021, date(2021, 4, 5)), (2022, date(2022, 4, 5))):
        for i, (h, a) in enumerate(PAIRS * 3):
            add_series(db, season, base + timedelta(days=7 * i), h, a, runs_bonus=i % 3)
    return db


def make(conn, count=100, minimum=2, **kw):
    return ct.build(conn, (2021,), (2022,), count, "seed", minimum=minimum, **kw)


def test_overlapping_seasons_are_refused(full):
    with pytest.raises(ValueError, match="OVERLAP"):
        ct.build(full, (2021, 2022), (2022,), 5, "s")


def test_bullpen_outs_runs_and_series_grouping(db):
    add_series(db, 2022, date(2022, 5, 2), "AAA", "BBB", runs_bonus=2)
    add_series(db, 2022, date(2022, 5, 20), "AAA", "BBB", games=1)
    add_series(db, 2022, date(2022, 6, 1), "AAA", "BBB", games=5)
    add_game(db, 2022, date(2022, 6, 20), "AAA", "BBB")
    add_game(db, 2022, date(2022, 6, 24), "AAA", "BBB")
    units, skipped = ct.find_units(ct.load_lines(db, (2022,)))
    assert skipped["series_length"] == 4
    mine = [u for u in units if u.start == date(2022, 5, 2).toordinal()]
    assert len(mine) == 2
    home = next(u for u in mine if u.team == "AAA")
    assert home.outs_by_game == [12, 12, 12]
    assert home.runs == 3 * (1 + 2 + 1)
    assert "AAAs" not in home.pitchers


def test_future_events_and_test_outcomes_do_not_reach_the_model_or_early_packets(full):
    before = make(full)
    add_series(full, 2022, date(2022, 12, 1), "AAA", "BBB", runs_bonus=5)
    after = make(full)
    assert after["model.json"] == before["model.json"]
    early = [k for k in before if k.startswith("packets/")]
    assert early and all(after[k] == before[k] for k in early)
    full.execute(
        "UPDATE retrosheet_events SET EVENT_RUNS_CT = EVENT_RUNS_CT + 7 WHERE season = 2022"
    )
    assert make(full)["model.json"] == before["model.json"]


def test_events_on_or_after_the_start_day_cannot_enter_a_packet(full):
    before = make(full)
    packet = json.loads(before["packets/0000.json"])
    start = date.fromisoformat(packet["as_of"][:10])
    for d in (start, start + timedelta(days=1)):
        add_game(full, 2022, d, "ZZZ", "AAA")
        add_game(full, 2022, d, "ZZZ", "BBB")
    after = make(full)
    assert after["packets/0000.json"] == before["packets/0000.json"]
    day_before = start - timedelta(days=1)
    add_game(full, 2022, day_before, "ZZZ", "AAA")
    changed = json.loads(make(full)["packets/0000.json"])
    assert changed != packet or all(v["consecutive_days"] == 0 for v in packet["workload"].values())


def test_manifest_hashes_reruns_and_no_replace(full, tmp_path):
    a, b = make(full), make(full)
    assert a == b
    manifest = json.loads(a["manifest.json"])
    assert manifest["sha256"]["model.json"] == ct.sha(a["model.json"])
    assert set(manifest["sha256"]) == set(a) - {"manifest.json"}
    assert manifest["fit_notes"]["fatigue_cells_defaulted"] == [1, 2, 3]
    out = tmp_path / "run"
    assert ct.write(out, a) == "written"
    assert ct.write(out, a) == "unchanged"
    (out / "model.json").write_text("{}")
    with pytest.raises(ValueError, match="EXISTS"):
        ct.write(out, a)
    assert (out / "model.json").read_text() == "{}"
    assert not out.with_name("run.partial").exists()


def test_model_is_valid_and_unseen_pitchers_get_the_widest_prior(db, tmp_path):
    for i in range(3):
        add_series(db, 2021, date(2021, 4, 5) + timedelta(days=7 * i), "AAA", "BBB")
    add_series(db, 2022, date(2022, 4, 5), "CCC", "DDD")
    files = ct.build(db, (2021,), (2022,), 4, "s", minimum=1)
    model = series.load_model(files["model.json"].decode())
    league = json.loads(files["table.json"])["league_rate"]
    ids = json.loads(files["ids.json"])
    seen = model.rates[str(ids["CCCp1"])]
    assert seen.rate == pytest.approx(league) and seen.rate_sd == pytest.approx(
        1 / max(1.0, 150 * league) ** 0.5
    )
    assert sum(s.weight for s in model.slots) == 100


def test_calibrate_runs_on_the_output_and_excludes_what_it_cannot_place(full, tmp_path):
    files = make(full, minimum=2)
    out = tmp_path / "run"
    ct.write(out, files)
    model = series.load_model((out / "model.json").read_text())
    table = json.loads((out / "table.json").read_text())
    table["draws"] = 50
    verdict = calibrate.calibrate(model, table, out)
    assert verdict["series"] == len(table["series"]) and verdict["excluded"] == {}
    table["series"][0]["outs_by_game"] = [500, 500, 500]
    hit = calibrate.calibrate(model, table, out)
    assert hit["excluded"] == {"UNALLOCATED": 1} and hit["series"] == len(table["series"]) - 1
    for row in table["series"][: len(table["series"]) // 2]:
        row["outs_by_game"] = [500, 500, 500]
    assert calibrate.calibrate(model, table, out)["status"] == "insufficient"


def test_ledger_is_append_only(tmp_path):
    ledger = tmp_path / "ledger.jsonl"
    verdict = {"status": "failed", "interval": [0.1, 0.2], "series": 5, "excluded": {}}
    calibrate.append_ledger(ledger, verdict, "m", "t")
    first = ledger.read_text()
    calibrate.append_ledger(ledger, {**verdict, "status": "passed"}, "m2", "t")
    text = ledger.read_text()
    assert text.startswith(first) and len(text.splitlines()) == 2
    assert (
        json.loads(text.splitlines()[0])["model_sha256"]
        != json.loads(text.splitlines()[1])["model_sha256"]
    )


def test_season_parser():
    assert ct.parse_seasons("2010-2012,2014") == (2010, 2011, 2012, 2014)
    assert Path
