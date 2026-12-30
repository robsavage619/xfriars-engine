"""The challenger order: clause tests, one lead per story, nothing lost, off by default."""

from __future__ import annotations

from datetime import datetime

import duckdb
import pytest

from padres_analytics.board import add_leads, list_leads
from padres_analytics.detect.information import rank
from padres_analytics.detect.leads import Lead, by_subject_turns, in_order

CLUB = "career_conjunction|SDP|conj_hr_sb|{}|franchise_1969"


def _lead(subject: str, headline: str, interest: float, claim: str, kind: str = "engine") -> Lead:
    return Lead(subject, kind, headline, "", interest, claim)


REDUNDANT = _lead("Slugger", "the ONLY Padre with 200+ HR and 50+ SB", 1.0, CLUB.format(1))
ARBITRARY = _lead("Runner", "the ONLY Padre with 150+ HR and 150+ SB", 1.0, CLUB.format(2))
STEALS = _lead("Both", "the ONLY Padre with 100+ HR and 200+ SB", 0.9, CLUB.format(4))
LEADER = _lead("Slugger", "all-time home run leader", 0.95, "career_chase|SDP|career_hr|1")
OTHER = _lead("Arm", "started throwing a sinker", 0.5, "new_pitch|SDP|new_pitch|9")
POOL = [REDUNDANT, ARBITRARY, STEALS, LEADER, OTHER]


@pytest.fixture
def db(padres_db: duckdb.DuckDBPyConnection) -> duckdb.DuckDBPyConnection:
    padres_db.execute(
        "CREATE TABLE IF NOT EXISTS player_season_batting (player_id INTEGER, "
        "player_name VARCHAR, season INTEGER, team_id INTEGER, hr INTEGER, sb INTEGER, "
        "ingested_at TIMESTAMP)"
    )
    for pid, hr, sb in ((1, 224, 65), (2, 177, 162), (3, 154, 133), (4, 135, 319)):
        padres_db.execute(
            "INSERT INTO player_season_batting (player_id, player_name, season, team_id, hr, sb, "
            "ingested_at) VALUES (?, ?, 2026, 135, ?, ?, ?)",
            [pid, f"p{pid}", hr, sb, datetime(2026, 9, 28)],
        )
    return padres_db


def test_each_clause_is_dropped_and_each_line_loosened(db) -> None:
    why = {r.lead.headline: r.reasons for r in rank(db, POOL)}
    assert any(x.startswith("redundant: 200+ hr alone") for x in why[REDUNDANT.headline])
    assert why[ARBITRARY.headline] == [
        "arbitrary line: at 100+ hr and 150+ sb it is also p4",
        "arbitrary line: at 150+ hr and 100+ sb it is also p3",
    ]
    assert why[LEADER.headline] == why[OTHER.headline] == []


def test_either_half_can_be_the_empty_one(db) -> None:
    # Four men have 100+ HR and one has 200+ SB, so the steals carry this one alone.
    assert rank(db, [STEALS])[0].reasons == [
        "redundant: 200+ sb alone names the same 1; 100+ hr adds none"
    ]
    # 150+ HR and 100+ SB names two men that neither half names.
    pair = _lead("Runner", "one of 2 Padres with 150+ HR and 100+ SB", 0.9, CLUB.format(2))
    assert not any("redundant" in x for x in rank(db, [pair])[0].reasons)


def test_one_lead_per_story_and_nothing_is_lost(db) -> None:
    ranked = rank(db, POOL)
    assert [r.lead for r in ranked][:2] == [LEADER, OTHER]
    assert ranked[0].beneath == [REDUNDANT.headline]
    assert ranked[-1].lead == REDUNDANT
    assert sorted(r.lead.headline for r in ranked) == sorted(x.headline for x in POOL)


def test_the_challenger_is_off_until_asked_for(db, monkeypatch) -> None:
    monkeypatch.delenv("PADRES_RANKING", raising=False)
    assert in_order(db, POOL) == by_subject_turns(POOL)
    add_leads(db, POOL)
    before = {x["headline"]: x["lead_id"] for x in list_leads(db)}
    assert list_leads(db)[0]["interest"] == 100.0

    monkeypatch.setenv("PADRES_RANKING", "information")
    db.execute(
        "UPDATE board_leads SET status = 'dismissed' WHERE headline = ?", [ARBITRARY.headline]
    )
    add_leads(db, POOL)
    new = list_leads(db, "new")
    assert [x["headline"] for x in new] == [
        LEADER.headline,
        OTHER.headline,
        STEALS.headline,
        REDUNDANT.headline,
    ]
    # Same claims, same ids, and the dismissal holds.
    assert {x["headline"]: x["lead_id"] for x in list_leads(db)} == before
