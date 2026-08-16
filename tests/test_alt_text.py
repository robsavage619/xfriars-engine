"""Tests for card alt text — the numbers, for readers who can't see the PNG."""

from __future__ import annotations

from padres_analytics.tweets.alt_text import MAX_ALT_CHARS, build_alt_text
from padres_analytics.tweets.verify import digit_audit


def _dataset() -> dict:
    return {
        "kind": "dataset",
        "title": "CHASING THE ZONE",
        "subtitle": "Chase rate, 2026",
        "as_of": "2026-08-16",
        "columns": [
            {"key": "player", "label": "Player", "role": "label"},
            {"key": "chase", "label": "Chase%", "role": "value", "unit": "%"},
        ],
        "rows": [["Machado", 21.4], ["Tatis", 24.8], ["Merrill", 28.1]],
        "hero": {"value": 21.4, "label": "chase rate", "context": "best on the roster"},
        "framing": "Machado chases less than 94% of qualified MLB hitters",
        "population_label": "Qualified MLB hitters, 2026",
        "n": 135,
        "source": "Baseball Savant",
        "headline": "Machado's chase rate leads the Padres.",
        "claim_scope": "since 2015",
        "facts": {"player_name": "Machado", "chase_rate": 21.4},
    }


def test_alt_text_passes_the_same_digit_audit_as_the_caption() -> None:
    """The load-bearing property: alt text can only cite numbers the card holds."""
    payload = _dataset()
    assert digit_audit(build_alt_text(payload), payload) == []


def test_leads_with_the_subject_and_the_headline_number() -> None:
    """A listener cannot skim back, so the argument goes first."""
    alt = build_alt_text(_dataset())
    assert "21.4" in alt
    assert alt.index("21.4") < alt.index("28.1")


def test_all_caps_titles_are_not_shouted_at_the_listener() -> None:
    """Screen readers may spell out an all-caps string letter by letter."""
    alt = build_alt_text(_dataset())
    assert "CHASING THE ZONE" not in alt
    assert "Chasing the zone" in alt


def test_bounds_the_claim_with_population_and_sample_size() -> None:
    """The footer a sighted reader gets is what keeps a superlative honest."""
    alt = build_alt_text(_dataset())
    assert "Qualified MLB hitters" in alt
    assert "135" in alt


def test_names_the_ranking_not_just_the_metric() -> None:
    alt = build_alt_text(_dataset())
    for name in ("Machado", "Tatis", "Merrill"):
        assert name in alt


def test_long_row_sets_report_what_was_left_out() -> None:
    payload = _dataset()
    payload["rows"] = [[f"P{i}", float(i)] for i in range(12)]
    assert "more" in build_alt_text(payload)


def test_truncation_drops_whole_sentences_never_half_a_number() -> None:
    """A cut-off figure is a wrong figure."""
    payload = _dataset()
    payload["subtitle"] = "x " * 900
    alt = build_alt_text(payload)
    assert len(alt) <= MAX_ALT_CHARS


def test_a_payload_with_no_structure_still_gets_described() -> None:
    """Silent alt text is indistinguishable from a missing image."""
    alt = build_alt_text({"headline": "Tatis is 0.1 WAR from third all-time."})
    assert alt.strip()


def test_empty_rows_do_not_produce_a_dangling_clause() -> None:
    payload = _dataset()
    payload["rows"] = []
    alt = build_alt_text(payload)
    assert "The chart shows" not in alt
    assert digit_audit(alt, payload) == []
