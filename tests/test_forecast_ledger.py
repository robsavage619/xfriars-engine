from __future__ import annotations

import json
import math
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from padres_analytics.study.forecast_ledger import START, Ledger, LedgerError

SHA = "a" * 64
DAY = date(2027, 5, 1)
NOON = datetime(2027, 5, 1, 12)
LAST = date(2027, 9, 28)


@pytest.fixture
def book(tmp_path: Path) -> Ledger:
    ledger = Ledger(tmp_path, "simulated")
    ledger.start_run(DAY, "m1", [1, 2], NOON)
    return ledger


def rec(subject=1, day=DAY, now=NOON, p: float | None = 0.33, **kw):
    prediction = None if p is None else {"p": p, "lo": 0.28, "hi": 0.39}
    base = dict(
        kind="simulated", made_at=now.isoformat(), as_of=day.isoformat(), snapshot_sha256=SHA,
        model_version="m1", subject_id=subject, eligible=True, abstained=p is None,
        reason="too few PA" if p is None else None, prediction=prediction, alternatives=[],
        horizon={"unit": "PA", "n": 100}, matures_when=LAST.isoformat(),
        scoring_rule="log_loss_per_pa",
    )  # fmt: skip
    return base | kw


def grade(book, rid, pa=100, reached=30, through=date(2027, 6, 1), now=None, first=None):
    first = first or (DAY + timedelta(days=1) if pa else None)
    now = now or datetime.combine(through + timedelta(days=1), datetime.min.time())
    return book.grade(rid, pa, reached, first, through, SHA, now)


def test_a_day_that_was_missed_cannot_be_filled_in_later(book):
    late = NOON + timedelta(days=9)
    with pytest.raises(LedgerError, match="too late"):
        book.start_run(DAY + timedelta(days=3), "m1", [1], late)
    with pytest.raises(LedgerError, match="too late"):
        book.add(rec(now=late), late)
    due = [DAY, DAY + timedelta(days=7), DAY + timedelta(days=14)]
    assert book.report(late, due)["missed_runs"] == ["2027-05-08"]


def test_backdating_and_future_evidence_are_refused(book):
    with pytest.raises(LedgerError, match="clock's time"):
        book.add(rec(now=NOON - timedelta(hours=1)), NOON)
    with pytest.raises(LedgerError, match="after the clock"):
        book.start_run(DAY + timedelta(days=1), "m1", [1], NOON)
    with pytest.raises(LedgerError, match="behind the last line"):
        early = NOON - timedelta(hours=1)
        book.add(rec(now=early), early)


def test_running_twice_writes_once_and_a_second_opinion_is_refused(book):
    rid, size = book.add(rec(), NOON), book.verify()
    later = NOON + timedelta(hours=3)
    assert book.add(rec(now=later), later) == rid
    book.start_run(DAY, "m1", [2, 1], later)
    assert book.verify() == size
    with pytest.raises(LedgerError, match="different answer"):
        book.add(rec(p=0.35, now=later), later)
    with pytest.raises(LedgerError, match="other eligible"):
        book.start_run(DAY, "m1", [1], later)


def test_every_eligible_hitter_needs_a_line(book):
    book.add(rec(), NOON)
    assert book.report(NOON)["gaps"] == 1
    book.add(rec(subject=2, p=None), NOON)
    got = book.report(NOON)
    assert (got["gaps"], got["forecasts"], got["abstained"]) == (0, 1, 1)
    with pytest.raises(LedgerError, match="no run on file"):
        book.add(rec(subject=3), NOON)
    with pytest.raises(LedgerError, match="reason"):
        book.add(rec(subject=2, p=None, reason=""), NOON)


def test_a_horizon_is_graded_when_full_or_when_time_is_up(book):
    a, b = book.add(rec(), NOON), book.add(rec(subject=2), NOON)
    with pytest.raises(LedgerError, match="not due"):
        grade(book, a, pa=60, reached=20)
    grade(book, a)
    assert book.report(datetime(2027, 6, 2))["open"] == 1
    end = datetime(2027, 10, 2)
    assert book.report(end)["overdue"] == 1
    grade(book, b, pa=0, reached=0, through=date(2027, 10, 1), now=end)
    got = book.report(end)
    assert got["complete"]["n"] == 1 and got["incomplete"]["n"] == 1
    assert got["no_plate_appearances"] == 1 and got["overdue"] == 0
    want = -(0.30 * math.log(0.33) + 0.70 * math.log(0.67))
    assert got["complete"]["log_loss_per_pa"] == pytest.approx(want)
    assert got["incomplete"]["log_loss_per_pa"] is None


def test_games_outside_the_window_do_not_count(book):
    rid = book.add(rec(), NOON)
    with pytest.raises(LedgerError, match="after the day it was made"):
        grade(book, rid, first=DAY)
    with pytest.raises(LedgerError, match="inside the horizon"):
        grade(book, rid, pa=101)
    with pytest.raises(LedgerError, match="a day that is over"):
        grade(book, rid, now=datetime(2027, 5, 20))


def test_games_between_the_evidence_and_the_forecast_do_not_count(book):
    now = NOON + timedelta(days=2)
    rid = book.add(rec(now=now), now)
    with pytest.raises(LedgerError, match="after the day it was made"):
        grade(book, rid, first=DAY + timedelta(days=1))
    grade(book, rid, first=DAY + timedelta(days=3))


def test_a_late_correction_is_added_and_the_first_result_stays(book):
    rid = book.add(rec(), NOON)
    first = grade(book, rid)
    later = datetime(2027, 6, 9)
    assert grade(book, rid, now=later)["seq"] == first["seq"]
    fixed = grade(book, rid, reached=31, now=later)
    assert fixed["data"]["corrects_seq"] == first["seq"]
    got = book.report(later)
    assert got["corrections"] == 1 and got["complete"]["n"] == 1
    assert [r["data"]["reached"] for r in book.lines() if r["event"] == "outcome"] == [30, 31]


def test_simulated_records_never_reach_the_real_file(book, tmp_path):
    real = Ledger(tmp_path, "real")
    real.start_run(DAY, "m1", [1], NOON)
    with pytest.raises(LedgerError, match="real records only"):
        real.add(rec(), NOON)
    rid = book.add(rec(), NOON)
    grade(book, rid)
    got = real.report(datetime(2027, 6, 2))
    assert got["forecasts"] == 0 and got["complete"]["n"] == 0


@pytest.mark.parametrize("attack", ["edit", "drop", "swap", "cut"])
def test_an_altered_file_is_noticed(book, attack):
    book.add(rec(), NOON)
    book.add(rec(subject=2), NOON)
    raw = book.path.read_text().splitlines(keepends=True)
    if attack == "edit":
        line = json.loads(raw[1])
        line["data"]["prediction"]["p"] = 0.30
        raw[1] = json.dumps(line) + "\n"
    if attack == "drop":
        del raw[1]
    if attack == "swap":
        raw[1], raw[2] = raw[2], raw[1]
    if attack == "cut":
        raw[2] = raw[2][:40]
    book.path.write_text("".join(raw))
    with pytest.raises(LedgerError):
        book.verify()
    with pytest.raises(LedgerError):
        book.add(rec(subject=2, p=None), NOON)


def test_lines_cut_from_the_end_show_against_a_noted_head(book):
    book.add(rec(), NOON)
    head = book.head()
    book.path.write_text(book.path.read_text().splitlines(keepends=True)[0])
    assert book.verify() == 1
    with pytest.raises(LedgerError, match="last seen"):
        book.verify(head)


@pytest.mark.parametrize(
    "bad",
    [
        {"snapshot_sha256": "abc"},
        {"model_version": ""},
        {"scoring_rule": "vibes"},
        {"horizon": {"unit": "G", "n": 10}},
        {"matures_when": "2027-05-01"},
        {"prediction": {"p": 0.5, "lo": 0.6, "hi": 0.7}},
        {"record_id": "mine"},
        {"alternatives": [{"name": "x", "p": 1.0}]},
        {"alternatives": [{"name": "x", "p": 0.3}, {"name": "x", "p": 0.4}]},
    ],
)
def test_an_incomplete_record_is_refused_and_nothing_is_written(book, bad):
    size = book.verify()
    with pytest.raises(LedgerError):
        book.add(rec(**bad), NOON)
    assert book.verify() == size


def test_an_empty_ledger_reports_zero(tmp_path):
    got = Ledger(tmp_path, "real").report(NOON)
    assert got["forecasts"] == got["complete"]["n"] == 0
    assert Ledger(tmp_path, "real").head() == START


def test_an_evening_in_san_diego_is_still_today(tmp_path):
    book = Ledger(tmp_path, "simulated")
    evening = datetime(2027, 5, 2, 1, tzinfo=UTC)  # 6 p.m. Pacific on May 1
    book.start_run(DAY, "m1", [1], evening)
    rid = book.add(rec(now=evening), evening)
    # May 2 is the next day of games, and May 1 cannot be graded while it is being played.
    with pytest.raises(LedgerError, match="a day that is over"):
        grade(book, rid, pa=1, reached=0, through=DAY, now=evening)
    later = datetime(2027, 6, 2, 12, tzinfo=UTC)
    assert (
        grade(book, rid, first=DAY + timedelta(days=1), now=later)["data"]["first_game"]
        == "2027-05-02"
    )


def test_rivals_are_scored_on_the_same_plate_appearances(book):
    rivals = [{"name": "league", "p": 0.30}]
    ids = [book.add(rec(alternatives=rivals), NOON), book.add(rec(subject=2), NOON)]
    for rid, reached in zip(ids, (30, 50), strict=True):
        grade(book, rid, reached=reached)
    got = book.report(datetime(2027, 6, 2))["complete"]["alternatives"]["league"]
    want = 0.3 * math.log(0.30 / 0.33) + 0.7 * math.log(0.70 / 0.67)
    assert got["n"] == 1 and got["gain_per_pa"] == pytest.approx(want)
