from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import duckdb
import pytest

from padres_analytics.ingest import milb_statcast as ms
from padres_analytics.ingest import nightly
from padres_analytics.ingest import savant_daily as sd
from padres_analytics.storage.schemas import initialize

D = [date(2027, 6, 1) + timedelta(n) for n in range(8)]
FEED = replace(sd.STANCE, min_per_game=1)
HEAD = ",".join(["id", "name", "bat_side", "side", *sd.STANCE.columns])


@pytest.fixture
def db(tmp_path: Path) -> duckdb.DuckDBPyConnection:
    conn = duckdb.connect(str(tmp_path / "p.db"))
    initialize(conn)
    for day in D:
        conn.execute(
            "INSERT INTO game_schedule (game_pk, game_date, season, game_type, home_score) "
            "VALUES (?, ?, 2027, 'R', 3)",
            [day.toordinal(), day],
        )
    return conn


def load(conn: duckdb.DuckDBPyConnection, bad: set[date], today: date) -> str:
    def fetch(_: sd.Feed, day: date) -> str:
        row = f'{day.toordinal()},"Fake, Bat",L,L,30,25,24.5,-12.5,31,2'
        return HEAD if day in bad else f"{HEAD}\n{row}"

    return nightly.load_feed(conn, FEED, D[0], D[-1], today, fetch=fetch, delay_seconds=0)


def test_a_bad_day_is_stepped_over_reported_once_and_filled_later(db):
    stored = "SELECT count(*) FROM batting_stance_daily"
    assert load(db, {D[2], D[5]}, D[-1] + timedelta(1)) == f"6 rows; no data for {D[2]}, {D[5]}"
    with pytest.raises(nightly.StepFailedError, match=str(D[5])):
        load(db, {D[5]}, D[5] + timedelta(nightly.LATE_DAYS))
    assert db.execute(stored).fetchone() == (7,)
    assert load(db, set(), D[-1] + timedelta(9)) == "1 rows"


def test_an_outage_stops_the_feed(db):
    with pytest.raises(nightly.StepFailedError, match="5 bad days in a row, last: stopped at"):
        load(db, set(D), D[-1])
    # Bad days with good ones between them are holes, not an outage.
    assert load(db, set(D[::2]), D[-1] + timedelta(30)).startswith("4 rows")


def test_one_failed_step_does_not_stop_the_next():
    ran = []

    def boom() -> str:
        raise ValueError("down")

    todo = [("a", boom), ("b", lambda: str(ran.append("b")))]
    assert nightly.run(iter(todo)) == ["a"]
    assert ran == ["b"]


def test_winter_loads_nothing_and_still_checks_totals(monkeypatch):
    monkeypatch.setattr(nightly, "steps", lambda *_: pytest.fail("asked in winter"))
    monkeypatch.setattr(nightly.totals, "run_check", lambda: [])
    for day in ("2027-01-05", "2027-03-14", "2027-11-11"):
        assert nightly.main(["--minors", "x.duckdb", "--today", day]) == 0


def test_the_season_opens_the_right_steps(db, monkeypatch):
    from contextlib import nullcontext

    monkeypatch.setattr(nightly, "connect", lambda **_: nullcontext(db))

    def names(day: date) -> list[str]:
        return [name for name, _ in nightly.steps(day, Path("x"))]

    weekday = [
        "leaders",
        "lineups",
        "stance",
        "pitcher-body",
        "affiliate-hitting",
        "minor-pitches",
        "totals",
    ]
    assert names(date(2027, 6, 9)) == weekday
    assert set(names(date(2027, 6, 13))) - set(weekday) == {"pitch-sample", "minor-lines"}
    assert "win-probability" in names(date(2027, 10, 5))
    assert names(date(2028, 3, 20)) == ["minor-pitches", "totals"]


def test_minor_pitches_ask_again_for_late_games_and_keep_what_a_short_reply_would_drop():
    conn = duckdb.connect()
    ms.create_tables(conn)
    conn.execute(
        "INSERT INTO games VALUES (1, ?, 11, 'AAA', 'PCL'), (2, ?, 11, 'AAA', 'PCL')", D[:2]
    )

    def reply(rows: int):
        head = "game_pk,game_date,at_bat_number,pitch_number\n"
        return lambda day: head + "".join(f"1,{day},{i},1\n" for i in range(rows))

    def held() -> list[tuple[int]]:
        return conn.execute(
            "SELECT count(*) FROM pitches GROUP BY game_date ORDER BY game_date"
        ).fetchall()

    assert ms.load_season(conn, 2027, fetch=reply(10), delay_seconds=0) == {}
    ms.load_season(conn, 2027, fetch=reply(12), delay_seconds=0, refresh_from=D[1])
    assert held() == [(10,), (12,)]
    failed = ms.load_season(conn, 2027, fetch=reply(3), delay_seconds=0, refresh_from=D[1])
    assert list(failed) == [D[1]]
    assert held() == [(10,), (12,)]
