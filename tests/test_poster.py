"""The poster spec reformats dataset values and never computes new ones."""

from __future__ import annotations

from datetime import date

from padres_analytics.detect.candidates import ChartDataset, Column
from padres_analytics.render.poster import poster_spec


def _ds(**kw: object) -> ChartDataset:
    base: dict[str, object] = {
        "title": "DUE FOR A BREAKOUT",
        "subtitle": "2026 · gap",
        "as_of": date(2026, 7, 19),
        "source": "test",
        "headline": "h",
        "claim_scope": "s",
    }
    base.update(kw)
    return ChartDataset.model_validate(base)


def test_bar_rates_drop_the_leading_zero_and_keep_order() -> None:
    cols = [
        Column(key="player", label="Player", role="dimension"),
        Column(key="value", label="xwOBA gap", role="measure", format=".3f"),
    ]
    rows = [["A", 0.072], ["B", 0.046], ["C", 0.044]]
    spec = poster_spec(_ds(columns=cols, rows=rows), "bar")
    assert spec["big"] == ".072"
    assert [r["value"] for r in spec["ticker"]] == [".072", ".046", ".044"]
    assert spec["who"] == "A"


def test_bar_ties_share_a_rank_and_unformatted_rates_keep_their_digits() -> None:
    cols = [
        Column(key="player", label="Player", role="dimension"),
        Column(key="value", label="Gap", role="measure"),
    ]
    rows = [["A", 0.072], ["B", 0.046], ["C", 0.046], ["D", 0.044]]
    spec = poster_spec(_ds(columns=cols, rows=rows), "bar")
    assert [r["value"] for r in spec["ticker"]] == [".072", ".046", ".046", ".044"]
    assert [r["rank"] for r in spec["ticker"]] == ["1", "2", "2", "4"]


def test_percentile_card_leads_with_the_best_mark() -> None:
    cols = [
        Column(key="metric", label="Metric", role="dimension"),
        Column(key="percentile", label="Pctl", role="measure"),
    ]
    rows = [["xBA", 95.0], ["Hard-Hit %", 100.0], ["Arm", 88.0]]
    spec = poster_spec(_ds(columns=cols, rows=rows), "slider")
    assert spec["big"] == "100th"
    assert spec["ticker"][0]["label"] == "Hard-Hit %"


def test_hero_ladder_rows_become_the_ticker() -> None:
    hero = {
        "value": "3",
        "label": "WAR from 5th all-time",
        "context": "ctx",
        "scale": {
            "kind": "ladder",
            "rows": [
                {"name": "X", "shown": "10", "me": False},
                {"name": "Y", "shown": "9", "me": True},
            ],
        },
    }
    cols = [Column(key="club", label="c", role="measure")]
    spec = poster_spec(_ds(columns=cols, rows=[[1]], hero=hero), "hero")
    assert spec["big"] == "3"
    assert spec["ticker"][-1] == {"rank": "", "label": "Y", "value": "9", "hot": True}


def test_bar_with_no_rank_flag_shows_no_ranks() -> None:
    cols = [
        Column(key="gm", label="GM", role="dimension"),
        Column(key="net_war", label="Net WAR", role="measure", format="+.1f"),
    ]
    rows = [
        ["Hoyer (2010-2011)", -25.7],
        ["Byrnes (2012-2013)", -7.8],
        ["Preller (2014-2025)", -93.4],
    ]
    spec = poster_spec(_ds(columns=cols, rows=rows, facts={"_no_rank": True}), "bar")
    assert [r["label"] for r in spec["ticker"]] == [
        "Hoyer (2010-2011)",
        "Byrnes (2012-2013)",
        "Preller (2014-2025)",
    ]
    assert all(r["rank"] == "" for r in spec["ticker"])


def test_hero_rate_drops_the_leading_zero() -> None:
    hero = {"value": "0.0251", "label": "xwOBA gap", "context": "Top 4% in MLB"}
    base = {"columns": [Column(key="v", label="v", role="measure")], "rows": [[0.0251]]}
    assert poster_spec(_ds(hero=hero, **base), "hero")["big"] == ".0251"
    assert poster_spec(_ds(hero={**hero, "value": "-0.0251"}, **base), "hero")["big"] == "-.0251"
    assert poster_spec(_ds(hero={**hero, "value": "6.7 ft"}, **base), "hero")["big"] == "6.7 ft"
