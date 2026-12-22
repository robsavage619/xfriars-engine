"""Tests for the digit audit and Path B verification gate."""

from __future__ import annotations

import duckdb
import pytest

from padres_analytics.tweets.verify import (
    VerificationError,
    digit_audit,
    verify_path_b,
)

# ── digit_audit ───────────────────────────────────────────────────────────────


def test_digit_audit_passes_when_all_numbers_in_facts() -> None:
    facts = {"wins": 8, "losses": 3, "total_games": 11}
    offenders = digit_audit("Padres are 8-3 in 11 games on this date.", facts)
    assert offenders == []


def test_digit_audit_catches_invented_number() -> None:
    facts = {"wins": 8, "losses": 3}
    # "42" is not in facts
    offenders = digit_audit("Padres have 42 wins.", facts)
    assert "42" in offenders


def test_digit_audit_leading_zero_normalization() -> None:
    """'.394' and '0.394' should match each other in facts."""
    facts = {"avg": ".394", "year": 1994}
    offenders = digit_audit("Gwynn hit .394 in 1994.", facts)
    assert offenders == []


def test_digit_audit_year_must_be_in_facts() -> None:
    """Years in the caption must appear in facts_json."""
    facts = {"wins": 8, "losses": 3, "year": 1998}
    offenders = digit_audit("The 1998 Padres won 8 games on this date.", facts)
    assert offenders == []


def test_digit_audit_rejects_year_not_in_facts() -> None:
    facts = {"wins": 8}
    offenders = digit_audit("The 2005 Padres won 8 games.", facts)
    assert "2005" in offenders


# ── verify_path_b ─────────────────────────────────────────────────────────────


def test_path_b_passes_valid_facts(padres_db: duckdb.DuckDBPyConnection) -> None:
    facts = {
        "kind": "table",
        "title": "Test",
        "as_of": "2024-06-09",
        "columns": ["Year", "Opp", "Score"],
        "rows": [["2023", "MIL", "5-3"]],
        "wins": 1,
        "losses": 0,
        "total_games": 1,
        "source": "test",
        "headline": "test",
        "claim_scope": "since_1990",
    }
    prov = [{"source_table": "hist.game_logs", "sql": "SELECT 1", "as_of": "2024-06-09"}]
    result = verify_path_b(padres_db, "cid_test", facts, prov)
    assert result["passed"] is True
    assert result["path"] == "B"
    assert result["single_source"] is True


def test_path_b_fails_on_wins_plus_losses_exceeds_total(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    facts = {"wins": 5, "losses": 5, "total_games": 8}
    prov = [{"source_table": "hist.game_logs", "sql": "SELECT 1", "as_of": "2024-06-09"}]
    with pytest.raises(VerificationError, match="wins"):
        verify_path_b(padres_db, "cid_bad", facts, prov)


def test_path_b_fails_on_missing_provenance_field(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    facts = {"wins": 1, "losses": 0, "total_games": 1}
    prov = [{"source_table": "hist.game_logs", "sql": "SELECT 1"}]  # missing as_of
    with pytest.raises(VerificationError, match="as_of"):
        verify_path_b(padres_db, "cid_prov", facts, prov)


def test_path_b_fails_on_too_many_rows(padres_db: duckdb.DuckDBPyConnection) -> None:
    facts = {"rows": [["x"] * 3] * 11}  # 11 rows — exceeds max of 10
    prov = [{"source_table": "hist.game_logs", "sql": "SELECT 1", "as_of": "2024-06-09"}]
    with pytest.raises(VerificationError, match="10"):
        verify_path_b(padres_db, "cid_rows", facts, prov)


# The SB leaderboard shape: rank in facts, season totals in the table rows.
_SB_LEADERS = {
    "kind": "dataset",
    "columns": [{"key": "player", "label": "Player"}, {"key": "value", "label": "SB"}],
    "rows": [["Chandler Simpson", 31], ["Fernando Tatis Jr.", 17]],
    "headline": "Fernando Tatis Jr. ranks #7 in MLB SB (17) in 2026",
    "facts": {"season": 2026, "padre_rank": 7, "padre_value_raw": "17"},
}


def test_digit_audit_fails_a_rank_stated_as_a_total() -> None:
    assert digit_audit("Tatis has 7 steals in 2026.", _SB_LEADERS) == [
        "7 (stated as sb, facts hold it as ['rank'])"
    ]


def test_digit_audit_passes_each_number_on_its_own_claim() -> None:
    text = "Tatis has 17 steals in 2026, ranked 7th in MLB."
    assert digit_audit(text, _SB_LEADERS) == []


def test_digit_audit_fails_a_total_stated_as_a_rank() -> None:
    assert digit_audit("Tatis ranks 17th with 7 steals.", _SB_LEADERS) != []


def test_digit_audit_checks_ordinals_exist() -> None:
    assert digit_audit("Tatis ranks 4th in MLB.", _SB_LEADERS) == ["4"]


def test_digit_audit_ignores_numbers_with_no_claim_word() -> None:
    assert digit_audit("Tatis, 7 of them in May.", _SB_LEADERS) == []


def test_digit_audit_refuses_a_number_found_inside_another() -> None:
    facts = {"facts": {"combined_rarity": 0.9798, "players_meeting_all": 2}}
    assert digit_audit("He is one of 97 hitters.", facts) == ["97"]
    assert digit_audit("He is one of 9 hitters.", facts) == ["9"]
    assert digit_audit("He is one of 2 hitters.", facts) == []


def test_digit_audit_ignores_digits_in_unicode_escapes() -> None:
    assert digit_audit("The 2014 Padres.", {"headline": "Up \u2014 way up"}) == ["2014"]


def test_digit_audit_reads_commas_padding_and_percent_forms() -> None:
    facts = {"pa": 1234, "era": 1.9, "k_rate": 0.233}
    assert digit_audit("1,234 trips, a 1.90 ERA, 23.3% strikeouts, or 23%.", facts) == []
    assert digit_audit("24% strikeouts.", facts) == ["24"]
    assert digit_audit("23 strikeouts.", facts) == ["23"]


def test_digit_audit_reads_numbers_that_touch_their_unit() -> None:
    facts = {"m_per_war": 4.25, "ratio": 1.9}
    assert digit_audit("$4.25M per WAR, 1.9x the usual, 195 2B.", {**facts, "2b": 195}) == []
    assert digit_audit("$4.99M per WAR.", facts) == ["4.99"]


def test_digit_audit_ignores_the_highlighted_row_index() -> None:
    facts = {"as_of": "2026-07-19", "highlight": [{"row_index": 5}], "rank": 3}
    assert digit_audit("He ranks 5th.", facts) == ["5"]
    assert digit_audit("Through 07/19, or July 19, 2026.", facts) == []
    assert digit_audit("One of 7 in 19 games.", facts) == ["7", "19"]
    assert digit_audit("THROUGH JULY 19", facts) == []
    assert digit_audit("Marte 7 for 19.", facts) == ["7", "19"]


@pytest.mark.parametrize(
    ("text", "ok"),
    [
        ("He hit one 98mph.", True),
        ("He hit one 104mph.", False),
        ("He has 38HR.", True),
        ("He has 44HR.", False),
        ("He played 2B in the 1980s.", True),
        ("They paid $193.7M.", True),
        ("They paid $193.7 million.", True),
        ("They paid $193.7K.", False),
        ("They paid $193.7 billion.", False),
        ("It was September 27.", True),
        ("It was June 9.", False),
        ("It was June 24th.", True),
        ("It was June 9th.", False),
        ("They paid $300B.", False),
        ("It was June 24, and it is 9/27 now.", True),
        ("First pitch was 7:35.", True),
        ("He saw 35 pitches.", False),
        ("He has 592,518 fans.", False),
    ],
)
def test_units_scales_dates_clocks_and_ids(text: str, ok: bool) -> None:
    facts = {
        "player_id": 592518,
        "exit_velocity": 98,
        "hr": 38,
        "payroll": "$193.7M",
        "played": "2026-09-27",
        "split": "2026-06-24",
        "first_pitch": "7:35",
    }
    assert (digit_audit(text, facts) == []) is ok
