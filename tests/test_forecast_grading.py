"""Grading takes each hitter's next 100 chances in order, and only from complete games."""

from __future__ import annotations

from contextlib import nullcontext
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

import duckdb
import pytest

from padres_analytics.storage.schemas import initialize
from padres_analytics.study.forecast_grading import GradingError, grade_due
from padres_analytics.study.forecast_ledger import Ledger

SHA = "a" * 64
DAY = date(2027, 5, 1)
MADE = datetime(2027, 5, 1, 12, tzinfo=UTC)
LAST = DAY + timedelta(days=60)


@pytest.fixture
def conn() -> duckdb.DuckDBPyConnection:
    c = duckdb.connect()
    initialize(c)
    return c


@pytest.fixture
def book(tmp_path: Path) -> Ledger:
    ledger = Ledger(tmp_path / "book", "real")
    ledger.start_run(DAY, "m1", [1], MADE)
    ledger.add(
        dict(
            kind="real", made_at=MADE.isoformat(), as_of=DAY.isoformat(), snapshot_sha256=SHA,
            model_version="m1", subject_id=1, eligible=True, abstained=False, reason=None,
            prediction={"p": 0.33, "lo": 0.28, "hi": 0.39}, alternatives=[],
            horizon={"unit": "PA", "n": 100}, matures_when=LAST.isoformat(),
            scoring_rule="log_loss_per_pa",
        ),
        MADE,
    )  # fmt: skip
    return ledger


def game(conn, offset: int, events: list[str], status: str = "F", pitched: bool = True) -> None:
    """One game ``offset`` days after the forecast; hitter 1 bats once per event."""
    pk, day = 1000 + offset, DAY + timedelta(days=offset)
    conn.execute(
        "INSERT INTO game_schedule (game_pk, season, game_date, game_type, status) "
        "VALUES (?, 2027, ?, 'R', ?)",
        [pk, day, status],
    )
    for ab, event in enumerate(events if pitched else [], 1):
        conn.execute(
            "INSERT INTO statcast_all_pitches (game_pk, at_bat_number, pitch_number, batter, "
            "events, game_date, season, game_type) VALUES (?, ?, 1, 1, ?, ?, 2027, 'R')",
            [pk, ab, event, str(day)],
        )


def grade(book, conn, through: date, refreshed: datetime | None = None):
    now = datetime.combine(through + timedelta(days=1), MADE.timetz())
    conn.execute(
        "UPDATE game_schedule SET ingested_at = ?", [refreshed or now.replace(tzinfo=None)]
    )
    return grade_due(book, conn, through, SHA, now)


def outcomes(book) -> list[dict]:
    return [r["data"] for r in book.lines() if r["event"] == "outcome"]


def test_it_stops_at_the_hundredth_chance_in_the_middle_of_a_game(book, conn) -> None:
    game(conn, 0, ["home_run"] * 5)  # the day it was made never counts
    for d in range(1, 25):
        game(conn, d, ["walk", "field_out", "field_out", "field_out"])
    game(conn, 25, ["single", "hit_by_pitch", "strikeout", "field_error", "home_run", "home_run"])
    got = grade(book, conn, DAY + timedelta(days=25))
    assert (got["graded"], got["waiting"], got["refused"]) == (1, 0, [])
    (out,) = outcomes(book)
    assert (out["pa"], out["reached"], out["complete"]) == (100, 26, True)
    assert out["first_game"] == "2027-05-02"
    size = book.verify()
    grade(book, conn, DAY + timedelta(days=25))
    assert book.verify() == size


def test_sacrifices_and_unfinished_trips_are_not_chances(book, conn) -> None:
    game(conn, 1, ["single", "sac_fly", "sac_bunt", "catcher_interf", "truncated_pa", "strikeout"])
    grade(book, conn, LAST)
    assert (outcomes(book)[0]["pa"], outcomes(book)[0]["reached"]) == (2, 1)


def test_a_short_forecast_waits_until_its_time_is_up(book, conn) -> None:
    game(conn, 1, ["single", "strikeout"])
    assert grade(book, conn, DAY + timedelta(days=20))["waiting"] == 1
    assert outcomes(book) == []
    game(conn, 61, ["home_run"])  # after the window
    grade(book, conn, LAST + timedelta(days=1))
    assert (outcomes(book)[0]["pa"], outcomes(book)[0]["complete"]) == (2, False)


@pytest.mark.parametrize(
    ("status", "pitched", "why"), [("F", False, "no pitch data"), ("S", True, "not final")]
)
def test_missing_or_unfinished_games_stop_all_grading(book, conn, status, pitched, why) -> None:
    game(conn, 1, ["single"] * 100)
    game(conn, 2, ["single"], status, pitched)
    with pytest.raises(GradingError, match=why):
        grade(book, conn, LAST)
    assert outcomes(book) == []


def test_no_schedule_on_file_stops_all_grading(book, conn) -> None:
    with pytest.raises(GradingError, match="no schedule"):
        grade(book, conn, LAST)


def test_a_hitter_whose_official_log_disagrees_is_refused_by_name(book, conn) -> None:
    game(conn, 1, ["single", "strikeout"])
    conn.execute(
        "CREATE TABLE player_game_batting (player_id INTEGER, season INTEGER, game_date DATE, "
        "game_pk INTEGER, ab INTEGER, hits INTEGER, bb INTEGER, hbp INTEGER)"
    )
    conn.execute("INSERT INTO player_game_batting VALUES (1, 2027, '2027-05-02', 1001, 3, 1, 0, 0)")
    got = grade(book, conn, LAST)
    assert got["graded"] == 0 and got["refused"][0]["subject_id"] == 1
    assert got["refused"][0]["games"] == [1001]
    conn.execute("UPDATE player_game_batting SET ab = 2")
    assert grade(book, conn, LAST)["graded"] == 1


def test_a_changed_scoring_call_is_added_as_a_correction(book, conn) -> None:
    game(conn, 1, ["single", "strikeout"])
    grade(book, conn, LAST)
    conn.execute("UPDATE statcast_all_pitches SET events = 'field_error' WHERE events = 'single'")
    grade(book, conn, LAST)
    assert [o["reached"] for o in outcomes(book)] == [1, 0]
    assert "corrects_seq" in outcomes(book)[1]


def test_the_command_reports_and_fails_loudly(book, conn, tmp_path: Path, monkeypatch) -> None:
    from typer.testing import CliRunner

    from padres_analytics import cli

    store = tmp_path / "store.db"
    store.write_bytes(b"x")
    monkeypatch.setattr(cli, "DUCKDB_PATH", store)
    monkeypatch.setattr("padres_analytics.storage.db.connect", lambda **_: nullcontext(conn))
    args = ["lab", "grade-forecasts", "--record", str(book.folder), "--through", "2027-05-05"]
    got = CliRunner().invoke(cli.app, args)
    assert got.exit_code == 1 and "Nothing was graded" in got.output


def test_a_postponed_game_counts_on_the_day_it_was_played(book, conn) -> None:
    """The schedule keeps the first date; the pitches carry the real one."""
    game(conn, 1, ["single", "strikeout"])
    game(conn, 30, ["walk"])
    conn.execute("UPDATE game_schedule SET game_date = '2027-05-03' WHERE game_pk = 1030")
    assert grade(book, conn, DAY + timedelta(days=10))["waiting"] == 1
    grade(book, conn, LAST)
    assert (outcomes(book)[0]["pa"], outcomes(book)[0]["reached"]) == (3, 2)


def test_a_schedule_not_refreshed_since_stops_all_grading(book, conn) -> None:
    """It holds finished games only, so an old one cannot show what is missing."""
    game(conn, 1, ["single"] * 100)
    midnight = datetime.combine(LAST + timedelta(days=1), time())
    # At 12:20 a late game can still be on, and an unfinished game is not on the schedule.
    for early in (midnight - timedelta(hours=1), midnight + timedelta(minutes=20)):
        with pytest.raises(GradingError, match="last refreshed"):
            grade(book, conn, LAST, refreshed=early)
    assert outcomes(book) == []
    nightly_sync = midnight + timedelta(hours=3, minutes=30)
    assert grade(book, conn, LAST, refreshed=nightly_sync)["graded"] == 1
