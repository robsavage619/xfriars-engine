"""The claim check: true digits in a false sentence must fail, true sentences must not."""

from __future__ import annotations

import json
from typing import Any

import pytest

from padres_analytics.tweets.claims import (
    CONTRADICTED,
    SUPPORTED,
    UNLICENSED,
    UNVERIFIED,
    check_claims,
    refusals,
)
from padres_analytics.tweets.verify import digit_audit


def _hr(**extra: Any) -> dict[str, Any]:
    return {
        "kind": "dataset",
        "title": "PADRES ALL-TIME HR",
        "subtitle": "Franchise career home runs, 1969-2026",
        "as_of": "2026-12-11",
        "columns": [{"key": "player", "label": "Player"}, {"key": "hr", "label": "HR"}],
        "rows": [["Manny Machado", 224], ["Fernando Tatis Jr.", 177], ["Nate Colbert", 163]],
        "population_label": "Padres franchise, 1969-2026",
        "headline": "Manny Machado is the Padres' all-time home run leader (224 HR), 47 ahead",
        "claim_scope": "franchise_1969",
        "facts": {
            "player_name": "Manny Machado",
            "career_total": 224,
            "franchise_rank": 1,
            **extra,
        },
    }


def _club(**extra: Any) -> dict[str, Any]:
    return {
        "kind": "dataset",
        "title": "TEST KATSURA",
        "as_of": "2025-10-01",
        "columns": [{"key": "metric", "label": "Metric"}, {"key": "pct", "label": "Percentile"}],
        "rows": [["xSLG", 97.0], ["Chase %", 93.0]],
        "population_label": "400 qualified MLB hitters, 2025",
        "headline": "Test Katsura is one of 2 players out of 400 qualified in the top 10% in both "
        "xSLG and Chase % (2025)",
        "claim_scope": "2025",
        "facts": {"player_name": "Test Katsura", "players_meeting_all": 2, "season": 2025, **extra},
    }


def _split(**extra: Any) -> dict[str, Any]:
    return {
        "kind": "dataset",
        "title": "PADRES CHASE RATE",
        "as_of": "2026-09-28",
        "columns": [
            {"key": "period", "label": "Period"},
            {"key": "rate", "label": "Chase rate %"},
        ],
        "rows": [["before June 24", 29.1], ["after June 24", 27.8]],
        "population_label": "Padres hitters, 2026",
        "headline": "Padres hitters chased 29.1% before June 24 and 27.8% after, a 1.3-point drop",
        "claim_scope": "2026",
        "facts": {"season": 2026, "delta": -1.3, **extra},
    }


def _home() -> dict[str, Any]:
    return {
        "columns": [
            {"key": "split", "label": "Split"},
            {"key": "obp", "label": "OBP", "higher_is_better": True},
        ],
        "rows": [["at home", 0.341], ["on the road", 0.318]],
        "headline": "Test Katsura has a .341 OBP at home and .318 on the road",
        "claim_scope": "2026",
        "facts": {"season": 2026, "player_name": "Test Katsura", "gap": 0.023},
    }


def _ranks() -> dict[str, Any]:
    return {
        "columns": [{"key": "metric", "label": "Metric"}, {"key": "percentile", "label": "Pctl"}],
        "rows": [["xwOBA", 59.0], ["Exit Velo", 35.0], ["Barrel %", 45.0]],
        "headline": "Test Katsura is in the 59th percentile in xwOBA, avg percentile 45",
        "claim_scope": "2026",
        "facts": {"season": 2026, "player_name": "Test Katsura"},
    }


def _months() -> dict[str, Any]:
    return {
        "columns": [{"key": "month"}, {"key": "avg", "label": "AVG"}, {"key": "pa", "label": "PA"}],
        "rows": [["April", 0.281, 112], ["May", 0.344, 121], ["June", 0.302, 108]],
        "headline": "Test Katsura hit .344 in May, his best month of 2026",
        "claim_scope": "2026",
        "facts": {"season": 2026, "player_name": "Test Katsura"},
    }


def _turn() -> dict[str, Any]:
    return {
        "columns": [{"key": "stat"}, {"key": "before"}, {"key": "after"}],
        "rows": [["ERA", 4.61, 2.88], ["Walk rate %", 9.9, 8.4]],
        "headline": "Test Katsura's ERA went from 4.61 to 2.88 after July 4",
        "claim_scope": "2026",
        "facts": {"season": 2026, "player_name": "Test Katsura"},
    }


def _chase() -> dict[str, Any]:
    return {
        "headline": "Test Katsura is 3 HR from 250 career home runs as a Padre",
        "claim_scope": "franchise_1969",
        "facts": {"player_name": "Test Katsura", "career_total": 247, "milestone": 250, "gap": 3},
    }


def _west() -> dict[str, Any]:
    return {
        "columns": [{"key": "team", "label": "Team"}, {"key": "wins", "label": "W"}, "record"],
        "rows": [["LAD", 93, "93-69"], ["SD", 90, "90-72"], ["SF", 80, "80-82"]],
        "headline": "The Padres finished 90-72, second in the NL West",
        "claim_scope": "2026",
        "facts": {"season": 2026},
    }


@pytest.mark.parametrize(
    ("facts", "text"),
    [
        (_hr(), "Manny Machado is the Padres' all-time home run leader at 224."),
        (_hr(), "Fernando Tatis Jr. is next at 177, 47 back, with Nate Colbert behind them."),
        (_hr(), "Nate Colbert has 163. Machado has 224."),
        (_club(), "Test Katsura is one of 2 players in the top 10% in xSLG and Chase % in 2025."),
        (_split(), "Padres hitters chased 29.1% before June 24 and 27.8% after."),
        (_split(), "Padres hitters were down 1.3 points after June 24."),
        (_split(), "Padres hitters swung at 27.8% after June 24, down from 29.1%."),
        (_hr(), "Manny Machado leads the Padres with 224 homers, and ranks 1st."),
        (_hr(losses=50, wins=48), "The Padres have lost 50 and won 48."),
        (_split(share_change=-0.052), "Padres hitters were down 5.2 points."),
        (_home(), "Test Katsura is better at home than on the road."),
        (_home(), "Away from home, Test Katsura has a .318 OBP."),
        (_home(), "Test Katsura reaches base at a .341 clip at home."),
        (_home(), "Test Katsura's OBP is .023 higher at home."),
        (_west(), "The Padres are behind the Dodgers."),
        (_west(), "The Padres have won 90 games."),
        (_west(), "The Giants went 80-82."),
        (_ranks(), "Test Katsura is in the 59th percentile in xwOBA, avg percentile 45."),
        (_months(), "Test Katsura hit .281 in April and .302 in June."),
        (_turn(), "The walk rate went from 9.9% to 8.4%."),
        (_chase(), "Test Katsura has 247 career home runs."),
    ],
)
def test_true_sentences_are_supported(facts: dict[str, Any], text: str) -> None:
    claims = check_claims(text, facts)
    assert [c.status for c in claims] == [SUPPORTED] * len(claims), claims
    assert digit_audit(text, facts) == []


@pytest.mark.parametrize(
    ("facts", "text", "status"),
    [
        # Right number, wrong player, known or never mentioned.
        (_hr(), "Fernando Tatis Jr. has 224 home runs as a Padre.", CONTRADICTED),
        (_hr(), "Xander Bogaerts has 224 home runs as a Padre.", CONTRADICTED),
        (_hr(), "Fernando Tatis Jr. is the Padres' all-time home run leader.", CONTRADICTED),
        # Right number, wrong period, unit, sign or direction.
        (_split(), "Padres hitters chased 27.8% before June 24.", CONTRADICTED),
        (_split(), "That is a 1.3% drop after June 24.", CONTRADICTED),
        (_split(), "Padres hitters were up 1.3 points after June 24.", CONTRADICTED),
        (_split(share_change=-0.052), "Padres hitters were up 5.2 points.", CONTRADICTED),
        (_split(), "Padres hitters swung at 27.8% after June 24, up from 29.1%.", CONTRADICTED),
        (_split(), "Chase rate was up from 29.1% to 27.8%.", CONTRADICTED),
        (_club(), "Test Katsura is one of 2 players out of 97 in the top 10%.", CONTRADICTED),
        # The day the facts were pulled is not the season they describe.
        (
            {**_club(), "as_of": "2026-07-19"},
            "In 2026, Test Katsura was in the top 10% in xSLG.",
            UNLICENSED,
        ),
        # Wider than the data.
        (_club(), "Nobody in baseball history has done what Test Katsura is doing.", UNLICENSED),
        (_club(), "There has never been a hitter like Test Katsura.", UNLICENSED),
        (_hr(), "Machado's 224 is the most in MLB history.", UNLICENSED),
        # Evidence the facts do not carry.
        (_club(), "The new hitting coach changed everything for Test Katsura.", UNLICENSED),
        (_club(), "Test Katsura has fallen out of the top 10% in xSLG.", UNLICENSED),
        (_club(), "Three straight years in the top 10% for Test Katsura.", UNLICENSED),
        (_split(), "Padres hitters chased about as often after June 24.", UNLICENSED),
        (_split(), "The Padres scout better than the clubs they trade with.", UNLICENSED),
    ],
)
def test_true_digits_in_a_false_sentence_are_refused(
    facts: dict[str, Any], text: str, status: str
) -> None:
    assert [c.status for c in check_claims(text, facts)] == [status]
    assert refusals(check_claims(text, facts))


@pytest.mark.parametrize(
    ("facts", "text", "refused"),
    [
        # No rule objects to these, and that is not evidence for them.
        (_home(), "Test Katsura is worse at home than on the road.", True),
        (_home(), "Test Katsura is better at home than anyone.", False),
        (_home(), "Test Katsura is much better at home than on the road.", False),
        (_home(), "Test Katsura has been better at home every year.", False),
        (_home(), "Test Katsura has not been better at home than on the road.", False),
        (_home(), "Test Katsura homers more at home than on the road.", False),
        (_home(), "Test Katsura has a .341 OBP.", False),
        (_home(), "The Padres have a .341 OBP at home.", False),
        (_split(), "Chase rate fell 1.3% after June 24.", True),
        (_west(), "The Padres are ahead of the Dodgers.", True),
        (_west(), "The Padres have the second-best record in baseball.", False),
        (_ranks(), "Test Katsura is in the 59th percentile in Exit Velo.", True),
        # A word on the card belongs to one number, not to every number.
        (_months(), "Test Katsura hit .344 in June.", True),
        (_months(), "Test Katsura hit .344 since May.", False),
        (_months(), "Test Katsura hit .344 in 2026.", False),
        (_months(), "Test Katsura had 121 hits in May.", False),
        (_months(), "June was the best month for Test Katsura.", False),
        (_months(), "Test Katsura has added 121 plate appearances a week.", False),
        (_turn(), "Test Katsura had a 2.88 ERA before July 4.", True),
        (_turn(), "Test Katsura has a 2.88 ERA in 2026.", False),
        (_turn(), "The walk rate went from 8.4% to 9.9%.", True),
        (_chase(), "Test Katsura has 250 career homers.", False),
        (_chase(), "Test Katsura hit 247 homers this season.", False),
        # A denial is true when its content is false, so it is neither shown nor refused.
        (_home(), "Test Katsura does not have a .341 OBP on the road.", False),
    ],
)
def test_a_sentence_no_check_shows_is_never_supported(
    facts: dict[str, Any], text: str, refused: bool
) -> None:
    claims = check_claims(text, facts)
    assert claims[0].status != SUPPORTED, claims
    assert bool(refusals(claims)) is refused, claims


@pytest.mark.parametrize(
    ("license_", "text"),
    [
        ("cause", "Padres hitters chased less because of the new hitting staff."),
        ("change", "Padres hitters have improved: 29.1% before June 24, 27.8% after."),
        ("no_difference", "Padres hitters chased about as often after June 24."),
    ],
)
def test_the_missing_evidence_restores_the_claim(license_: str, text: str) -> None:
    """The refusal is about evidence, not vocabulary: supply the test and the sentence runs."""
    assert refusals(check_claims(text, _split()))
    assert not refusals(check_claims(text, _split(supports=[license_])))
    other = "cannot_tell"
    assert refusals(check_claims(text, _split(supports=[other])))


def test_the_engine_headline_is_not_its_own_evidence() -> None:
    facts = {**_club(), "headline": "Test Katsura has flipped a switch"}
    assert refusals(check_claims("Test Katsura has flipped a switch.", facts))


def test_prose_nothing_can_check_is_named_not_passed() -> None:
    claims = check_claims("Machado plays every night with a sore elbow.", _hr())
    assert [c.status for c in claims] == [UNVERIFIED]
    assert "elbow" in claims[0].reason and not refusals(claims)


def test_a_question_asserts_nothing_unless_it_presupposes_a_cause() -> None:
    assert check_claims("Who catches him first?", _hr()) == []
    assert [c.status for c in check_claims("Is this because of the new coach?", _hr())] == [
        UNVERIFIED
    ]


_GAME = {
    "result": "L",
    "padres_runs": 2,
    "opponent_runs": 8,
    "opponent": {"name": "Tigers", "abbrev": "DET"},
    "record_after": {"w": 0, "l": 1, "game_number": 1},
    "decisions": {"W": {"name": "Tarik Skubal"}, "L": {"name": "Nick Pivetta"}, "S": None},
}


@pytest.mark.parametrize(
    "text",
    [
        "The Tigers beat the Padres 8-2.",
        "Padres fell to the Tigers 8-2.",
        "Nick Pivetta took the loss, and San Diego is 0-1 after game 1.",
        "Tarik Skubal got the win as the Tigers beat the Padres 8-2.",
        "The Padres won three of four before this.",
    ],
)
def test_a_true_game_result_is_not_refused(text: str) -> None:
    assert refusals(check_claims(text, _GAME)) == []


@pytest.mark.parametrize(
    "text",
    [
        "The Padres beat the Tigers 8-2.",
        "The Tigers fell to the Padres 8-2.",
        "The Tigers beat the Padres 2-8.",
        "San Diego is 1-0 after game 1.",
        "Nick Pivetta got the win.",
        "Tarik Skubal took the loss.",
    ],
)
def test_a_reversed_game_result_is_refused(text: str) -> None:
    assert refusals(check_claims(text, _GAME))


def test_a_start_card_decision_is_checked_without_a_name() -> None:
    facts = {"pitcher_name": "Walker Buehler", "line": {"decision": "W", "h": 4}}
    assert not refusals(check_claims("He got the win.", facts))
    assert refusals(check_claims("He took the loss.", facts))


_SEASONS = {
    "columns": [{"key": "season"}, {"key": "k_rate"}],
    "rows": [["2025", 0.233], ["2026", 0.181]],
    "framing": "Jackson Merrill's strikeout rate fell from 23.3% in 2025 to 18.1% in 2026",
    "facts": {"player_name": "Jackson Merrill", "k_rate_2025": 0.233, "k_rate_2026": 0.181},
}
_ZONE = {
    "columns": [{"key": "split"}, {"key": "value", "label": "Swing Rate"}],
    "rows": [["out of the zone", 31.4], ["in the zone", 56.1]],
    "framing": "Gavin Sheets: 31.4% out of the zone, 56.1% in the zone",
    "facts": {"player_name": "Gavin Sheets", "a_value": 31.4, "b_value": 56.1},
}
_STEALS = {
    "columns": [{"key": "player"}, {"key": "sb"}],
    "rows": [
        ["Bobby Witt Jr. (KC)", 26],
        ["Oneil Cruz (PIT)", 21],
        ["Fernando Tatis Jr. (SD)", 17],
    ],
    "population_label": "MLB SB leaders, 2026",
    "headline": "Fernando Tatis Jr. ranks 3rd in MLB SB (17) in 2026",
    "claim_scope": "since_2010",
    "facts": {"season": 2026, "padre_name": "Fernando Tatis Jr.", "padre_rank": 3},
}


@pytest.mark.parametrize(
    ("facts", "text", "status"),
    [
        (_SEASONS, "Jackson Merrill struck out 23.3% of the time in 2025 and 18.1% in 2026.", ""),
        (
            _SEASONS,
            "Jackson Merrill struck out 18.1% of the time in 2025 and 23.3% in 2026.",
            CONTRADICTED,
        ),
        (_SEASONS, "Jackson Merrill struck out 18.1% of the time, down from 23.3%.", ""),
        (
            _SEASONS,
            "Jackson Merrill struck out 23.3% of the time this year, up from 18.1%.",
            CONTRADICTED,
        ),
        (_ZONE, "Gavin Sheets swung at 31.4% of pitches out of the zone.", ""),
        (_ZONE, "Gavin Sheets swung at 56.1% in the zone and 31.4% outside it.", ""),
        (_ZONE, "Gavin Sheets swung at 56.1% of pitches out of the zone.", CONTRADICTED),
        (_STEALS, "Fernando Tatis Jr. ranks 3rd in MLB with 17 steals.", ""),
        (_STEALS, "Fernando Tatis Jr. ranks 3rd on the Padres with 17 steals.", UNLICENSED),
        (_STEALS, "Fernando Tatis Jr. ranks 3rd in career stolen bases with 17.", UNLICENSED),
        (_STEALS, "Oneil Cruz has 21 steals, third in the majors.", CONTRADICTED),
        (_STEALS, "Witt and Cruz are first and second in MLB steals.", ""),
        (_STEALS, "Cruz and Witt are first and second in MLB steals.", CONTRADICTED),
        (_STEALS, "Oneil Cruz has more steals than Bobby Witt Jr.", CONTRADICTED),
        (_STEALS, "Oneil Cruz has more steals than Fernando Tatis Jr.", ""),
        ({"facts": {"wins": 48, "losses": 50}}, "A winning record at 48-50.", CONTRADICTED),
    ],
)
def test_seasons_places_and_comparisons_are_checked(
    facts: dict[str, object], text: str, status: str
) -> None:
    (claim,) = check_claims(text, facts)
    assert claim.status == status or (not status and not refusals([claim])), claim


def _home_road(**extra: Any) -> dict[str, Any]:
    return {
        "kind": "dataset",
        "title": "MANNY MACHADO",
        "subtitle": "2026, swing rate at home against on the road",
        "as_of": "2026-09-28",
        "columns": [
            {"key": "split", "label": "Split"},
            {"key": "value", "label": "Swing Rate", "unit": "%"},
            {"key": "n", "label": "Pitches"},
        ],
        "rows": [["at home", 31.4, 614], ["on the road", 56.1, 567]],
        "population_label": "Manny Machado, 2026",
        "headline": "Manny Machado's swing rate is 31.4% at home against 56.1% on the road",
        "claim_scope": "2026",
        "facts": {"player_name": "Manny Machado", "season": 2026, **extra},
    }


@pytest.mark.parametrize(
    ("text", "status"),
    [
        ("On the road, Manny Machado swings 31.4% of the time.", CONTRADICTED),
        ("Away from Petco, Manny Machado swings 31.4% of the time.", CONTRADICTED),
        ("Manny Machado swings 56.1% of the time in home games.", CONTRADICTED),
        ("At home Machado swings 56.1% of the time, against 31.4% on the road.", CONTRADICTED),
        ("Manny Machado's swing rate is 31.4%.", UNVERIFIED),  # true only at home
        ("Manny Machado's swing rate is 31.4% against lefties.", UNVERIFIED),
        ("On the road, Manny Machado swings 56.1% of the time.", SUPPORTED),
        ("Manny Machado swings 31.4% of the time at home and 56.1% away from it.", SUPPORTED),
        ("At home, Machado swings 31.4% of the time. It is 56.1% on the road.", SUPPORTED),
    ],
)
def test_a_split_rate_answers_only_to_its_own_split(text: str, status: str) -> None:
    """The number and the player can both be right and the place wrong (A5-04)."""
    assert check_claims(text, _home_road())[0].status == status


def test_the_zone_split_survives_being_pointed_at() -> None:
    facts = _home_road()
    raw = json.dumps(facts).replace("at home", "out of the zone")
    facts = json.loads(raw.replace("on the road", "in the zone"))
    text = "Machado swings at 56.1% of pitches in the zone and 31.4% out of it."
    assert not refusals(check_claims(text, facts))
    swapped = "Machado swings at 31.4% of pitches in the zone and 56.1% out of it."
    assert refusals(check_claims(swapped, facts))


def test_a_date_and_a_gap_between_sides_belong_to_no_side() -> None:
    facts = {
        "entity": "Manny Machado",
        "headline": "Manny Machado swings at 56.1% of pitches in the zone and 31.4% out of the zone"
        " since June 24",
        "gap_note": "a 24.7-point gap in the zone",
    }
    for text in (
        "Since June 24, Manny Machado swings at 31.4% of pitches out of the zone.",
        "Manny Machado swings at 31.4% of pitches out of the zone, a 24.7-point gap.",
    ):
        assert not refusals(check_claims(text, facts))
        assert all("kept only" not in c.reason for c in check_claims(text, facts))


@pytest.mark.parametrize(
    ("text", "ok"),
    [
        ("Manny Machado has two hundred twenty-four homers.", True),
        ("Nate Colbert has one hundred sixty-three.", True),
        ("Manny Machado has forty homers.", False),
        ("Nate Colbert has 163% more.", False),
        ("Nate Colbert is top 2 in franchise history with 163.", False),
        ("Nate Colbert is top 3 in franchise history with 163.", True),
    ],
)
def test_spelled_counts_percent_signs_and_top_places_are_read(text: str, ok: bool) -> None:
    assert (not refusals(check_claims(text, _hr()))) == ok
