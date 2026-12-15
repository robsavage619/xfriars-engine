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
