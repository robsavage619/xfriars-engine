from __future__ import annotations

import json
from pathlib import Path

import pytest

from padres_analytics.export import ExportError
from padres_analytics.export.case import BounceCase, export_case_card
from padres_analytics.export.ledger import Ledger, export_ledger_card
from padres_analytics.render import case_card, ledger_card, og_card

_CHANGE = {"before": 0.2, "after": 0.3, "cohort": 9, "cohort_mean_change": 0.0, "rose_more": 2}
_COUNT = {"swings": 10, "whiffs": 3, "rate": 0.3}


def _case() -> BounceCase:
    return BounceCase.model_validate(
        {
            "player_id": 7,
            "name": "Al Bat",
            "season": 2026,
            "through": "2026-09-25",
            "sources": ["Baseball Savant expected statistics"],
            "coverage_window": "Statcast, 2015 onward",
            "seasons": [
                {"year": y, "pa": pa, "woba": w, "est_woba": x, "under": round(x - w, 3)}
                for y, pa, w, x in (
                    (2023, 600, 0.3, 0.31),
                    (2024, 650, 0.357, 0.34),
                    (2025, 250, 0.335, 0.326),
                    (2026, 600, 0.274, 0.301),
                )
            ],
            "whiff": _CHANGE,
            "four_seam": _CHANGE,
            "bands": [
                {"label": "a", "before": _COUNT, "after": _COUNT},
                {"label": "b", "before": _COUNT, "after": _COUNT},
                {"label": "c", "before": _COUNT, "after": _COUNT},
            ],
            "months": [{"label": "May", "swings": 10, "rate": 0.3}],
            "fallers": {"hitters": 5, "rose": 3, "did_not_rise": 2, "back": 1,
                        "rose_but_short": 2, "mean_change": 0.01},
            "gap_cohort": {"hitters": 4, "mean_woba_change": 0.01},
        }
    )  # fmt: skip


def _ledger(matched: int = 1) -> Ledger:
    return Ledger.model_validate(
        {
            "player_id": 7,
            "name": "Al Bat",
            "season": 2026,
            "through": "2026-09-27",
            "sources": ["Baseball Savant, Statcast batted balls"],
            "coverage_window": "Statcast, 2015 onward",
            "unrated": 0,
            "rated_balls": 300,
            "rated_hits": 90,
            "weak_xwoba": 0.25,
            "weak_balls": 40,
            "peers": {
                "weak_hits": 25,
                "peers": 6,
                "peers_with_as_many_hits": matched,
                "peers_with_more_hits": 1,
                "peers_with_more_weak_balls": 2,
                "peer_band_percent": 15,
                "peer_weak_hits": [26, 12, 12, 9, 9, 5],
                "peer_weak_balls": [30, 20, 20, 15, 15, 9],
            },
            "months": [{"label": "May", "hits": 1, "balls": [{"xwoba": 0.2, "hit": True}]}],
        }
    )


def test_case_card_draws_only_numbers_the_record_holds() -> None:
    rec = _case()
    svg = case_card.compose(rec)
    assert og_card.drawn_text_audit(svg, case_card.facts_of(rec)) == []
    assert "EXPECTED WOBA HAD BAT AT .301 IN 2026. HE GOT .274." in svg
    tampered = svg.replace(">.301<", ">.999<", 1)
    assert og_card.drawn_text_audit(tampered, case_card.facts_of(rec)) == [".999"]


def test_ledger_card_wording_follows_the_peer_count() -> None:
    for matched, phrase in ((0, "None of 6"), (1, "Only one of 6"), (3, "Only 3 of 6")):
        rec = _ledger(matched)
        svg = ledger_card.compose(rec)
        assert phrase in svg
        assert og_card.drawn_text_audit(svg, ledger_card.facts_of(rec)) == []


def test_export_card_gates_then_writes_the_record_with_its_card(tmp_path: Path) -> None:
    def fake(rec: object, out: Path) -> Path:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"png")
        return out

    case = export_case_card(_case(), tmp_path, render_fn=fake)
    ledger = export_ledger_card(_ledger(), tmp_path, render_fn=fake)

    assert case.card is not None and case.card.file == "og/case-7.png"
    assert ledger.card is not None and ledger.card.file == "og/ledger-7.png"
    assert json.loads((tmp_path / "case-7.json").read_text())["card"]["file"] == "og/case-7.png"


def test_a_failed_render_leaves_no_card_on_the_record(tmp_path: Path) -> None:
    def boom(rec: object, out: Path) -> Path:
        raise og_card.OgCardError("number not in record")

    with pytest.raises(ExportError):
        export_ledger_card(_ledger(), tmp_path, render_fn=boom)
    assert not (tmp_path / "ledger-7.json").exists()
