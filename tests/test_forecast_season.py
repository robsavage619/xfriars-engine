"""A whole season on a pretend clock: page, record, grade and report, against a hand count."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

import duckdb
import numpy as np
import pytest

from padres_analytics.storage.schemas import initialize
from padres_analytics.study import hitter_packet as hp
from padres_analytics.study.forecast_grading import GradingError, grade_due
from padres_analytics.study.forecast_ledger import Ledger

OPENING = date(2027, 4, 1)
GAMES, HITTERS = 120, (1, 2, 3)
POSTPONED, MADE_UP = 40, 55  # game 40 is rained out and played on day 55, after that day's game
HURT_FROM = 70  # hitter 3 stops playing
SHA = "a" * 64


def _season() -> list[tuple[int, date, date, dict[int, list[str]]]]:
    """``(game, first date, day played, {hitter: events})``."""
    rng = np.random.default_rng(8)
    out = []
    for g in range(GAMES):
        day = OPENING + timedelta(days=g)
        played = OPENING + timedelta(days=MADE_UP) if g == POSTPONED else day
        bats = {
            pid: [str(e) for e in rng.choice(["single", "walk", "field_out"], 4, p=[0.2, 0.1, 0.7])]
            for pid in HITTERS
            if pid != 3 or g < HURT_FROM
        }
        # A makeup game gets a later id than the game it follows that day.
        out.append((9000 if g == POSTPONED else 1000 + g, day, played, bats))
    return out


SEASON = _season()


def _store(through: date) -> duckdb.DuckDBPyConnection:
    """The store as it stood the morning after ``through``: later games are not in it."""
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
    c.executemany(
        "INSERT INTO team_rosters VALUES (135, 2027, '40Man', ?, 'x', 'Active')",
        [[p] for p in HITTERS],
    )
    schedule, logs, pitches = [], [], []
    for pk, first, played, bats in SEASON:
        if played > through:
            continue
        schedule.append([pk, first, datetime.combine(through, time(3, 30)) + timedelta(days=1)])
        for pid, events in bats.items():
            walks = events.count("walk")
            logs.append(
                [pid, f"P{pid}", played, pk, 4 - walks, events.count("single"), walks],
            )
            pitches += [[pk, 10 * i + pid, pid, e, str(played)] for i, e in enumerate(events)]
    for table, columns, rows in (
        ("game_schedule", "game_pk, game_date, ingested_at, season, game_type, status, "
         "home_team_id", [(*r, 2027, "R", "F", 135) for r in schedule]),
        ("player_game_batting", "player_id, player_name, game_date, game_pk, ab, hits, bb, season, "
         "hbp", [(*r, 2027, 0) for r in logs]),
        ("statcast_all_pitches", "game_pk, at_bat_number, batter, events, game_date, "
         "pitch_number, season, game_type", [(*r, 1, 2027, "R") for r in pitches]),
    ):  # fmt: skip
        # One statement a table: row by row this store takes ten times as long to build.
        lists = [list(column) for column in zip(*rows, strict=True)]
        picks = ", ".join("unnest(?)" for _ in lists)
        c.execute(f"INSERT INTO {table} ({columns}) SELECT {picks}", lists)
    return c


def _by_hand(pid: int, made: date, until: date) -> list[bool]:
    """His first 100 chances after the day the forecast was made."""
    games = defaultdict(list)
    for pk, _, played, bats in SEASON:
        if made < played <= until and pid in bats:
            games[played, pk] += bats[pid]
    return [e != "field_out" for key in sorted(games) for e in games[key]][:100]


@pytest.fixture(scope="module")
def season(tmp_path_factory) -> Ledger:
    """Every tenth morning: record yesterday's page, twice, then grade what is due."""
    book = Ledger(tmp_path_factory.mktemp("season"), "simulated")
    for g in range(9, GAMES + 40, 10):
        as_of = OPENING + timedelta(days=g)
        now = datetime.combine(as_of + timedelta(days=1), datetime.min.time(), UTC).replace(hour=17)
        store = _store(as_of)
        if g < GAMES:
            for later in (now, now + timedelta(minutes=5)):
                page = hp.hitter_packet(
                    store, 2027, as_of, prevalence=0.05, snapshot_sha256=SHA, made_at=later
                )
                hp.record(book, page, later)
        grade_due(book, store, as_of, SHA, now + timedelta(hours=1))
    return book


def test_every_outcome_is_the_next_hundred_chances_counted_by_hand(season) -> None:
    calls = {r["data"]["record_id"]: r["data"] for r in season.lines() if r["event"] == "forecast"}
    results = [r["data"] for r in season.lines() if r["event"] == "outcome"]
    assert len(calls) == 36 and len({r["record_id"] for r in results}) == len(results)
    for got in results:
        call = calls[got["record_id"]]
        made = date.fromisoformat(call["made_at"][:10])
        want = _by_hand(call["subject_id"], made, date.fromisoformat(call["matures_when"]))
        assert (got["pa"], got["reached"]) == (len(want), sum(want)), call["as_of"]


def test_nothing_is_graded_before_it_is_due_or_written_after_the_fact(season) -> None:
    calls = {r["data"]["record_id"]: r["data"] for r in season.lines() if r["event"] == "forecast"}
    for line in season.lines():
        data = line["data"]
        if line["event"] == "forecast":
            assert data["as_of"] < line["at"][:10] <= data["matures_when"]
        if line["event"] == "outcome":
            call = calls[data["record_id"]]
            assert data["complete"] or data["data_through"] >= call["matures_when"]
            assert data["first_game"] is None or data["first_game"] > call["made_at"][:10]


def test_the_report_leaves_no_forecast_unexplained(season) -> None:
    got = season.report(datetime(2027, 9, 9, 17, tzinfo=UTC))
    assert (got["runs"], got["forecasts"], got["gaps"], got["corrections"]) == (12, 36, 0, 0)
    graded = got["complete"]["n"] + got["incomplete"]["n"]
    assert got["complete"]["n"] > 0 and got["incomplete"]["n"] > 0
    assert graded + got["open"] + got["overdue"] == got["forecasts"]
    assert got["no_plate_appearances"] > 0  # hitter 3 after he was hurt


def test_later_games_cannot_reach_an_earlier_page() -> None:
    as_of = OPENING + timedelta(days=89)
    now = datetime(2027, 6, 30, 17, tzinfo=UTC)
    then, today = (
        hp.hitter_packet(c, 2027, as_of, prevalence=0.05, snapshot_sha256=SHA, made_at=now)
        for c in (_store(as_of), _store(OPENING + timedelta(days=GAMES)))
    )
    assert then == today


def test_a_missing_makeup_game_stops_grading_until_it_arrives(tmp_path: Path) -> None:
    as_of = OPENING + timedelta(days=30)
    now = datetime.combine(as_of + timedelta(days=1), datetime.min.time(), UTC).replace(hour=17)
    book, end = Ledger(tmp_path, "simulated"), OPENING + timedelta(days=80)
    page = hp.hitter_packet(
        _store(as_of), 2027, as_of, prevalence=0.05, snapshot_sha256=SHA, made_at=now
    )
    hp.record(book, page, now)
    late, store = now + timedelta(days=60), _store(end)
    store.execute("CREATE TABLE held AS SELECT * FROM statcast_all_pitches WHERE game_pk = 9000")
    store.execute("DELETE FROM statcast_all_pitches WHERE game_pk = 9000")
    with pytest.raises(GradingError, match="1 final games have no pitch data"):
        grade_due(book, store, end, SHA, late)
    store.execute("INSERT INTO statcast_all_pitches SELECT * FROM held")
    assert grade_due(book, store, end, SHA, late)["graded"] == 3
