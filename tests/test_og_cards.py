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
            "months": [{"label": "May", "swings": 10, "rate": 0.3, "near_prior": False}],
            "fallers": {"hitters": 5, "rose": 3, "did_not_rise": 2, "back": 1,
                        "rose_but_short": 2, "mean_change": 0.01},
            "fallers_lenient": {"hitters": 7, "back": 2, "mean_change": 0.005},
            "like_him": {"hitters": 3, "mean_woba_change": 0.02, "lenient_hitters": 4,
                         "lenient_mean_woba_change": 0.01},
            "gap_cohort": {"hitters": 4, "mean_woba_change": 0.01, "mean_xwoba_change": -0.005,
                           "lenient_hitters": 6, "lenient_mean_woba_change": 0.008},
            "rules": {"gap": 0.02, "fall": 0.03, "back_within": 0.015, "min_pa": 400,
                      "min_swings": 250, "min_next_pa": 100, "min_four_seamers": 150,
                      "first_year": 2015, "short_year": 2020},
            "peak_year": 2024,
            "line": {"pa": 600, "hr": 20, "avg": 0.207, "obp": 0.266, "slg": 0.361, "ops": 0.627},
            "contact": [{"year": 2026, "ba": 0.207, "est_ba": 0.237}],
            "profiles": [{"year": 2026, "so_rate": 0.27, "sb": 21, "sprint": None,
                          "sprint_pct": None, "squared_up_pct": None, "whiff_pct": None,
                          "ev": None, "brl_percent": None}],
            "contact_rank": {"value": 0.383, "median": 0.369, "hitters": 175, "min_balls": 300},
            "popups": {"balls": 396, "share": 0.104, "league_share": 0.067, "stand": "L"},
            "whiff_drop": {"min_drop": 15, "hitters": 124, "improved": 83,
                           "median_change": 7.0, "median_improved": 13.0},
            "club": {"club_hitters": 8, "club_change": 0.0068, "other_hitters": 118,
                     "other_change": -0.0001, "spread": 0.028},
            "park": {"old_factor": 1.034, "new_factor": 0.912, "home_xwoba": 0.387,
                     "road_xwoba": 0.377},
            "zone_top": {"before": 3.47, "after": 3.21},
            "bat_speed": {"before": 73.0, "after": 72.7},
            "tracked_before": 129,
            "league_woba": 0.316,
            "trade_date": "2026-12-01",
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
                "peer_names": ["Al Top", "B", "C", "D", "E", "F"],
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


def test_ledger_card_wording_follows_the_page() -> None:
    rec = _ledger(1)
    peers = rec.peers
    assert peers is not None
    for more, who in ((0, None), (1, "Al Top"), (3, None)):
        peers = peers.model_copy(
            update={"peers_with_more_hits": more, "peer_names": ["Al Top"] * 6}
        )
        svg = ledger_card.compose(rec.model_copy(update={"peers": peers}))
        want = {
            0: "Of 6 similar hitters, none had more.",
            1: "Of 6 similar hitters, only Al Top had more.",
            3: "Of 6 similar hitters, 3 had more.",
        }[more]
        assert want in svg
        assert (who is None) == ("is higher" not in svg)


def test_ledger_card_draws_only_numbers_the_record_holds() -> None:
    rec = _ledger()
    svg = ledger_card.compose(rec)
    assert og_card.drawn_text_audit(svg, ledger_card.facts_of(rec)) == []
    tampered = svg.replace(">25 HITS ON", ">99 HITS ON", 1)
    assert og_card.drawn_text_audit(tampered, ledger_card.facts_of(rec)) == [
        "99 HITS ON WEAKLY HIT BALLS."
    ]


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
