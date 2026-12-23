from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta

import pytest

from padres_analytics.study.change_record import (
    ChangeRecord,
    Observation,
    available_at,
    verdict,
)
from padres_analytics.study.forecast_ledger import LedgerError

MAY15 = date(2030, 5, 15)
CLOCK = available_at(MAY15) + timedelta(hours=1)
OBS = Observation(
    player_id=1, role="hitter", family="decisions", feature="low_breaking_swing", unit="share",
    evidence="process", as_of=MAY15, status="alert", onset_est=date(2030, 5, 1),
    onset_lo=date(2030, 4, 24), onset_hi=date(2030, 5, 6), opportunity="pitches", n_before=180,
    n_after=70, baseline=0.40, shift=-0.15, lo=-0.24, hi=-0.06,
    strongest_rival="pitchers threw them further out", evidence_against="70 pitches",
    falsified_if="his next 70 are back within .05 of the old rate",
    next_observation="70 more low breaking balls", review_on=date(2030, 6, 15),
    outcome_unit="on-base per PA", outcome_margin=0.02, source="simulated",
    source_sha256="0" * 64, rule="fixture", rule_commit="none",
)  # fmt: skip


def book(tmp_path) -> ChangeRecord:
    return ChangeRecord(tmp_path, "simulated")


def test_a_later_onset_estimate_never_moves_the_first_alert(tmp_path):
    rec = book(tmp_path)
    first = rec.observe(OBS, CLOCK)
    later = date(2030, 5, 22)
    again = rec.observe(
        replace(OBS, as_of=later, onset_est=date(2030, 4, 26), onset_lo=date(2030, 4, 20)),
        available_at(later),
    )
    assert again["data"]["alerted_at"] == first["at"]
    line = rec.timeline(1, "low_breaking_swing")
    assert (line["onset_est"], line["first_alert"]) == ("2030-04-26", first["at"])
    assert line["first_verdict"] is None


def test_a_watch_is_not_an_alert_and_cannot_be_graded(tmp_path):
    rec = book(tmp_path)
    watch = rec.observe(replace(OBS, status="watch", hi=0.02), CLOCK)
    assert watch["data"]["alerted_at"] is None
    with pytest.raises(LedgerError, match="not an alert"):
        rec.grade_results(watch["seq"], 0, -1, 1, date(2030, 5, 17), date(2030, 6, 1), 90,
                          datetime.fromisoformat("2030-07-01T12:00:00-07:00"))  # fmt: skip


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"hi": 0.01}, "include no change"),
        ({"falsified_if": ""}, "falsified_if"),
        ({"onset_est": date(2030, 5, 20), "onset_hi": date(2030, 5, 20)}, "onset"),
        ({"n_after": 0}, "opportunities"),
    ],
)
def test_a_claim_that_cannot_be_wrong_is_refused(tmp_path, change, message):
    with pytest.raises(LedgerError, match=message):
        book(tmp_path).observe(replace(OBS, **change), CLOCK)


def test_nothing_is_recorded_before_the_games_were_available_or_long_after(tmp_path):
    for clock in (available_at(MAY15) - timedelta(minutes=1), CLOCK + timedelta(days=9)):
        with pytest.raises(LedgerError):
            book(tmp_path).observe(OBS, clock)


def test_a_change_that_helped_nobody_keeps_its_alert(tmp_path):
    rec = book(tmp_path)
    seq = rec.observe(OBS, CLOCK)["seq"]
    end, clock = date(2030, 6, 20), available_at(date(2030, 6, 20))
    with pytest.raises(LedgerError, match="after the alert"):
        rec.grade_results(seq, -0.03, -0.05, -0.021, MAY15, end, 100, clock)
    rec.follow_behavior(seq, "persisted", "same rate on 75 more", date(2030, 5, 16), end, 75, clock)
    out = rec.grade_results(seq, -0.03, -0.05, -0.021, date(2030, 5, 16), end, 100, clock)
    assert out["data"]["verdict"] == "hurt"
    line = rec.timeline(1, "low_breaking_swing")
    assert line["first_alert"] < line["first_verdict"]
    assert [x["event"] for x in line["steps"]] == ["observation", "behavior", "result"]


def test_a_wide_interval_is_unresolved_not_no_difference():
    assert verdict(-0.05, 0.05, 0.02) == "unresolved"
    assert verdict(-0.01, 0.015, 0.02) == "made no real difference"
    assert verdict(0.021, 0.06, 0.02) == "helped"
