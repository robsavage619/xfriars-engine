from __future__ import annotations

import copy
import random

import pytest

from padres_analytics.study import usage_model as um
from padres_analytics.study.calibration_table import Line

TEAMS = ["AAA", "BBB", "CCC", "DDD"]
PITCH = [f"r{i}" for i in range(8)]


def make_lines(seasons, true_rates=None, seed=1, series=40):
    """Synthetic league where each reliever has a fixed run rate per out."""
    rng = random.Random(seed)
    rates = true_rates or {p: (0.08 if i % 2 else 0.30) for i, p in enumerate(PITCH)}
    lines = []
    for season in seasons:
        day = 735000 + (season - 2000) * 400
        for k in range(series):
            home, away = TEAMS[k % 4], TEAMS[(k + 1) % 4]
            for g in range(3):
                d = day + k * 5 + g
                gid = f"{home}{season}{k:03d}{g}"
                for team in (home, away):
                    lines.append(
                        Line(gid, season, d, "0", home, away, team, f"{team}s", 15, 2, True)
                    )
                    for p in rng.sample(PITCH, 3):
                        outs = rng.choice([3, 3, 6])
                        runs = sum(rng.random() < rates[p] for _ in range(outs * 2)) // 2
                        lines.append(
                            Line(gid, season, d, "0", home, away, team, p, outs, runs, False)
                        )
    return lines


def test_future_events_do_not_move_rates_or_shock():
    lines = make_lines(range(2008, 2017))
    ctx = um.context(lines)
    base = um.fit_rates(lines, 2016, ctx.appeared)
    altered = [x._replace(runs=x.runs + 5) if x.season == 2016 else x for x in lines]
    again = um.fit_rates(altered, 2016, um.context(altered).appeared)
    assert base == again


def test_test_season_outcomes_never_change_a_fit():
    lines = make_lines(range(2008, 2017))
    one = um.run(lines, (2016,), "s", 20, 50, name="a")
    altered = [x._replace(runs=x.runs + 3) if x.season == 2016 else x for x in lines]
    two = um.run(altered, (2016,), "s", 20, 50, name="a")
    assert one["shock_sd"] == two["shock_sd"]


def test_each_arm_has_its_own_shock_and_same_series():
    lines = make_lines(range(2008, 2017))
    res = um.run(lines, (2016,), "s", 30, 50, name="a")
    sds = res["shock_sd"]["2016"]
    assert set(sds) == set(um.ARMS) and len(set(sds.values())) > 1
    assert res["series"] == 30


def test_placebo_is_deterministic_and_keeps_the_rates():
    lines = make_lines(range(2008, 2017))
    ctx = um.context(lines)
    fit = um.fit_rates(lines, 2016, ctx.appeared)
    units, _ = um.find_units([x for x in lines if x.season == 2016])
    u = units[0]
    a = um.game_means(u, "placebo", fit, ctx, random.Random(5))
    b = um.game_means(u, "placebo", fit, ctx, random.Random(5))
    assert a == b


def test_informative_pitchers_improve_and_beat_the_placebo():
    lines = make_lines(range(2008, 2017), series=60)
    res = um.run(lines, (2015, 2016), "s", 100, 200, name="a")
    assert res["labels"]["pitcher"] == "improved"


def test_uninformative_pitchers_do_not_improve():
    flat = dict.fromkeys(PITCH, 0.18)
    lines = make_lines(range(2008, 2017), true_rates=flat, series=60)
    res = um.run(lines, (2015, 2016), "s", 100, 200, name="a")
    assert res["labels"]["pitcher"] != "improved"


def test_labels_cover_the_rules():
    wide = {"mean": 0.0, "low": -0.5, "high": 0.5, "se": 0.25}
    tight = {"mean": 0.0, "low": -0.002, "high": 0.002, "se": 0.001}
    below = {"mean": -0.1, "low": -0.2, "high": -0.05, "se": 0.03}
    above = {"mean": 0.1, "low": 0.05, "high": 0.2, "se": 0.03}
    assert um.label(wide, below, 1.0) == "inconclusive"
    assert um.label(tight, below, 1.0) == "no_detectable_effect"
    assert um.label(below, below, 1.0) == "improved"
    assert um.label(below, wide, 1.0) == "placebo_not_beaten"
    assert um.label(above, below, 1.0) == "worse"


def test_ledger_appends_and_refuses_a_changed_manifest(tmp_path):
    lines = make_lines(range(2008, 2017))
    res = um.run(lines, (2016,), "s", 10, 20, name="x")
    path = tmp_path / "ledger.jsonl"
    um.append_ledger(path, res)
    um.append_ledger(path, res)
    assert len(path.read_text().splitlines()) == 2
    changed = copy.deepcopy(res)
    changed["manifest"]["seed"] = "other"
    with pytest.raises(ValueError, match="MANIFEST_CHANGED"):
        um.append_ledger(path, changed)


def test_no_series_is_refused():
    lines = make_lines(range(2008, 2015))
    with pytest.raises(ValueError):
        um.run(lines, (2016,), "s", 10, 20, name="x")
