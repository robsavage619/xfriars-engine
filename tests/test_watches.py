"""A watch says nothing until it is due, answers once, and never leaves its own file."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import duckdb
import pytest

from padres_analytics.study.forecast_ledger import LedgerError
from padres_analytics.study.watches import Watch, WatchBook

SHA = "a" * 64
WINTER = datetime(2026, 12, 29, 18, tzinfo=UTC)
PRIVATE_ONLY = ("stat_candidates", "board_leads", "tweet_drafts", "predictions")
W = Watch(
    player_id=1, player="Test Hitter", claim="keeps half his new walks", measure="walk_rate",
    role="hitter", club="SD", tied_to_club=False, baseline=0.0, persistence=0.2, prediction=0.1,
    meaningful=0.03, evidence_through=date(2026, 9, 27), source_sha256=SHA, rule="test",
    opens=date(2027, 3, 1), closes=date(2027, 9, 30), remind_on=date(2027, 5, 1), needed=40,
    update_rule="new window only", disconfirmed_if="less than 3 points above his old rate",
)  # fmt: skip


def at(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, 20, tzinfo=UTC)


@pytest.fixture
def book(tmp_path: Path) -> WatchBook:
    return WatchBook(tmp_path, "simulated")


def games(
    conn: duckdb.DuckDBPyConnection, n: int, walks: int, first: date = date(2027, 4, 1),
    club: str = "SD", pitched: bool = True, tag: int = 0,
) -> None:  # fmt: skip
    """``n`` games of 10 trips for hitter 1, and 10 without a walk for hitter 2."""
    for g in range(n):
        pk, day = 1000 + tag + g, first + timedelta(days=g)
        conn.execute(
            "INSERT INTO game_schedule (game_pk, season, game_date, game_type, status, "
            "ingested_at) VALUES (?, 2027, ?, 'R', 'F', '2027-12-01')",
            [pk, day],
        )
        for ab in range(20 if pitched else 0):
            event = "walk" if ab < walks else "field_out"
            conn.execute(
                "INSERT INTO statcast_all_pitches (game_pk, at_bat_number, pitch_number, batter, "
                "pitcher, events, woba_denom, game_date, season, game_type, inning_topbot, "
                "home_team, away_team) VALUES (?, ?, 1, ?, 9, ?, 1, ?, 2027, 'R', 'Bot', ?, 'LAD')",
                [pk, ab, 1 + ab // 10, event, str(day), club],
            )


def test_it_gives_away_nothing_until_both_gates_open(book, padres_db) -> None:
    book.add(W, WINTER)
    games(padres_db, 3, 5)
    assert book.check(W.id, padres_db, SHA, at(date(2027, 4, 20)))["status"] == "not_due"
    early = book.check(W.id, padres_db, SHA, at(date(2027, 5, 2)))
    assert early == {"id": W.id, "status": "waiting", "have": 30, "needed": 40}
    assert book.verify() == 1  # neither look wrote a line
    # the 41st trip and later never count, however they went
    games(padres_db, 1, 5, date(2027, 5, 3), tag=50)
    games(padres_db, 5, 0, date(2027, 5, 4), tag=60)
    done = book.check(W.id, padres_db, SHA, at(date(2027, 6, 1)))
    assert (done["status"], done["n"], done["last_day"]) == ("graded", 40, "2027-05-03")
    # 50% for him against 25% for the league on the same dates
    assert done["value"] == pytest.approx(0.25) and done["verdict"] == "held"
    assert book.check(W.id, padres_db, SHA, at(date(2027, 7, 1))) == done
    assert book.report(at(date(2027, 7, 1)))["beat_baseline"] == 1


def test_no_hindsight_no_duplicates_no_hedging(book) -> None:
    book.add(W, WINTER)
    assert book.add(W, WINTER)["seq"] == 1  # the same words again change nothing
    with pytest.raises(LedgerError, match="already on file"):
        book.add(replace(W, prediction=0.18), WINTER)
    with pytest.raises(LedgerError, match="already on file"):
        book.add(replace(W, opens=date(2027, 4, 1), prediction=-0.1), WINTER)
    with pytest.raises(LedgerError, match="too late"):
        book.add(replace(W, player_id=5), at(date(2027, 3, 1)))
    with pytest.raises(LedgerError, match="decline it"):
        book.add(replace(W, player_id=5, prediction=0.01), WINTER)


def test_a_correction_keeps_the_old_watch_and_never_grades_it(book, padres_db) -> None:
    book.add(W, WINTER)
    new = replace(W, opens=date(2027, 6, 1), remind_on=date(2027, 7, 1), prediction=0.08)
    with pytest.raises(LedgerError, match="needs a reason"):
        book.add(new, at(date(2027, 5, 1)), replaces=W.id)
    book.add(new, at(date(2027, 5, 1)), replaces=W.id, reason="baseline used the wrong season")
    games(padres_db, 5, 5)
    now = at(date(2027, 5, 20))
    assert book.check(W.id, padres_db, SHA, now)["status"] == "superseded"
    assert book.report(now)["status"] == {"superseded": 1, "open": 1}
    assert [x["data"]["prediction"] for x in book.lines()] == [0.1, 0.08]


def test_each_way_of_not_knowing_has_its_own_name(book, padres_db) -> None:
    watches = [
        replace(W, tied_to_club=True),
        replace(W, player_id=2, needed=500),
        replace(W, player_id=9, measure="sinker_share", role="reliever", needed=10),
    ]
    for w in watches:
        book.add(w, WINTER)
    games(padres_db, 5, 5, club="SF")
    padres_db.execute("UPDATE statcast_all_pitches SET pitch_type = 'SI'")
    games(padres_db, 1, 0, date(2027, 6, 1), pitched=False, tag=50)
    now = at(date(2027, 6, 5))
    assert book.check(W.id, padres_db, SHA, now)["status"] == "data_failure"
    padres_db.execute("DELETE FROM game_schedule WHERE game_pk = 1050")
    status = [book.check(w.id, padres_db, SHA, at(date(2027, 10, 5)))["status"] for w in watches]
    assert status == ["team_change", "insufficient_support", "changed_role"]
    assert book.report(at(date(2027, 10, 5)))["data_failures"] == 1


def test_a_source_correction_is_added_beside_the_first_answer(book, padres_db) -> None:
    book.add(W, WINTER)
    games(padres_db, 5, 5)
    now = at(date(2027, 6, 1))
    first = book.check(W.id, padres_db, SHA, now)
    assert book.check(W.id, padres_db, SHA, now, recheck=True) == first
    padres_db.execute("UPDATE statcast_all_pitches SET events = 'field_out' WHERE batter = 1")
    fixed = book.check(W.id, padres_db, SHA, now, recheck=True)
    assert fixed["corrects_seq"] == 2 and fixed["value"] == 0
    assert book.verify() == 3


def test_a_graded_watch_makes_no_lead_draft_or_claim(book, padres_db) -> None:
    book.add(W, WINTER)
    games(padres_db, 5, 5)

    def rows() -> list[int]:
        return [padres_db.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in PRIVATE_ONLY]

    before = rows()
    assert book.check(W.id, padres_db, SHA, at(date(2027, 6, 1)))["status"] == "graded"
    assert rows() == before
    source = Path(__file__).parents[1] / "src/padres_analytics/study/watches.py"
    assert not any(t in source.read_text() for t in (*PRIVATE_ONLY, "INSERT", "UPDATE"))
