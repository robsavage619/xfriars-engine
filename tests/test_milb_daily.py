from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Any

import duckdb
import pytest

from padres_analytics.ingest import milb_daily as md
from padres_analytics.ingest.mlb_api import MlbApiError
from padres_analytics.storage.schemas import SCHEMA_VERSION, initialize

DAY = date(2026, 6, 1)
NOW = datetime(2026, 6, 2, 6, 0)
CLUBS = [
    {"team_id": 100, "name": "Aff AAA", "sport_id": 11, "level": "Triple-A", "league_id": 1,
     "league_name": "IL", "parent_org_id": 135},
    {"team_id": 200, "name": "Mexico", "sport_id": 11, "level": "Triple-A", "league_id": 2,
     "league_name": "Mexican League", "parent_org_id": 11},
]  # fmt: skip


def split(player, team, **stat):
    return {"player": {"id": player}, "team": {"id": team}, "stat": stat}


class Fake:
    def __init__(self, days=None, season=None, fail=False, clubs=None):
        self.days = days or {}
        self.season = season or {}
        self.fail = fail
        self.clubs = CLUBS if clubs is None else clubs
        self.logs: dict[int, list[dict[str, Any]]] = {}

    def milb_clubs(self, season: int) -> list[dict[str, Any]]:
        return self.clubs

    def stat_splits(self, group, sport_id, season, start=None, end=None):
        if self.fail:
            raise MlbApiError("boom")
        if start:
            return self.days.get((group, start), [])
        return self.season.get(group, [])

    def milb_game_log(self, player_id, group, sport_id, season):
        return self.logs.get(player_id, [])


@pytest.fixture
def db(tmp_path: Path) -> duckdb.DuckDBPyConnection:
    conn = duckdb.connect(str(tmp_path / "p.db"))
    initialize(conn)
    return conn


def hit(player=1, team=100, **kw):
    base = {"gamesPlayed": 1, "plateAppearances": 4, "atBats": 4, "hits": 2, "homeRuns": 1}
    return split(player, team, **{**base, **kw})


def test_schema_version_and_tables(db):
    assert db.execute("SELECT max(version) FROM schema_version").fetchone() == (SCHEMA_VERSION,)
    for t in ("milb_clubs", "milb_hitting_days", "milb_pitching_days", "milb_loads"):
        assert db.execute(f"SELECT count(*) FROM {t}").fetchone() == (0,)


def test_membership_excludes_mexican_league(db):
    out = md.capture_clubs(db, Fake(), 2026, NOW)
    assert out["affiliated"] == 1 and out["excluded"] == 1
    assert md.affiliated(db, 2026) == {100: 11}
    reason = db.execute("SELECT reason FROM milb_clubs WHERE team_id = 200").fetchone()
    assert reason == ("parent_not_mlb",)
    assert md.capture_clubs(db, Fake(), 2026, NOW)["new"] == 0


def test_load_drops_foreign_teams_versions_rows_and_counts_outs(db):
    pit = split(7, 100, gamesPlayed=1, gamesStarted=1, outs=4, inningsPitched="1.1", earnedRuns=2)
    bad = split(8, 100, gamesPlayed=1, outs=5, inningsPitched="1.1")
    f = Fake(days={("hitting", DAY): [hit(1, 100), hit(2, 200)], ("pitching", DAY): [pit, bad]})
    out = md.load_range(db, DAY, DAY, f, now=NOW, today=date(2026, 6, 2))
    assert out["new"] == 3 and out["dropped"] == 1 and out["failed"] == []
    assert db.execute("SELECT count(*) FROM milb_hitting_days").fetchone() == (1,)
    assert db.execute(
        "SELECT outs, ip_outs FROM milb_pitching_days WHERE player_id = 7"
    ).fetchone() == (4, 4)
    assert db.execute("SELECT observed_via, lag_days FROM milb_hitting_days").fetchone() == (
        "live",
        1,
    )
    again = md.load_range(db, DAY, DAY, f, now=NOW, today=date(2026, 6, 2))
    assert again["new"] == 0
    f.days[("hitting", DAY)] = [hit(1, 100, hits=3)]
    fixed = md.load_range(db, DAY, DAY, f, now=NOW, today=date(2026, 6, 2))
    assert fixed["new"] == 1 and fixed["changed"] == 1
    assert db.execute("SELECT count(*) FROM milb_hitting_days").fetchone() == (2,)


def test_empty_day_versus_failed_fetch(db):
    md.load_range(db, DAY, DAY, Fake(), now=NOW, today=date(2026, 6, 2))
    assert db.execute("SELECT DISTINCT status FROM milb_loads").fetchall() == [("ok",)]
    md.load_range(db, DAY, DAY, Fake(fail=True), now=NOW, today=date(2026, 6, 2))
    assert db.execute("SELECT count(*) FROM milb_loads WHERE status = 'failed'").fetchone() == (2,)
    assert md.check(db, Fake(), 2026)["fail"] is True


def test_bad_range_refused(db):
    with pytest.raises(md.MilbError):
        md.load_range(db, DAY, date(2026, 6, 9), Fake(), today=date(2026, 6, 2))
    with pytest.raises(md.MilbError):
        md.load_range(db, date(2025, 12, 31), date(2026, 1, 1), Fake(), today=date(2026, 6, 2))


def test_reconcile_passes_and_names_a_gap(db):
    f = Fake(days={("hitting", DAY): [hit(1, 100)], ("pitching", DAY): []})
    md.load_range(db, DAY, DAY, f, now=NOW, today=date(2026, 6, 2))
    f.season = {"hitting": [hit(1, 100), hit(2, 200)], "pitching": []}
    ok = md.check(db, f, 2026)
    assert ok["reconcile"]["ok"] and ok["fail"] is False
    f.season = {"hitting": [hit(1, 100, plateAppearances=40)], "pitching": []}
    bad = md.check(db, f, 2026)
    assert bad["reconcile"]["sports"]["hitting/11"]["worst_gap"] == pytest.approx(0.9)
    assert bad["fail"] is True


def test_game_log_clears_a_traded_player_the_season_split_misattributes(db):
    f = Fake(days={("hitting", DAY): [hit(1, 100)], ("pitching", DAY): []})
    md.load_range(db, DAY, DAY, f, now=NOW, today=date(2026, 6, 2))
    f.season = {"hitting": [hit(1, 100, plateAppearances=40)], "pitching": []}
    f.logs = {1: [{"team": {"id": 100}, "stat": hit(1, 100)["stat"]}]}
    assert md.check(db, f, 2026)["fail"] is True
    out = md.check(db, f, 2026, gamelog=True)
    assert out["validated_by"] == "game logs" and out["fail"] is False
    f.logs = {1: [{"team": {"id": 100}, "stat": hit(1, 100, plateAppearances=44)["stat"]}]}
    assert md.check(db, f, 2026, gamelog=True)["fail"] is True


def test_fill_writes_only_the_day_the_feed_dropped_and_sums_a_doubleheader(db):
    f = Fake(days={("hitting", DAY): [hit(1, 100)], ("pitching", DAY): []})
    md.load_range(db, DAY, DAY, f, now=NOW, today=date(2026, 6, 2))
    game = {"date": DAY.isoformat(), "team": {"id": 100}, "stat": hit(2, 100)["stat"]}
    f.season = {
        "hitting": [hit(1, 100), hit(2, 100, plateAppearances=8, atBats=8, hits=4, homeRuns=2)],
        "pitching": [],
    }
    f.logs = {2: [game, game], 1: [{**game, "stat": hit(1, 100)["stat"]}]}
    assert md.check(db, f, 2026)["fail"] is True
    plan = md.plan_fill(db, f, 2026)
    assert md.summarize_plan(plan)["hitting/11"] == {"cells": 1, "pa": 8}
    assert db.execute("SELECT count(*) FROM milb_hitting_days").fetchone() == (1,)
    assert md.fill_from_game_logs(db, None, 2026, NOW, plan)["added"] == {
        "hitting/11": 1,
        "pitching/11": 0,
    }
    assert md.fill_from_game_logs(db, f, 2026, NOW)["added"] == {"hitting/11": 0, "pitching/11": 0}
    assert md.check(db, f, 2026)["fail"] is False


def test_moves_match_transactions(db):
    a, b = date(2026, 6, 1), date(2026, 6, 8)
    aa = {**CLUBS[0], "team_id": 101, "sport_id": 12}
    f = Fake(
        days={("hitting", a): [hit(1, 100)], ("hitting", b): [hit(1, 101)]}, clubs=[*CLUBS, aa]
    )
    for d in (a, b):
        md.load_range(db, d, d, f, now=NOW, today=date(2026, 6, 9))
    assert md.moves(db, 2026) == {"11->12": {"moves": 1, "with_transaction": 0, "share": 0.0}}
    db.execute(
        "INSERT INTO transaction_legs (transaction_id, leg_index, payload_sha256, type_code, "
        "player_id, effective_date, txn_date, first_observed_at, observed_via) "
        "VALUES (1, 0, 'h', 'ASG', 1, '2026-06-04', '2026-06-04', ?, 'live')",
        [NOW],
    )
    assert md.moves(db, 2026)["11->12"]["share"] == 1.0


def test_a_club_with_no_parent_org_is_stored_and_excluded(db):
    orphan = {**CLUBS[0], "team_id": 300, "parent_org_id": None}
    out = md.capture_clubs(db, Fake(clubs=[*CLUBS, orphan]), 2019, NOW)
    assert out["excluded"] == 2 and md.affiliated(db, 2019) == {100: 11}
    stored = db.execute("SELECT parent_org_id, reason FROM milb_clubs WHERE team_id = 300")
    assert stored.fetchone() == (0, "parent_not_mlb")


def test_repair_corrects_a_two_club_day_the_feed_credited_to_one_club(db):
    two = {
        ("hitting", DAY): [hit(1, 100, plateAppearances=7, atBats=7, hits=3)],
        ("pitching", DAY): [],
    }
    f = Fake(days=two)
    md.load_range(db, DAY, DAY, f, now=NOW, today=date(2026, 6, 2))
    game = {"date": DAY.isoformat(), "team": {"id": 100}}
    f.season = {"hitting": [hit(1, 100, plateAppearances=5, atBats=5, hits=2)], "pitching": []}
    f.logs = {1: [{**game, "stat": hit(1, 100, plateAppearances=5, atBats=5, hits=2)["stat"]}]}
    assert md.summarize_plan(md.plan_fill(db, f, 2026))["hitting/11"]["cells"] == 0
    plan = md.plan_fill(db, f, 2026, repair=True)
    assert md.summarize_plan(plan)["hitting/11"] == {"cells": 1, "pa": 5}
    later = datetime(2026, 6, 3, 6, 0)
    assert md.fill_from_game_logs(db, None, 2026, later, plan)["added"]["hitting/11"] == 1
    assert md.plan_fill(db, f, 2026, repair=True)[("hitting", 11)] == {}
    assert db.execute(
        f"SELECT pa FROM {md._newest('milb_hitting_days', 2026)} WHERE player_id = 1"
    ).fetchall() == [(5,)]
