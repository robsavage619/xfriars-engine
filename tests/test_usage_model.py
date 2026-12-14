from __future__ import annotations

import copy
import random

import duckdb
import pytest

from padres_analytics.storage.schemas import initialize
from padres_analytics.study import calibration_table as ct
from padres_analytics.study import usage_model as um
from padres_analytics.study.calibration_table import Line

TEAMS = ["AAA", "BBB", "CCC", "DDD"]
PITCH = [f"r{i}" for i in range(12)]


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


def resp_of(lines):
    return {(x.game_id, x.pit): x.runs for x in lines}


@pytest.fixture
def db(tmp_path):
    conn = duckdb.connect(str(tmp_path / "t.db"))
    initialize(conn)
    conn.execute(
        "INSERT INTO retrosheet_game_logs (game_date, season, source_file, h_team, game_number) "
        "VALUES ('2021-04-05', 2021, '2021', 'AAA', 0)"
    )
    yield conn
    conn.close()


def event(conn, pit, runs, run1_resp=None, run1_dest=None, bat_dest=None, resp="B"):
    conn.execute(
        "INSERT INTO retrosheet_events (GAME_ID, season, HOME_TEAM_ID, AWAY_TEAM_ID, FLD_TEAM_ID, "
        "PIT_ID, RESP_PIT_ID, BAT_DEST_ID, RUN1_RESP_PIT_ID, RUN1_DEST_ID, EVENT_RUNS_CT) "
        "VALUES ('AAA202104050', 2021, 'AAA', 'BBB', 'AAA', ?, ?, ?, ?, ?, ?)",
        [pit, resp, bat_dest, run1_resp, run1_dest, runs],
    )


def test_inherited_runner_is_charged_to_the_pitcher_who_left_him(db):
    event(db, "B", 1, run1_resp="A", run1_dest=4)
    out = ct.load_responsible(db, (2021,))
    assert out == {("AAA202104050", "A"): 1}


def test_batter_run_goes_to_the_responsible_pitcher(db):
    event(db, "B", 1, bat_dest=4)
    assert ct.load_responsible(db, (2021,)) == {("AAA202104050", "B"): 1}


def test_totals_gate_aborts_when_runs_go_unattributed(db):
    event(db, "B", 2, bat_dest=4)
    with pytest.raises(ValueError, match="RESPONSIBLE_MISMATCH"):
        ct.load_responsible(db, (2021,))


def test_equal_responsible_rates_give_the_league_mean():
    lines = make_lines(range(2008, 2017))
    resp = {(x.game_id, x.pit): 0 for x in lines}
    for x in lines:
        if not x.starter:
            resp[(x.game_id, x.pit)] = x.outs // 3
    fit, _ = um.fit_responsible(lines, 2016, resp, 150)
    rates = list(fit.rates.values())
    assert max(rates) - min(rates) < 0.02


def test_slope_recovers_one_and_zero():
    x = [i / 10 for i in range(-20, 21)]
    assert um.slope(x, x) == pytest.approx(1.0)
    assert um.slope(x, [0.5] * len(x)) == pytest.approx(0.0)


def test_responsible_run_informative_and_flat():
    lines = make_lines(range(2008, 2017), series=60)
    hot = um.run_responsible(lines, resp_of(lines), (2015, 2016), "s", 100, 100)
    assert hot["slope"]["low"] > 0
    flat = make_lines(range(2008, 2017), true_rates=dict.fromkeys(PITCH, 0.18), series=60)
    cold = um.run_responsible(flat, resp_of(flat), (2015, 2016), "s", 100, 100)
    assert cold["labels"][um.PRIMARY] != "information_detected"


def test_responsible_labels():
    ok = {"b": 1.0, "low": 0.5, "high": 1.5}
    zero = {"b": 0.0, "low": -0.3, "high": 0.3}
    win = {"mean": -0.1, "low": -0.2, "high": -0.05, "se": 0.03}
    lose = {"mean": 0.0, "low": -0.1, "high": 0.1, "se": 0.05}
    assert um.responsible_label(ok, 0.1, win, 0.05) == "information_detected"
    assert um.responsible_label(zero, 0.1, lose, 0.05) == "no_decision_sized_information"
    assert um.responsible_label(zero, 0.5, lose, 0.05) == "inconclusive"


def test_windows_that_disagree_are_inconclusive():
    primary = {"slope": {"b": 0.8}, "labels": {um.PRIMARY: "information_detected"}}
    same = {"slope": {"b": 0.2}}
    opposite = {"slope": {"b": -0.2}}
    assert um.reconcile(primary, [same]) == "information_detected"
    assert um.reconcile(primary, [same, opposite]) == "inconclusive"


def test_responsible_manifest_changes_are_refused(tmp_path):
    lines = make_lines(range(2008, 2017))
    res = um.run_responsible(lines, resp_of(lines), (2016,), "s", 10, 20, name="r")
    path = tmp_path / "ledger.jsonl"
    um.append_ledger(path, res)
    changed = copy.deepcopy(res)
    changed["manifest"]["decision_threshold_runs"] = 0.5
    with pytest.raises(ValueError, match="MANIFEST_CHANGED"):
        um.append_ledger(path, changed)


def team_world(seasons, within, series=60, seed=3):
    """Pitchers belong to one team. `within` true rates per pitcher index, else team level only."""
    rng = random.Random(seed)
    team_rate = {"AAA": 0.06, "BBB": 0.10, "CCC": 0.28, "DDD": 0.32}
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
                    for p in rng.sample(range(6), 3):
                        rate = team_rate[team] + (within[p] if within else 0.0)
                        outs = rng.choice([3, 3, 6])
                        runs = sum(rng.random() < rate for _ in range(outs * 2)) // 2
                        lines.append(
                            Line(
                                gid,
                                season,
                                d,
                                "0",
                                home,
                                away,
                                team,
                                f"{team}{p}",
                                outs,
                                runs,
                                False,
                            )
                        )
    return lines


def test_within_slope_ignores_team_context_and_finds_real_differences():
    flat = team_world(range(2008, 2017), None)
    res = um.run_within(flat, resp_of(flat), (2015, 2016), "s", 120)
    assert res["slope"]["low"] <= 0 <= res["slope"]["high"]
    real = team_world(range(2008, 2017), [-0.12, -0.06, 0.0, 0.0, 0.06, 0.12])
    res = um.run_within(real, resp_of(real), (2015, 2016), "s", 120)
    assert res["slope"]["low"] > 0


def test_within_slope_is_shift_invariant():
    lines = make_lines(range(2008, 2017))
    ctx = um.context(lines)
    fit, _ = um.fit_responsible(lines, 2016, resp_of(lines), 600)
    units, _ = um.find_units([x for x in lines if x.season == 2016])
    base = um.pooled_slope(um.within_data(units, fit, ctx)[0])
    shifted = fit._replace(
        rates={p: r + 0.1 for p, r in fit.rates.items()}, league=fit.league + 0.1
    )
    assert um.pooled_slope(um.within_data(units, shifted, ctx)[0]) == pytest.approx(base)


def test_ceiling_message_and_labels():
    lines = make_lines(range(2008, 2017))
    res = um.run_within(lines, resp_of(lines), (2016,), "s", 30, threshold=10.0)
    assert "no calibration of these rates can reach it" in res["ceiling"]
    assert res["note"]
    ok = {"b": 1.0, "low": 0.5, "high": 1.5}
    zero = {"b": 0.0, "low": -0.3, "high": 0.3}
    assert um.within_label(ok, 0.01, 0.05) == "association_detected"
    assert um.within_label(zero, 0.01, 0.05) == "none_detected_bounded"
    assert um.within_label(zero, 0.5, 0.05) == "inconclusive"


def test_within_manifest_changes_are_refused(tmp_path):
    lines = make_lines(range(2008, 2017))
    res = um.run_within(lines, resp_of(lines), (2016,), "s", 20, name="w")
    path = tmp_path / "ledger.jsonl"
    um.append_ledger(path, res)
    changed = copy.deepcopy(res)
    changed["manifest"]["decision_threshold_runs"] = 0.5
    with pytest.raises(ValueError, match="MANIFEST_CHANGED"):
        um.append_ledger(path, changed)


STATE_A = (-4, 8, 1)
STATE_B = (4, 9, 0)


def state_world(seasons, effect=None, series=80, seed=5):
    """State steers usage: group A pitchers enter bad states and runs follow the state."""
    rng = random.Random(seed)
    lines = []
    entries = {}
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
                    group = rng.choice("AB")
                    pool = range(3) if group == "A" else range(3, 6)
                    for p in rng.sample(list(pool), 2):
                        pit = f"{team}{p}"
                        rate = (0.30 if group == "A" else 0.08) + (effect[p] if effect else 0.0)
                        outs = rng.choice([3, 3, 6])
                        runs = sum(rng.random() < rate for _ in range(outs * 2)) // 2
                        lines.append(
                            Line(gid, season, d, "0", home, away, team, pit, outs, runs, False)
                        )
                        entries[(gid, pit)] = STATE_A if group == "A" else STATE_B
    return lines, entries


def test_state_control_removes_selection_but_keeps_real_differences():
    lines, entries = state_world(range(2008, 2017))
    res = um.run_state(lines, resp_of(lines), entries, (2015, 2016), "s", 150)
    assert res["raw_slope"]["low"] > 0
    assert res["slope"]["low"] <= 0 <= res["slope"]["high"]
    lines, entries = state_world(range(2008, 2017), effect=[-0.1, 0.0, 0.1, -0.1, 0.0, 0.1])
    res = um.run_state(lines, resp_of(lines), entries, (2015, 2016), "s", 150)
    assert res["slope"]["low"] > 0
    assert res["attenuation"]["b"] < 1


def test_state_labels():
    ok = {"b": 1.0, "low": 0.5, "high": 1.5}
    zero = {"b": 0.0, "low": -0.3, "high": 0.3}
    assert um.state_label(ok, 0.07, 0.05) == "association_survives_state"
    assert um.state_label(zero, 0.01, 0.05) == "explained_by_state"
    assert um.state_label(zero, 0.5, 0.05) == "inconclusive"


def test_state_buckets():
    assert um.state_key((-5, 3, 0)) == (0, 0, 0)
    assert um.state_key((-1, 7, 1)) == (1, 1, 1)
    assert um.state_key((0, 8, 0)) == (2, 2, 0)
    assert um.state_key((2, 9, 1)) == (3, 3, 1)
    assert um.state_key((5, 12, 0)) == (4, 3, 0)


def test_state_manifest_changes_are_refused(tmp_path):
    lines, entries = state_world(range(2008, 2017), series=20)
    res = um.run_state(lines, resp_of(lines), entries, (2016,), "s", 10, name="st")
    path = tmp_path / "ledger.jsonl"
    um.append_ledger(path, res)
    changed = copy.deepcopy(res)
    changed["manifest"]["decision_threshold_runs"] = 0.5
    with pytest.raises(ValueError, match="MANIFEST_CHANGED"):
        um.append_ledger(path, changed)


def entry_event(conn, pit, event_id, inn, bat_home, away, home, bases=0):
    conn.execute(
        "INSERT INTO retrosheet_events (GAME_ID, season, HOME_TEAM_ID, AWAY_TEAM_ID, FLD_TEAM_ID, "
        "PIT_ID, EVENT_ID, INN_CT, BAT_HOME_ID, AWAY_SCORE_CT, HOME_SCORE_CT, START_BASES_CD) "
        "VALUES ('AAA202104050', 2021, 'AAA', 'BBB', 'AAA', ?, ?, ?, ?, ?, ?, ?)",
        [pit, event_id, inn, bat_home, away, home, bases],
    )


def test_entry_state_sign_inning_and_first_event_only(db):
    entry_event(db, "H", 1, 8, 0, 3, 5, bases=2)
    entry_event(db, "H", 2, 8, 0, 3, 6)
    entry_event(db, "A", 3, 9, 1, 5, 3, bases=0)
    out = ct.load_entries(db, (2021,))
    assert out[("AAA202104050", "H")] == (2, 8, 1)
    assert out[("AAA202104050", "A")] == (2, 9, 0)
    entry_event(db, "Z", 4, 7, 0, 5, 3)
    assert ct.load_entries(db, (2021,))[("AAA202104050", "Z")][0] == -2
