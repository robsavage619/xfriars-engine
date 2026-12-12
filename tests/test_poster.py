"""The poster spec reformats dataset values and never computes new ones."""

from __future__ import annotations

from datetime import date

import pytest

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
    spec = poster_spec(_ds(columns=cols, rows=rows, headline="A leads"), "bar")
    assert spec["big"] == ".072"
    assert [r["value"] for r in spec["ticker"]] == [".072", ".046", ".044"]
    assert spec["who"] == "A"


def test_bar_ties_share_a_rank_and_unformatted_rates_keep_their_digits() -> None:
    cols = [
        Column(key="player", label="Player", role="dimension"),
        Column(key="value", label="Gap", role="measure"),
    ]
    rows = [["A", 0.072], ["B", 0.046], ["C", 0.046], ["D", 0.044]]
    spec = poster_spec(_ds(columns=cols, rows=rows, headline="A leads"), "bar")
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
    assert spec["pill"] == "Hard-Hit %"  # the number is bound to the stat it belongs to


def test_percentile_rows_carry_the_number_the_bars_are_drawn_from() -> None:
    cols = [
        Column(key="metric", label="Metric", role="dimension"),
        Column(key="percentile", label="Pctl", role="measure"),
    ]
    rows = [["Arm", 12.0], ["xBA", 95.0], ["Speed", 61.0]]
    spec = poster_spec(_ds(columns=cols, rows=rows), "slider")
    assert spec["pct"] is True
    assert [r["pct"] for r in spec["ticker"]] == [95, 61, 12]
    assert [r["value"] for r in spec["ticker"]] == ["95th", "61st", "12th"]


def test_a_ranked_list_is_not_drawn_as_percentile_bars() -> None:
    cols = [
        Column(key="player", label="Player", role="dimension"),
        Column(key="value", label="Gap", role="measure"),
    ]
    spec = poster_spec(
        _ds(columns=cols, rows=[["A", 0.072], ["B", 0.046]], headline="A leads"), "bar"
    )
    assert not spec.get("pct")
    assert all("pct" not in r for r in spec["ticker"])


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
    ds = _ds(columns=cols, rows=rows, facts={"_no_rank": True}, headline="Hoyer (2010-2011) first")
    spec = poster_spec(ds, "bar")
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


def _ten() -> tuple[list[Column], list[list[str | float | None]]]:
    cols = [
        Column(key="player", label="Player", role="dimension"),
        Column(key="value", label="H", role="measure", format="d"),
    ]
    return cols, [[f"P{i} (T{i})", float(100 - i)] for i in range(10)]


def test_bar_refuses_to_feature_someone_the_claim_never_names() -> None:
    cols, rows = _ten()
    ds = _ds(columns=cols, rows=rows, headline="Fernando Tatis Jr. ranks #18 in MLB H")
    with pytest.raises(ValueError, match="'P0'"):
        poster_spec(ds, "bar")


def test_bar_prints_the_ranks_the_detector_supplies() -> None:
    cols, rows = _ten()
    ranks = "13,13,13,13,13,18,18,18,18,18"
    ds = _ds(
        columns=cols,
        rows=rows,
        highlight=[{"row_index": 7, "label": "P7"}],
        facts={"row_ranks": ranks},
    )
    spec = poster_spec(ds, "bar")
    assert [r["rank"] for r in spec["ticker"]] == ["18"] * 5
    assert spec["who"] == "P7 (T7)"


def test_bar_show_all_keeps_every_row() -> None:
    cols, rows = _ten()
    ds = _ds(
        columns=cols,
        rows=rows,
        highlight=[{"row_index": 2, "label": "P2"}],
        facts={"_show_all": True},
    )
    assert len(poster_spec(ds, "bar")["ticker"]) == 10


def test_percentile_card_keeps_the_weakest_mark() -> None:
    cols = [
        Column(key="metric", label="Metric", role="dimension"),
        Column(key="percentile", label="Pctl", role="measure"),
    ]
    rows = [[f"M{i}", float(90 - 10 * i)] for i in range(6)]
    spec = poster_spec(_ds(columns=cols, rows=rows), "slider")
    assert spec["ticker"][-1]["label"] == "M5"


def test_bar_shows_the_whole_tie_of_the_highlighted_row() -> None:
    cols, rows = _ten()
    ranks = "13,13,13,13,13,18,18,18,18,18"
    ds = _ds(columns=cols, rows=rows, highlight=[{"row_index": 9, "label": "P9"}])
    spec = poster_spec(ds.model_copy(update={"facts": {"row_ranks": ranks}}), "bar")
    assert [r["label"] for r in spec["ticker"]] == [f"P{i} (T{i})" for i in range(5, 10)]
    six = "13,13,13,13,18,18,18,18,18,18"
    spec = poster_spec(ds.model_copy(update={"facts": {"row_ranks": six}}), "bar")
    assert [r["rank"] for r in spec["ticker"]] == ["18"] * 6


def _pct_ds(**kw: object) -> ChartDataset:
    cols = [
        Column(key="metric", label="Metric", role="dimension"),
        Column(key="percentile", label="Pctl", role="measure"),
    ]
    rows = [["Arm", 12.0], ["Hard Hit %", 95.0], ["Speed", 90.0]]
    return _ds(columns=cols, rows=rows, **kw)


def test_a_card_with_audited_counts_uses_the_detector_takeaway_and_a_pen_note() -> None:
    ds = _pct_ds(
        framing="2 of 3 tools in MLB's top 10%",
        facts={"tools_shown": 3, "tools_top_10_pct": 2, "best_metric": "Hard Hit %"},
    )
    spec = poster_spec(ds, "slider")
    assert spec["takeaway"] == "2 of 3 tools in MLB's top 10%"
    assert spec["note"] == "top 10%"


def test_a_card_without_audited_counts_keeps_the_plain_label_and_no_note() -> None:
    ds = _pct_ds(framing="a long sentence from an older run", facts={"best_metric": "Hard Hit %"})
    spec = poster_spec(ds, "slider")
    assert spec["takeaway"] == "Best mark: Hard Hit %"
    assert spec["note"] is None


def test_jargon_rows_get_a_plain_gloss_and_plain_rows_do_not() -> None:
    cols = [
        Column(key="metric", label="Metric", role="dimension"),
        Column(key="percentile", label="Pctl", role="measure"),
    ]
    rows = [["Exit Velo", 90.0], ["Barrel %", 57.0], ["xwOBA", 74.0], ["Sprint Speed", 61.0]]
    spec = poster_spec(_ds(columns=cols, rows=rows), "slider")
    assert [g.split(":")[0] for g in spec["gloss"]] == ["xwOBA", "Barrel %"]
    assert poster_spec(_ds(columns=cols, rows=[["Exit Velo", 90.0]]), "slider")["gloss"] == []


def test_glosses_carry_no_digits_so_the_digit_audit_has_nothing_to_flag() -> None:
    from padres_analytics.glossary import SHORT_GLOSS

    assert not any(ch.isdigit() for g in SHORT_GLOSS.values() for ch in g)


def _gem(rows: list[list[object]], ranks: str, hot: int, **facts: object) -> ChartDataset:
    cols = [
        Column(key="player", label="Player", role="dimension"),
        Column(key="hr", label="HR", role="measure", format="d"),
    ]
    return _ds(
        columns=cols,
        rows=rows,
        highlight=[{"row_index": hot, "label": "x"}],
        facts={"row_ranks": ranks, "stat": "HR", **facts},
    )


def test_breakaway_scale_starts_at_zero_and_ties_share_a_spot() -> None:
    from padres_analytics.render.poster import breakaway_spec

    rows: list[list[object]] = [["M", 200], ["C", 100], ["T", 50], ["W", 50]]
    spec = breakaway_spec(
        _gem(
            rows,
            "1,2,3,3",
            0,
            gap=100,
            rival_name="C",
            rival_total=100,
            career_total=200,
            relation="ahead",
        )
    )
    got = {r["label"]: r for r in spec["rows"]}
    assert [r["frac"] for r in spec["rows"]] == [1.0, 0.5, 0.25, 0.25]  # value / max, no offset
    assert got["T"]["frac"] == got["W"]["frac"] and got["T"]["lane"] != got["W"]["lane"]
    assert [got[k]["lane"] for k in "MC"] == [0, 1]  # height is rank: leader on the road
    assert {got["T"]["lane"], got["W"]["lane"]} == {2, 3}
    assert [r["rank"] for r in spec["rows"]] == ["1", "2", "3", "3"]
    assert spec["slate"]["gap"] == "100" and spec["note"] == "clear of C"
    assert (spec["slate"]["a"], spec["slate"]["b"]) == (0.5, 1.0)
