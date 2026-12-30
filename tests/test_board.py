"""Tests for the board store (where generated cards + leads land)."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date
from typing import TYPE_CHECKING

import pytest

from padres_analytics.board import (
    add_card,
    add_leads,
    list_cards,
    list_leads,
    set_card_status,
    set_lead_status,
)
from padres_analytics.detect.angles import Stat, StoryAngle
from padres_analytics.detect.leads import Lead
from padres_analytics.review.gate import NotClearedError

from .conftest import clear_card

if TYPE_CHECKING:
    import duckdb


def _angle(subject="Manny Machado", title="BETTER THAN THE LINE") -> StoryAngle:
    return StoryAngle(
        key="player_luck",
        subject=subject,
        title=title,
        headline="h",
        thesis="t",
        direction="up",
        effect=1,
        reliability=0.5,
        interest=10,
        confidence="moderate",
        as_of=date(2026, 6, 20),
        rank_note="OPS 216 pts below his .825 career",
        stats=[Stat("p_owed", 43, "pts", "owed", 296)],
    )


def test_add_and_list_card(padres_db: duckdb.DuckDBPyConnection) -> None:
    add_card(padres_db, _angle(), "/tmp/x.png", kind="season_story", reconciled=True)
    cards = list_cards(padres_db)
    assert len(cards) == 1
    c = cards[0]
    assert c["kind"] == "season_story" and c["subject"] == "Manny Machado"
    assert c["reconciled"] is True and c["status"] == "new"
    assert c["rank_note"].startswith("OPS 216")
    assert c["caption"] == "h"  # defaults to headline


def test_card_is_idempotent_on_identity(padres_db: duckdb.DuckDBPyConnection) -> None:
    add_card(padres_db, _angle(), "/tmp/a.png", kind="season_story", reconciled=True)
    add_card(padres_db, _angle(), "/tmp/b.png", kind="season_story", reconciled=True)
    cards = list_cards(padres_db)
    assert len(cards) == 1 and cards[0]["image_path"] == "/tmp/b.png"  # refreshed


def test_card_status_flip(padres_db: duckdb.DuckDBPyConnection) -> None:
    add_card(padres_db, _angle(), "/tmp/x.png", kind="season_story", reconciled=True)
    cid = list_cards(padres_db)[0]["card_id"]
    clear_card(padres_db, cid)
    assert set_card_status(padres_db, cid, "queued")
    assert list_cards(padres_db, status="queued")[0]["card_id"] == cid
    assert not set_card_status(padres_db, cid, "bogus")


def test_leads_refresh_keeps_dismissed(padres_db: duckdb.DuckDBPyConnection) -> None:
    leads = [
        Lead("Machado", "down_year", "Machado: .609 OPS, 216 below career", "dig in", 0.64),
        Lead("Tatis", "luck", "Tatis: -37 pts vs expected", "dig in", 0.21),
    ]
    add_leads(padres_db, leads)
    assert len(list_leads(padres_db)) == 2
    # ranked by interest desc
    assert list_leads(padres_db)[0]["subject"] == "Machado"
    # dismiss Tatis, re-scout -> Tatis stays gone, Machado refreshes
    tatis_id = next(x["lead_id"] for x in list_leads(padres_db) if x["subject"] == "Tatis")
    assert set_lead_status(padres_db, tatis_id, "dismissed")
    add_leads(padres_db, leads)
    subjects = {x["subject"] for x in list_leads(padres_db, status="new")}
    assert "Machado" in subjects and "Tatis" not in subjects


def test_dismissed_lead_stays_dismissed_when_its_numbers_move(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """A dismissal is about the story, not the wording of today's headline."""
    add_leads(padres_db, [Lead("Machado", "down_year", "Machado: .609 OPS", "dig in", 0.64)])
    lead_id = list_leads(padres_db)[0]["lead_id"]
    assert set_lead_status(padres_db, lead_id, "dismissed")

    add_leads(padres_db, [Lead("Machado", "down_year", "Machado: .611 OPS", "dig in", 0.63)])
    assert list_leads(padres_db, status="new") == []


def test_exploring_lead_survives_a_refresh(padres_db: duckdb.DuckDBPyConnection) -> None:
    """A lead someone is working must not be wiped or reset by the next scout."""
    add_leads(padres_db, [Lead("Tatis", "luck", "Tatis: -37 pts", "dig in", 0.21)])
    lead_id = list_leads(padres_db)[0]["lead_id"]
    assert set_lead_status(padres_db, lead_id, "exploring")

    add_leads(padres_db, [Lead("Tatis", "luck", "Tatis: -39 pts", "dig in", 0.22)])
    add_leads(padres_db, [])
    rows = list_leads(padres_db)
    assert [(r["subject"], r["status"]) for r in rows] == [("Tatis", "exploring")]


def test_scout_and_candidate_writers_do_not_overwrite_each_other(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """Two writers share the lane; each refresh replaces only its own leads."""
    scout_lead = Lead("Merrill", "mover", "Merrill: xwOBA percentile 87 to 28", "dig", 0.45)
    engine_lead = Lead("Tatis Jr.", "career_chase", "Tatis is 2 SB from 150", "pad render x", 0.9)

    add_leads(padres_db, [scout_lead])
    add_leads(padres_db, [engine_lead], lane="candidates")
    assert {r["subject"] for r in list_leads(padres_db)} == {"Merrill", "Tatis Jr."}

    add_leads(padres_db, [scout_lead])
    assert {r["subject"] for r in list_leads(padres_db)} == {"Merrill", "Tatis Jr."}


def test_a_story_card_cannot_queue_without_a_full_panel(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    cid = add_card(padres_db, _angle(), "/tmp/x.png", kind="season_story", reconciled=True)
    with pytest.raises(NotClearedError, match="no referee adjudication"):
        set_card_status(padres_db, cid, "queued")
    assert set_card_status(padres_db, cid, "dismissed")

    clear_card(padres_db, cid)
    padres_db.execute("UPDATE board_cards SET caption = 'new words' WHERE card_id = ?", [cid])
    with pytest.raises(NotClearedError, match="stale"):
        set_card_status(padres_db, cid, "queued")


def test_a_card_keeps_what_its_test_supports(padres_db: duckdb.DuckDBPyConnection) -> None:
    """The claim check reads this list; without it a real change is refused as untested."""
    angle = replace(_angle(), supports=["change"])
    cid = add_card(padres_db, angle, "/tmp/x.png", kind="season_story", reconciled=True)
    row = padres_db.execute("SELECT * FROM board_cards WHERE card_id = ?", [cid])
    stored = dict(zip([d[0] for d in row.description], row.fetchone() or (), strict=True))
    review = next(json.loads(v) for v in stored.values() if str(v).startswith('{"as_of"'))
    assert review["facts"]["supports"] == ["change"]


def test_a_card_without_stored_facts_cannot_queue(padres_db: duckdb.DuckDBPyConnection) -> None:
    cid = add_card(padres_db, _angle(), "/tmp/x.png", kind="season_story", reconciled=True)
    padres_db.execute("UPDATE board_cards SET review_json = NULL WHERE card_id = ?", [cid])
    with pytest.raises(NotClearedError, match="Render it again"):
        set_card_status(padres_db, cid, "queued")


def test_a_box_score_card_queues_without_a_panel(padres_db: duckdb.DuckDBPyConnection) -> None:
    cid = add_card(padres_db, _angle(), "/tmp/x.png", kind="game_card", reconciled=True)
    assert set_card_status(padres_db, cid, "queued")


def test_a_story_card_expires_when_the_games_move_on(padres_db: duckdb.DuckDBPyConnection) -> None:
    """A July card judged on June games cannot be queued in July, cleared panel or not."""
    from datetime import timedelta

    from padres_analytics.board import _require_current_data
    from padres_analytics.review.gate import NotClearedError

    def game(pk: int, day: date) -> None:
        padres_db.execute(
            "INSERT INTO game_box (game_pk, game_date, home_team_id, away_team_id, home_score, "
            "away_score) VALUES (?, ?, 135, 137, 3, 2)",
            [pk, day],
        )

    drawn = date(_angle().as_of.year, 6, 19)
    game(1, drawn)
    cid = add_card(padres_db, _angle(), "/tmp/x.png", kind="season_story", reconciled=True)
    _require_current_data(padres_db, cid)
    game(2, drawn + timedelta(days=3))
    _require_current_data(padres_db, cid)  # a few days on is still this card
    game(3, drawn + timedelta(days=28))
    with pytest.raises(NotClearedError, match=r"games through .*06-19.*Render it again"):
        _require_current_data(padres_db, cid)


def test_a_card_whose_text_its_stats_do_not_back_is_refused(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    angle = replace(_angle(), headline="He is owed 47 points.")
    with pytest.raises(ValueError, match="47"):
        add_card(padres_db, angle, "/tmp/x.png", kind="season_story", reconciled=True)
    with pytest.raises(ValueError, match="47"):
        add_card(padres_db, _angle(), "/x", kind="live_moment", reconciled=False, caption="47 pts")
    for word in ("title", "thesis", "subject"):
        angle = replace(_angle(), **{word: "He is owed 47 points."})
        with pytest.raises(ValueError, match="47"):
            add_card(padres_db, angle, "/x", kind="season_story", reconciled=True, caption="Owed.")
    assert list_cards(padres_db) == []
    angle = replace(_angle(), headline="He is owed 43 points.")
    assert add_card(padres_db, angle, "/tmp/x.png", kind="season_story", reconciled=True)


def test_a_dismissed_claim_leaves_the_players_other_claims_alone(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    hr = Lead("Machado", "engine", "Machado has 224 HR", "dig", 0.95, "gems|hr")
    swing = Lead("Machado", "engine", "Machado: swing gap", "dig", 0.60, "scan|swing")
    add_leads(padres_db, [hr, swing])
    assert len(list_leads(padres_db)) == 2
    hr_id = next(x["lead_id"] for x in list_leads(padres_db) if "HR" in x["headline"])
    set_lead_status(padres_db, hr_id, "dismissed")

    moved = Lead("Machado", "engine", "Machado has 225 HR", "dig", 0.97, "gems|hr")
    add_leads(padres_db, [moved, swing])
    assert [x["headline"] for x in list_leads(padres_db, status="new")] == ["Machado: swing gap"]


def test_a_legacy_dismissal_quiets_only_the_claim_it_was_about(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """Rows written before claims had keys are identified by subject and kind alone."""
    from padres_analytics.board import _id

    padres_db.execute(
        "INSERT INTO board_leads (lead_id, subject, kind, headline, status) VALUES (?,?,?,?,?)",
        [_id("Machado", "engine"), "Machado", "engine", "Machado has 224 HR", "dismissed"],
    )
    n = add_leads(
        padres_db,
        [
            Lead("Machado", "engine", "Machado has 225 HR", "dig", 0.97, "gems|hr"),
            Lead("Machado", "engine", "Machado: swing gap", "dig", 0.60, "scan|swing"),
        ],
    )
    assert n == 1
    assert [x["headline"] for x in list_leads(padres_db, status="new")] == ["Machado: swing gap"]


def test_a_dismissal_keyed_on_the_headline_survives_new_figures(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """The oldest rows are identified by subject and headline."""
    from padres_analytics.board import _id

    old = "Campusano: 0.949 OPS, 286 pts above his 0.663 career"
    padres_db.execute(
        "INSERT INTO board_leads (lead_id, subject, kind, headline, status) VALUES (?,?,?,?,?)",
        [_id("Campusano", old), "Campusano", "up_year", old, "dismissed"],
    )
    moved = "Campusano: 0.796 OPS, 130 pts above his 0.666 career"
    assert add_leads(padres_db, [Lead("Campusano", "up_year", moved, "dig", 0.7)]) == 0


def test_the_board_shows_each_player_once_before_any_second_claim(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    leads = [
        Lead("Tatis", "engine", f"claim {i}", "dig", 0.9 - i / 100, f"d|{i}") for i in range(5)
    ]
    leads.append(Lead("Fermin", "down_year", "Fermin: .589 OPS", "dig", 0.3))
    n = add_leads(padres_db, leads + leads[:1])
    rows = list_leads(padres_db)
    assert n == len(rows) == 4  # three claims per player at most, duplicates counted once
    assert [r["subject"] for r in rows] == ["Tatis", "Fermin", "Tatis", "Tatis"]


def test_a_failed_refresh_keeps_the_last_good_leads(padres_db: duckdb.DuckDBPyConnection) -> None:
    good = [Lead("Machado", "down_year", "Machado: .609 OPS", "dig in", 0.64)]
    add_leads(padres_db, good)
    add_leads(padres_db, good)  # the same key is deleted and written again in one transaction
    broken = replace(good[0], interest=None)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        add_leads(padres_db, [replace(good[0], subject="Tatis"), broken])
    assert [x["subject"] for x in list_leads(padres_db)] == ["Machado"]
