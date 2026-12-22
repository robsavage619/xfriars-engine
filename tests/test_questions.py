from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pytest

from padres_analytics.storage.schemas import initialize
from padres_analytics.study import forecast_rehearsal as fr
from padres_analytics.study import questions as qs

NOW = datetime(2027, 6, 9, 9, 0)  # a Wednesday
POWER = {"effect_bar": 1.0}


def rehearsed(db, qid: str, detectable: float = 0.8, at: datetime = NOW) -> str:
    arm = {"detectable_effect_points": detectable, "pa_weighted_detectable_effect_points": 1.0}
    report = {"summary": {"vs_actual": arm}, "seasons_refused": {}, "credit": "raw",
              "seasons_requested": [2016], "plan_sha256": "abc"}  # fmt: skip
    return fr.record(db, qid, report, at)


@pytest.fixture
def db(tmp_path: Path) -> duckdb.DuckDBPyConnection:
    conn = duckdb.connect(str(tmp_path / "p.db"))
    initialize(conn)
    return conn


def fields(tag: str = "a", **extra: Any) -> dict[str, Any]:
    base = {
        "decision": f"extend {tag}", "intervention": "extend", "comparison": "wait",
        "population": f"hitters {tag}", "outcome": "WAR", "horizon": "2 years",
        "disconfirming_result": "WAR flat", "simpler_explanation": "age curve",
        "decision_changing_fact": "a medical report",
    }  # fmt: skip
    return {**base, **extra}


def on_file(db) -> list[str]:
    """Every ID filed so far, for a proposer who has read them all."""
    return [r[0] for r in db.execute("SELECT DISTINCT question_id FROM lab_questions").fetchall()]


def test_same_six_fields_one_id_and_duplicate_refused(db):
    qid = qs.propose(db, fields(), NOW)
    assert qid == qs.question_id(fields(decision="  EXTEND   a "))
    with pytest.raises(qs.QuestionError, match=qid):
        qs.propose(db, fields(decision="Extend A"), NOW)
    qs.alias(db, qid, "should we lock him up?", NOW)
    assert db.execute("SELECT COUNT(*) FROM lab_questions").fetchone()[0] == 1
    assert db.execute("SELECT COUNT(*) FROM lab_question_aliases").fetchone()[0] == 1


@pytest.mark.parametrize("gap", ["disconfirming_result", "simpler_explanation", "horizon"])
def test_missing_required_field_writes_nothing(db, gap):
    with pytest.raises(qs.QuestionError, match=gap):
        qs.propose(db, fields(**{gap: " "}), NOW)
    assert db.execute("SELECT COUNT(*) FROM lab_questions").fetchone()[0] == 0


def test_revisions_append_and_moves_are_checked(db):
    qid = qs.propose(db, fields(), NOW)
    assert qs.revise(db, qid, {"state": "exploratory", "owner": "rob"}, NOW) == 2
    with pytest.raises(qs.QuestionError, match="cannot move"):
        qs.revise(db, qid, {"state": "supported", "lesson": "x"}, NOW)
    with pytest.raises(qs.QuestionError, match="registered_design"):
        qs.revise(db, qid, {"state": "registered"}, NOW)
    rehearsed(db, qid)
    qs.revise(
        db, qid, {"state": "registered", "registered_design": "endpoint WAR, n=200", **POWER}, NOW
    )
    rows = db.execute(
        "SELECT revision, state, owner FROM lab_questions ORDER BY revision"
    ).fetchall()
    assert rows == [(1, "proposed", None), (2, "exploratory", "rob"), (3, "registered", "rob")]
    with pytest.raises(qs.QuestionError, match="identity"):
        qs.revise(db, qid, {"horizon": "5 years"}, NOW)


def test_registering_refuses_a_design_that_cannot_see_its_bar(db):
    qid = qs.propose(db, fields(), NOW)
    qs.revise(db, qid, {"state": "exploratory"}, NOW)
    design = {"state": "registered", "registered_design": "six-event wOBA", "effect_bar": 1.0}
    with pytest.raises(qs.QuestionError, match="needs a stored rehearsal"):
        qs.revise(db, qid, design, NOW)
    rehearsed(db, qid, 1.075)
    with pytest.raises(
        qs.QuestionError, match=r"detectable effect 1\.075 is worse than the bar 1\.0"
    ):
        qs.revise(db, qid, design, NOW)
    assert qs.revise(db, qid, {"owner": "rob"}, NOW) == 3  # exploratory keeps it
    assert (qs.latest(db, qid) or {})["state"] == "exploratory"
    rehearsed(db, qid, 0.8, NOW + timedelta(hours=1))  # a later, stronger design replaces it
    assert qs.revise(db, qid, design, NOW) == 4


def test_a_typed_detectable_effect_is_not_a_field(db):
    qid = qs.propose(db, fields(), NOW)
    with pytest.raises(qs.QuestionError, match="unknown fields"):
        qs.revise(db, qid, {"detectable_effect": 0.1}, NOW)


def test_applying_the_same_revision_twice_writes_one(db):
    qid = qs.propose(db, fields(), NOW)
    qs.revise(db, qid, {"state": "exploratory"}, NOW)
    rehearsed(db, qid)
    change = {
        "state": "registered", "registered_design": "six-event wOBA", "as_of": "2026-12-18",
        "est_cost": 0.0, "is_long": False, "evidence_ids": ["e1"], **POWER,
    }  # fmt: skip
    assert qs.revise(db, qid, change, NOW) == 3
    with pytest.raises(qs.QuestionError, match=f"{qid} revision 3 already has these values"):
        qs.revise(db, qid, dict(change), NOW)
    assert db.execute("SELECT max(revision), count(*) FROM lab_questions").fetchone() == (3, 3)
    assert qs.revise(db, qid, {**change, "owner": "rob"}, NOW) == 4


def test_closing_needs_a_lesson_and_blocked_needs_a_reason_and_no_verdict(db):
    qid = qs.propose(db, fields(), NOW)
    qs.revise(db, qid, {"state": "exploratory"}, NOW)
    with pytest.raises(qs.QuestionError, match="lesson"):
        qs.revise(db, qid, {"state": "retired"}, NOW)
    with pytest.raises(qs.QuestionError, match="blocked_reason"):
        qs.revise(db, qid, {"state": "blocked"}, NOW)
    with pytest.raises(qs.QuestionError, match="collection task"):
        qs.revise(db, qid, {"state": "blocked", "blocked_reason": "no data", "verdict": "no"}, NOW)
    qs.revise(db, qid, {"state": "retired", "lesson": "age curve explains it"}, NOW)
    with pytest.raises(qs.QuestionError, match="new evidence"):
        qs.revise(db, qid, {"state": "exploratory"}, NOW)
    qs.revise(db, qid, {"state": "exploratory", "evidence_ids": ["e1"]}, NOW)


def test_search_by_player_club_and_mechanism(db):
    a = qs.propose(db, fields("a", player_ids=[1, 2], club_ids=[135], mechanisms=["velo"]), NOW)
    other = fields("b", player_ids=[3], club_ids=[119], mechanisms=["spin"])
    qs.propose(db, {**other, "differs_in": "population", "read_against": on_file(db)}, NOW)
    assert [r["question_id"] for r in qs.search(db, player_id=2)] == [a]
    assert [r["question_id"] for r in qs.search(db, club_id=135, mechanism="velo")] == [a]
    assert qs.search(db, player_id=2, club_id=119) == []


def _live(db, tag, **extra):
    base = {"est_cost": 1.0, "est_days": 0, "kind": "novel", "differs_in": "population",
            "read_against": on_file(db)}  # fmt: skip
    qid = qs.propose(db, fields(tag, **{**base, **extra}), NOW)
    qs.revise(db, qid, {"state": "exploratory"}, NOW)
    return qid


def test_queue_exclusions_are_logged(db):
    ok = _live(db, "ok")
    exp = _live(db, "exp", expires_on=date(2027, 6, 1))
    pro = _live(db, "pro", prohibited_source=True)
    unb = _live(db, "unb", est_cost=None)
    late = _live(db, "late", decision_by=NOW + timedelta(days=1), est_days=3)
    out = qs.queue(db, NOW)
    why = {e["question_id"]: e["reason"] for e in out["excluded"]}
    assert why == {exp: "expired", pro: "prohibited_source", unb: "unbounded_cost",
                   late: "cannot_finish"}  # fmt: skip
    assert [t["question_id"] for t in out["taken"]] == [ok]
    assert db.execute("SELECT COUNT(*) FROM lab_queue_log").fetchone()[0] == 5


def test_queue_order_and_determinism(db):
    nov = _live(db, "nov", decision_by=NOW + timedelta(days=30))
    rep = _live(db, "rep", kind="replication", revisit_on=date(2027, 6, 1))
    imm = _live(db, "imm", kind="rehearsal", reversal_plausible=True,
                decision_by=NOW + timedelta(hours=48))  # fmt: skip
    cheap = _live(db, "cheap", est_cost=0.5, decision_by=NOW + timedelta(days=30))
    out = qs.queue(db, NOW, slots=10)
    first = [t["question_id"] for t in out["taken"]]
    assert first == [imm, rep, cheap, nov]
    again = [t["question_id"] for t in qs.queue(db, NOW, slots=10)["taken"]]
    assert again == first
    small = qs.queue(db, NOW, slots=1)
    assert [w["question_id"] for w in small["waited"]] == [rep, cheap, nov]


def test_deep_slot_preempted_once_then_taken_and_only_once_a_week(db):
    long_ = _live(db, "long", is_long=True)
    imm = _live(db, "imm", kind="rehearsal", reversal_plausible=True,
                decision_by=NOW + timedelta(hours=40))  # fmt: skip
    day1 = qs.queue(db, NOW)
    assert [t["question_id"] for t in day1["taken"]] == [imm]
    day2 = qs.queue(db, NOW + timedelta(days=1))
    assert sorted((t["question_id"], t["reason"]) for t in day2["taken"]) == sorted(
        [(long_, "deep"), (imm, "short")]
    )
    day3 = qs.queue(db, NOW + timedelta(days=2))
    assert long_ in [w["question_id"] for w in day3["waited"]]
    rows = db.execute("SELECT reason FROM lab_queue_log WHERE question_id = ?", [long_]).fetchall()
    assert sorted(r[0] for r in rows) == ["deep", "preempted", "waited", "waited"]


REBOUND = {
    "decision": "Whether to pick below-average hitters for a rebound by history or playing time",
    "intervention": "Rank by history score (wOBA weighted 3/2/1, 220-PA prior) plus PA rank. "
    "Expected wOBA is not used.",
    "comparison": "The same hitters sorted by PA alone, ties by player ID",
    "population": "Hitters with at least 300 PA and below-average wOBA in 2025",
    "outcome": "At least 300 PA in 2026 and wOBA above the 2026 league average",
    "horizon": "The 2026 regular season",
}
REWORDED = {
    "decision": "Should we chase bounce-back bats using a track-record score rather than at-bats?",
    "intervention": "Sort struggling hitters by past results combined with plate appearances",
    "comparison": "Sort them by plate appearances alone",
    "population": "Hitters who were below average last season",
    "outcome": "Above-average hitting the following year",
    "horizon": "Next season",
}


def _closed(db) -> str:
    qid = qs.propose(db, fields(**REBOUND, est_cost=1.0), NOW)
    qs.revise(db, qid, {"state": "exploratory"}, NOW)
    qs.revise(db, qid, {"state": "retired", "lesson": "PA alone did as well"}, NOW)
    return qid


def test_a_reworded_closed_question_is_stopped_with_its_lesson(db):
    qid = _closed(db)
    with pytest.raises(qs.QuestionError, match=f"{qid}.*PA alone did as well"):
        qs.propose(db, fields(**REWORDED), NOW)
    with pytest.raises(qs.QuestionError, match="already asked"):
        qs.propose(db, fields(**{**REBOUND, "decision": "Find bounce-back bats"}), NOW)
    with pytest.raises(qs.QuestionError, match="already asked"):
        only = {**REBOUND, "population": REBOUND["population"] + " only"}
        qs.propose(db, fields(**only), NOW)
    with pytest.raises(qs.QuestionError, match="new seasons or evidence_ids"):
        qs.propose(db, fields(**REWORDED, supersedes=qid), NOW)


def test_a_different_question_and_a_second_look_get_through(db):
    qid = _closed(db)
    bats = {**REWORDED, "intervention": "Rank slumping hitters by bat speed"}
    with pytest.raises(qs.QuestionError, match="differs_in"):
        qs.propose(db, fields(**bats), NOW)
    with pytest.raises(qs.QuestionError, match="exposure"):
        qs.propose(db, fields(**bats, differs_in="window", read_against=on_file(db)), NOW)
    assert qs.propose(db, fields(**bats, differs_in="exposure", read_against=on_file(db)), NOW)
    chase = {**bats, "intervention": "Rank slumping hitters by chase rate", "outcome": "Home runs"}
    assert qs.propose(
        db, fields(**chase, differs_in=["exposure", "outcome"], read_against=on_file(db)), NOW
    )
    later = {k: v.replace("2026", "2027").replace("2025", "2026") for k, v in REBOUND.items()}
    with pytest.raises(qs.QuestionError, match="set supersedes"):
        qs.propose(db, fields(**later), NOW)
    assert qs.propose(db, fields(**later, supersedes=qid), NOW)
    arms = {"intervention": "Teams that cross two time zones", "comparison": "Teams at home"}
    travel = fields(population="MLB teams", outcome="Win percentage", horizon="Next game", **arms)
    assert qs.propose(db, travel, NOW)


def test_a_closed_look_alike_changes_what_is_taken_next(db):
    """Same two questions; the one already answered goes first only when nothing is on file."""

    def taken(close_first: bool) -> list[str]:
        db.execute("DELETE FROM lab_questions")
        if close_first:
            _closed(db)
        extra = {
            "est_cost": 0.5,
            "evidence_ids": ["e"],
            "differs_in": "outcome",
            "read_against": on_file(db),
        }
        again = qs.propose(db, fields(**REWORDED, **extra), NOW)
        fresh = _live(db, "x", intervention="more rest", outcome="ERA", differs_in=None)
        qs.revise(db, again, {"state": "exploratory"}, NOW)
        out = qs.queue(db, NOW, slots=1)
        names = {again: "again", fresh: "fresh"}
        return [names[t["question_id"]] for t in out["taken"] + out["waited"]]

    assert taken(close_first=False) == ["again", "fresh"]
    assert taken(close_first=True) == ["fresh", "again"]


def test_a_closed_verdict_needs_new_evidence_to_change(db):
    qid = _closed(db)
    with pytest.raises(qs.QuestionError, match="closed verdict"):
        qs.revise(db, qid, {"verdict": "supported"}, NOW)
    assert qs.revise(db, qid, {"verdict": "corrected", "evidence_ids": ["e9"]}, NOW) == 4


def test_an_undecided_question_shows_how_long_it_has_waited(db):
    old = _live(db, "old", expires_on=date(2027, 6, 1))
    new = _live(db, "new")
    set_date = "UPDATE lab_questions SET recorded_at = ? WHERE question_id = ?"
    db.execute(set_date, [NOW - timedelta(days=40), old])
    db.execute(set_date, [NOW, new])
    out = qs.queue(db, NOW)
    assert [(r["question_id"], r["days_open"]) for r in out["excluded"]] == [(old, 40)]
    assert [(r["question_id"], r["days_open"]) for r in out["taken"]] == [(new, 0)]


@pytest.mark.parametrize(
    ("part", "one", "other"),
    [
        ("population", "older hitters", "younger hitters"),
        ("population", "old hitters", "new hitters"),
        ("population", "hitters with high bat speed", "hitters with low bat speed"),
        ("population", "hitters in the first half", "hitters in the second half"),
        ("population", "hitters at home", "hitters on the road"),
        ("population", "pitchers with more rest", "pitchers with less rest"),
        ("population", "pitchers with long workloads", "pitchers with short workloads"),
        ("population", "hitters in April", "hitters in September"),
        ("intervention", "raise chase rate, improved discipline", "chase rate with a decline"),
        ("intervention", "increase fastball velocity", "decrease fastball velocity"),
        ("intervention", "faster bat speed", "slower bat speed"),
        ("outcome", "gain in wOBA", "drop in wOBA"),
    ],
)
def test_opposite_ends_are_different_questions(db, part, one, other):
    name = {"intervention": "exposure"}.get(part, part)
    qs.propose(db, fields(**{part: one}), NOW)
    with pytest.raises(qs.QuestionError, match="close to one on file"):
        qs.propose(db, fields(**{part: other}), NOW)
    qs.propose(db, fields(**{part: other, "differs_in": name, "read_against": on_file(db)}), NOW)


PLAIN_TALK = {
    "intervention": "Guys who came up empty all summer but have done it before",
    "comparison": "Guys who simply got the most trips",
    "population": "Big leaguers coming off a dud",
    "outcome": "Being a plus at the dish",
    "horizon": "The year ahead",
}


def test_a_wording_the_list_cannot_read_is_never_stored_in_silence(db):
    qid = _closed(db)
    plain = fields(**PLAIN_TALK, decision="Find comeback guys")
    with pytest.raises(qs.QuestionError, match=f"cannot tell.*{qid}.*PA alone did as well"):
        qs.propose(db, plain, NOW)
    assert qs.propose(db, {**plain, "read_against": [qid]}, NOW)


@pytest.mark.parametrize("claim", [{"differs_in": ["exposure"]}, {"supersedes": "not-on-file"}])
def test_naming_a_part_does_not_replace_reading_what_is_on_file(db, claim):
    qid = _closed(db)
    plain = fields(**PLAIN_TALK, decision="Find comeback guys", **claim)
    with pytest.raises(qs.QuestionError, match=f"cannot tell.*{qid}"):
        qs.propose(db, plain, NOW)
    assert qs.propose(db, {**plain, "read_against": [qid]}, NOW)


def test_a_named_difference_counts_only_for_a_question_that_was_read(db):
    qid = qs.propose(db, fields(population="older hitters"), NOW)
    young = fields(population="younger hitters", differs_in="population")
    with pytest.raises(qs.QuestionError, match=f"Set read_against to its ID.*{qid}"):
        qs.propose(db, young, NOW)
    assert qs.propose(db, {**young, "read_against": qid}, NOW)


@pytest.mark.parametrize("who", ["relievers", "Big leaguers past thirty"])
def test_a_filed_rewording_does_not_swallow_a_question_about_other_players(db, who):
    qid = _closed(db)
    qs.propose(db, fields(**PLAIN_TALK, repeats=qid), NOW)
    with pytest.raises(qs.QuestionError) as told:
        qs.propose(db, fields(**{**PLAIN_TALK, "population": who}), NOW)
    assert "already asked" not in str(told.value) and qid in str(told.value)


def test_a_filed_rewording_is_recognized_the_next_time(db):
    qid = _closed(db)
    assert qs.propose(db, fields(**PLAIN_TALK, repeats=qid), NOW) == qid
    assert db.execute("SELECT COUNT(DISTINCT question_id) FROM lab_questions").fetchone()[0] == 1
    again = {**PLAIN_TALK, "horizon": "Next year", "population": "Big leaguers after a dud"}
    with pytest.raises(qs.QuestionError, match=f"already asked.*{qid}"):
        qs.propose(db, fields(**again), NOW)
    kept = qs.propose(
        db, fields(**again, differs_in="population", read_against=[qid], est_cost=0.1), NOW
    )
    qs.revise(db, kept, {"state": "exploratory"}, NOW)
    fresh = _live(db, "x", intervention="more rest", outcome="ERA", read_against=[qid, kept])
    taken = qs.queue(db, NOW, slots=1)
    assert [t["question_id"] for t in taken["taken"]] == [fresh]
    assert taken["waited"][0]["prior"][0]["question_id"] == qid


def test_a_new_reason_for_the_same_measurement_is_named_not_stored_twice(db):
    qid = qs.propose(db, fields(mechanisms=["sleep"]), NOW)
    with pytest.raises(qs.QuestionError, match=f"{qid}.*reason is new .shadows.*same"):
        qs.propose(db, fields(mechanisms=["shadows"]), NOW)
    assert qs.revise(db, qid, {"mechanisms": ["sleep", "shadows"]}, NOW) == 2


def test_the_list_reading_two_questions_as_one_can_be_overruled(db):
    qs.propose(db, fields(intervention="day game after a night game"), NOW)
    other = {"intervention": "night game after a day game"}
    with pytest.raises(qs.QuestionError, match="already asked"):
        qs.propose(db, fields(**other), NOW)
    with pytest.raises(qs.QuestionError, match="already asked"):
        qs.propose(db, fields(**other, differs_in="population", read_against=on_file(db)), NOW)
    assert qs.propose(db, fields(**other, differs_in="exposure", read_against=on_file(db)), NOW)
