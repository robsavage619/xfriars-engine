"""Referee tests: adjudication rule, the never-compute contract, and staleness."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

import pytest

from padres_analytics.review.gate import (
    NotClearedError,
    RefereeContractError,
    adjudicate,
    assert_caption_digits_unchanged,
    assert_no_fact_mutation,
    require_clearance,
)
from padres_analytics.review.models import (
    LENSES,
    Adjudication,
    ReviewPacket,
    ReviewVerdict,
    _wording,
)
from padres_analytics.review.packet import _loose_claims

if TYPE_CHECKING:
    import duckdb


def _packet(**over) -> ReviewPacket:
    base = {
        "target_kind": "draft",
        "target_id": "d1",
        "as_of": date(2026, 7, 18),
        "claim": "Machado is one of 5 players in MLB in the top 12% in both OAA and xwOBA-wOBA gap",
        "caption": "Machado has been unlucky.",
        "facts": {"padre_value": 0.037, "population_size": 517},
    }
    base.update(over)
    return ReviewPacket(**base)


def _v(lens: str, verdict: str, mode: str | None = None, confidence: float = 1.0) -> ReviewVerdict:
    return ReviewVerdict(
        lens=lens,  # type: ignore[arg-type]
        verdict=verdict,  # type: ignore[arg-type]
        failure_mode=mode,  # type: ignore[arg-type]
        evidence="the packet shows why",
        confidence=confidence,
    )


# ── decision rule ───────────────────────────────────────────────────────────


def test_all_pass_clears() -> None:
    verdicts = [_v(x, "PASS") for x in ("statistician", "causal", "coverage", "editor", "voice")]
    assert adjudicate(_packet(), verdicts).outcome == "cleared"


def test_one_block_beats_four_passes() -> None:
    """Not majority vote — a single sound refutation is enough."""
    verdicts = [
        _v("statistician", "BLOCK", "arbitrary_endpoint"),
        _v("causal", "PASS"),
        _v("coverage", "PASS"),
        _v("editor", "PASS"),
        _v("voice", "PASS"),
    ]
    result = adjudicate(_packet(), verdicts)
    assert result.outcome == "blocked"
    assert result.blocking_lenses() == ["statistician"]
    assert "arbitrary_endpoint" in result.failure_modes


def test_two_revises_means_revise() -> None:
    verdicts = [
        _v("voice", "REVISE", "voice_tell"),
        _v("editor", "REVISE", "trivial"),
        _v("causal", "PASS"),
    ]
    assert adjudicate(_packet(), verdicts).outcome == "revise"


def test_lone_revise_is_still_a_revise_but_noted_as_prose() -> None:
    verdicts = [_v("voice", "REVISE", "voice_tell"), _v("causal", "PASS")]
    result = adjudicate(_packet(), verdicts)
    assert result.outcome == "revise"
    assert "prose note" in result.rationale


# ── asymmetric uncertainty ──────────────────────────────────────────────────


def test_unsure_causal_pass_becomes_a_block() -> None:
    """An unearned causal story is the costliest thing to publish."""
    verdicts = [_v("causal", "PASS", confidence=0.4), _v("editor", "PASS")]
    assert adjudicate(_packet(), verdicts).outcome == "blocked"


def test_unsure_coverage_pass_becomes_a_block() -> None:
    verdicts = [_v("coverage", "PASS", confidence=0.3)]
    assert adjudicate(_packet(), verdicts).outcome == "blocked"


def test_unsure_editor_pass_does_not_block() -> None:
    """A hesitant 'so what' is not grounds to kill a card."""
    verdicts = [_v(x, "PASS", confidence=0.3 if x == "editor" else 1.0) for x in LENSES]
    assert adjudicate(_packet(), verdicts).outcome == "cleared"


# ── contract enforcement ────────────────────────────────────────────────────


def test_rejection_must_name_a_failure_mode() -> None:
    with pytest.raises(RefereeContractError, match="without a failure_mode"):
        adjudicate(_packet(), [_v("editor", "BLOCK")])


def test_lens_cannot_reach_outside_its_remit() -> None:
    with pytest.raises(RefereeContractError, match="outside its remit"):
        adjudicate(_packet(), [_v("voice", "BLOCK", "sample_too_small")])


def test_empty_panel_is_not_a_clearance() -> None:
    with pytest.raises(RefereeContractError, match="empty panel"):
        adjudicate(_packet(), [])


def test_duplicate_lens_verdicts_are_rejected() -> None:
    with pytest.raises(RefereeContractError, match="Duplicate verdict"):
        adjudicate(_packet(), [_v("editor", "PASS"), _v("editor", "BLOCK", "trivial")])


# ── the never-compute invariant ─────────────────────────────────────────────


def test_referee_may_not_mutate_facts() -> None:
    original = {"padre_value": 0.037}
    with pytest.raises(RefereeContractError, match="modified facts_json"):
        assert_no_fact_mutation(original, {"padre_value": 0.041})


def test_unchanged_facts_pass() -> None:
    original = {"padre_value": 0.037}
    assert_no_fact_mutation(original, dict(original))
    assert_no_fact_mutation(original, None)


def test_suggested_caption_may_not_introduce_a_number() -> None:
    facts = {"padre_value": 0.037}
    with pytest.raises(RefereeContractError, match="introduces unaudited numbers"):
        assert_caption_digits_unchanged(
            "Machado has been unlucky.",
            "Machado has been unlucky — 47 points of it.",
            facts,
        )


def test_suggested_caption_may_rephrase_freely() -> None:
    facts = {"padre_value": 0.037, "n": 5}
    assert_caption_digits_unchanged(
        "Machado has been unlucky.",
        "The bounces have not gone Machado's way.",
        facts,
    )


# ── clearance + staleness ───────────────────────────────────────────────────


def test_no_adjudication_blocks_advancement() -> None:
    with pytest.raises(NotClearedError, match="no referee adjudication"):
        require_clearance(None, _packet())


def test_blocked_adjudication_blocks_advancement() -> None:
    packet = _packet()
    adj = adjudicate(packet, [_v("editor", "BLOCK", "trivial")])
    with pytest.raises(NotClearedError, match="was blocked"):
        require_clearance(adj, packet)


def test_clearance_travels_with_the_content_it_saw() -> None:
    packet = _packet()
    adj = adjudicate(packet, [_v(x, "PASS") for x in LENSES])
    require_clearance(adj, packet)  # same content: fine

    recaptioned = _packet(caption="Totally different caption with new framing.")
    with pytest.raises(NotClearedError, match="stale"):
        require_clearance(adj, recaptioned)


def test_packet_hash_ignores_incidental_fields() -> None:
    """Re-running review on the same content must not churn the hash."""
    a = _packet(detector="scan", rarity=0.91)
    b = _packet(detector="scan", rarity=0.91, battery_size=18)
    assert a.packet_hash() == b.packet_hash()


def test_packet_hash_tracks_the_facts() -> None:
    a = _packet()
    b = _packet(facts={"padre_value": 0.041, "population_size": 517})
    assert a.packet_hash() != b.packet_hash()


def test_a_partial_panel_cannot_clear() -> None:
    """One low-confidence voice vote cleared a draft claiming baseball history."""
    with pytest.raises(RefereeContractError, match="causal, coverage, editor, statistician"):
        adjudicate(_packet(), [_v("voice", "PASS", confidence=0.1)])


def test_a_partial_panel_can_still_block() -> None:
    assert adjudicate(_packet(), [_v("editor", "BLOCK", "trivial")]).outcome == "blocked"


def test_a_stored_partial_clearance_is_refused() -> None:
    packet = _packet()
    old = Adjudication(
        outcome="cleared", packet_hash=packet.packet_hash(), verdicts=[_v("voice", "PASS")]
    )
    with pytest.raises(NotClearedError, match="missing"):
        require_clearance(old, packet)


def test_a_re_review_of_the_same_content_replaces_the_first(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    from padres_analytics.review import store

    packet = _packet()
    store.record(padres_db, "draft", "d1", adjudicate(packet, [_v(x, "PASS") for x in LENSES]))
    blocked = adjudicate(packet, [_v("causal", "BLOCK", "causal_no_control")])
    store.record(padres_db, "draft", "d1", blocked)
    latest = store.latest(padres_db, "draft", "d1")
    assert latest is not None and latest.outcome == "blocked" and len(latest.verdicts) == 5


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"failure_mode": "cherry_picked_window"}, "one or the other"),
        ({"evidence": " "}, "gave no evidence"),
        ({"evidence": "."}, "gave no evidence"),
        ({"evidence": "ok"}, "gave no evidence"),
        ({"confidence": None}, "without stating its confidence"),
    ],
)
def test_a_pass_must_be_whole(change: dict, message: str) -> None:
    raw = {
        "lens": "statistician",
        "verdict": "PASS",
        "evidence": "checked against the packet",
        "confidence": 0.9,
    }
    raw = {k: v for k, v in (raw | change).items() if k == "failure_mode" or v is not None}
    panel = [_v(x, "PASS") for x in LENSES if x != "statistician"]
    with pytest.raises(RefereeContractError, match=message):
        adjudicate(_packet(), [ReviewVerdict.model_validate(raw), *panel])


def test_a_block_is_not_outvoted_on_the_same_words(padres_db: duckdb.DuckDBPyConnection) -> None:
    from padres_analytics.review import store

    packet = _packet()
    full = [_v(x, "PASS") for x in LENSES]
    blocked = [_v("causal", "BLOCK", "causal_no_control")]
    store.record(padres_db, "draft", "d1", adjudicate(packet, blocked))
    store.record(padres_db, "draft", "d1", adjudicate(packet, full))
    with pytest.raises(NotClearedError, match="blocked"):
        require_clearance(store.latest(padres_db, "draft", "d1"), packet)

    reworded = _packet(caption="Machado has hit into some bad luck.")
    store.record(padres_db, "draft", "d1", adjudicate(reworded, full))
    require_clearance(store.latest(padres_db, "draft", "d1"), reworded)


def test_a_pass_too_unsure_to_count_can_be_replaced_by_a_sure_panel(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    from padres_analytics.review import store

    packet = _packet()
    full = [_v(x, "PASS") for x in LENSES]
    unsure = [v.model_copy(update={"confidence": 0.5}) if v.lens == "causal" else v for v in full]
    store.record(padres_db, "draft", "d1", adjudicate(packet, unsure))
    with pytest.raises(NotClearedError):
        require_clearance(store.latest(padres_db, "draft", "d1"), packet)
    store.record(padres_db, "draft", "d1", adjudicate(packet, full))
    require_clearance(store.latest(padres_db, "draft", "d1"), packet)


@pytest.mark.parametrize(
    "caption",
    [
        "Machado hit .310 at home and 3.5 runs came of it. Was it Petco?",
        "machado hit .310 at home, and 3.5 runs came of it... was it petco?",
        "Machado hit .310 at  home \u2014 and 3.5 runs came of it! Was it \u201cPetco\u201d?",
        "Mach\u200bado hit .310 at home and 3.5 runs came of it. Was it Petco?",
    ],
)
def test_a_block_follows_the_claim_through_new_punctuation(
    padres_db: duckdb.DuckDBPyConnection, caption: str
) -> None:
    """A5-06: a comma used to make a refused claim new again."""
    from padres_analytics.review.store import latest, record

    first = _packet(caption="Machado hit .310 at home and 3.5 runs came of it. Was it Petco?")
    panel = [_v(lens, "PASS") for lens in LENSES if lens != "causal"]
    blocked = [*panel, _v("causal", "BLOCK", "causal_no_control")]
    record(padres_db, "draft", "d1", adjudicate(first, blocked))

    again = _packet(caption=caption)
    record(padres_db, "draft", "d1", adjudicate(again, [*panel, _v("causal", "PASS")]))
    standing = latest(padres_db, "draft", "d1")
    assert standing is not None and standing.outcome == "blocked"
    with pytest.raises(NotClearedError, match="blocked"):
        require_clearance(standing, again)


@pytest.mark.parametrize(
    "caption",
    [
        "Machado hit .301 at home and 3.5 runs came of it. Was it Petco?",
        "Machado hit .310 at home and 35 runs came of it. Was it Petco?",
        "Machado hit .310 at home and -3.5 runs came of it. Was it Petco?",
        "Machado hit .310 at home and 3.5 runs came of it. It was Petco.",
        "Machado hit .310 at home and 3.5 runs came of it. We can't say it was Petco.",
        "Machado hit .310 at home and 3.5% runs came of it. Was it Petco?",
    ],
)
def test_a_corrected_claim_gets_a_new_review(
    padres_db: duckdb.DuckDBPyConnection, caption: str
) -> None:
    from padres_analytics.review.store import latest, record

    first = _packet(caption="Machado hit .310 at home and 3.5 runs came of it. Was it Petco?")
    panel = [_v(lens, "PASS") for lens in LENSES if lens != "causal"]
    blocked = [*panel, _v("causal", "BLOCK", "causal_no_control")]
    record(padres_db, "draft", "d1", adjudicate(first, blocked))

    fixed = _packet(caption=caption)
    record(padres_db, "draft", "d1", adjudicate(fixed, [*panel, _v("causal", "PASS")]))
    require_clearance(latest(padres_db, "draft", "d1"), fixed)


def test_the_panel_is_told_a_matched_sentence_is_not_cleared() -> None:
    facts = {"player_name": "Test Katsura", "hr": 247}
    assert _loose_claims("Test Katsura has 247 HR.", facts) == [
        'Matched by a check that misses about 1 false sentence in 10: "Test Katsura has 247 HR."'
    ]


def test_a_block_survives_a_lookalike_letter_or_a_trailing_zero() -> None:
    told = _wording("Tatis has a hard-hit rate of 56.3.")
    assert _wording("T\u0430tis has a hard-hit rate of 56.30.") == told
    assert _wording("Tatis has a hard-hit rate of 50.3.") != told
    assert _wording("He has 100 homers.") != _wording("He has 1 homers.")


def test_a_clearance_stored_before_the_wording_part_still_counts() -> None:
    packet = _packet()
    old = adjudicate(packet, [_v(lens, "PASS") for lens in LENSES])
    old.packet_hash = old.packet_hash.split("-")[0]
    require_clearance(old, packet)


def test_only_the_editor_brief_carries_fan_context(tmp_path, monkeypatch) -> None:
    """The CLI referee path judges interest against the same taste file as the Studio."""
    from padres_analytics.app import prompts
    from padres_analytics.review.lenses import PANEL, brief

    taste = tmp_path / "TASTE.md"
    taste.write_text("Every closer sits in Hoffman's chair.\n")
    monkeypatch.setattr(prompts, "_PRIVATE_TASTE", taste)

    with_context = [lens for lens in PANEL if "Hoffman's chair" in brief(lens, "{}")]

    assert with_context == ["editor"]
