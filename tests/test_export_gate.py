from __future__ import annotations

from dataclasses import replace

from padres_analytics.study.export_gate import Claim, fingerprint, gate, render


def claim(**kw) -> Claim:
    base = dict(
        subject="Hitter A", verb="rose", metric="barrel rate", value=2.5,
        unit="points", denominator="batted ball", comparison="vs 2025",
        start="2026-04-01", end="2026-06-30", evidence_class="historical",
        rights="open", released=True, approved_by="editor",
    )  # fmt: skip
    return Claim(**{**base, **kw})


def test_a_cleared_historical_claim_has_no_automatic_block():
    assert gate(claim()) == []


def test_each_block_is_reported():
    assert "synthetic example" in gate(claim(synthetic=True))
    assert "rights not cleared for export" in gate(claim(rights="restricted"))
    assert "inputs not released" in gate(claim(released=False))
    assert "no human approval" in gate(claim(approved_by=None))
    assert any("causal" in w for w in gate(claim(verb="fixed")))
    assert any("not allowed" in w for w in gate(claim(verb="is forecast to")))
    fc = claim(verb="is forecast to", evidence_class="forecast")
    assert "forecast not validated" in gate(fc)
    assert gate(replace(fc, validated_forecast=True)) == []
    iv = claim(verb="changed", evidence_class="intervention")
    assert "no identification review" in gate(iv)
    assert gate(claim(evidence_class="guess")) == ["unknown evidence class"]


def test_text_comes_from_fields_and_the_digest_tracks_every_field():
    c = claim()
    assert render(c).startswith("Hitter A rose 2.5 points in barrel rate per batted ball")
    assert fingerprint(c) == fingerprint(claim())
    for change in (
        {"value": 2.6},
        {"subject": "Hitter B"},
        {"denominator": "PA"},
        {"adjusted": True},
    ):
        assert fingerprint(replace(c, **change)) != fingerprint(c)


def test_a_caption_needs_cleared_claims_and_only_their_numbers():
    from padres_analytics.study.export_gate import audit_caption

    ok = claim()
    text = render(ok)
    assert audit_caption(text, [ok]) == []
    assert audit_caption(text, []) == ["no claim behind this caption"]
    bad = audit_caption(text + " That drove 99 more wins.", [ok])
    assert any("causal phrase" in r for r in bad)
    assert any("99" in r for r in bad)
    blocked = audit_caption(text, [claim(approved_by=None)])
    assert any("no human approval" in r for r in blocked)


def _bad(text, **kw):
    from padres_analytics.study.export_gate import audit_caption

    return audit_caption(text, [claim(**kw)])


def test_a_caption_that_keeps_the_number_but_changes_the_meaning_is_blocked():
    ok = claim()
    good = (
        "Hitter A rose 2.5 points in barrel rate per batted ball, vs 2025, "
        "2026-04-01 to 2026-06-30."
    )
    assert _bad(good) == []
    swapped = good.replace("Hitter A", "Hitter B")
    assert any("subject missing" in r for r in _bad(swapped))
    reversed_ = good.replace("rose", "fell")
    assert any("direction" in r for r in _bad(reversed_))
    denom = good.replace("per batted ball", "per plate appearance")
    assert any("denominator" in r for r in _bad(denom))
    assert any("adjusted" in r for r in _bad(good.replace("barrel rate", "adjusted barrel rate")))
    assert any("adjusted" in r for r in _bad(good, adjusted=True))
    assert any("date" in r for r in _bad(good.replace("2026-06-30", "2026-07-31")))
    assert any("comparison" in r for r in _bad(good.replace("vs 2025", "vs 2024")))
    assert any("unit" in r for r in _bad(good.replace("points", "percent")))
    assert any("metric" in r for r in _bad(good.replace("barrel rate", "hard-hit rate")))
    assert ok.verb == "rose"


def test_predictive_language_needs_a_validated_forecast_claim():
    text = (
        "Hitter A rose 2.5 points in barrel rate per batted ball, vs 2025, 2026-04-01 to 2026-06-30"
    )
    assert any("predictive" in r for r in _bad(text + " and will keep rising."))
    assert any("predictive" in r for r in _bad(text + ", projected to repeat."))


def test_only_the_structured_rendering_is_verified_free_prose_goes_to_a_human():
    from padres_analytics.study.export_gate import verdict

    c = claim()
    assert verdict(render(c), [c]) == "verified"
    prose = (
        "Hitter A rose 2.5 points in barrel rate per batted ball, vs 2025, "
        "2026-04-01 to 2026-06-30, which is great."
    )
    assert verdict(prose, [c]) == "human_review"
    assert verdict(prose.replace("rose", "fell"), [c]) == "blocked"
    assert verdict(render(c), [claim(approved_by=None)]) == "blocked"
    assert verdict(render(c), []) == "blocked"


def test_a_detector_stat_becomes_a_claim_that_stays_blocked_until_a_person_clears_it():
    import pytest

    from padres_analytics.detect.angles import Stat
    from padres_analytics.study.export_gate import claim_from_stat

    stat = Stat(key="barrel", value=2.5, unit="points", label="barrel rate", n=300)
    c = claim_from_stat(
        stat, subject="Hitter A", verb="rose", denominator="batted ball", comparison="vs 2025",
        start="2026-04-01", end="2026-06-30", evidence_class="historical",
    )  # fmt: skip
    assert (c.value, c.unit, c.metric) == (2.5, "points", "barrel rate")
    assert {"rights not cleared for export", "inputs not released", "no human approval"} <= set(
        gate(c)
    )
    assert gate(replace(c, rights="open", released=True, approved_by="editor")) == []
    with pytest.raises(ValueError, match="does not show"):
        claim_from_stat(
            Stat("k", 1.0, "pct", "x", shown=False), subject="A", verb="was", denominator="PA",
            comparison="c", start="s", end="e", evidence_class="historical",
        )  # fmt: skip
    with pytest.raises(ValueError, match="denominator"):
        claim_from_stat(
            stat, subject="A", verb="rose", denominator=" ", comparison="c", start="s",
            end="e", evidence_class="historical",
        )  # fmt: skip
