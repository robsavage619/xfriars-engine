from __future__ import annotations

import copy
import json
import math
from datetime import UTC, datetime
from pathlib import Path
from statistics import fmean

import duckdb
import pytest
from typer.testing import CliRunner

from padres_analytics.cli import app
from padres_analytics.storage.schemas import initialize
from padres_analytics.study import bullpen, calibrate, series
from padres_analytics.study.registry import register
from padres_analytics.study.replay import decide

POLICY = {"id": "p1", "minimum": 0.5, "max_downside": 3, "percent": 10}
EXPIRES = "2026-06-09T23:00:00Z"
PIDS = (11, 12, 13, 14)


def packet(states=None, complete=True):
    states = states or {}
    return {
        "as_of": "2026-06-09T16:00:00Z",
        "complete": complete,
        "pitchers": list(PIDS),
        "schedule": [{"game_pk": 900 + i, "date": "2026-06-10"} for i in range(3)],
        "workload": {str(p): {"consecutive_days": 0} for p in PIDS},
        "availability": {str(p): {"state": states.get(p, "confirmed_available")} for p in PIDS},
    }


def model(rates=(0.2, 0.4, 0.6, 1.2), sd=0.2, shock=0.1, cap=6):
    return {
        "version": 1,
        "provenance": "synthetic fixture",
        "rates": {str(p): {"rate": r, "rate_sd": sd} for p, r in zip(PIDS, rates, strict=True)},
        "fatigue": {"0": 1.0, "1": 1.05, "2": 1.15, "3": 1.3},
        "slots": [
            {"id": "s7", "leverage": 1.0, "weight": 1},
            {"id": "s8", "leverage": 1.2, "weight": 1},
            {"id": "s9", "leverage": 1.5, "weight": 1},
        ],
        "demand": [6, 9, 12],
        "max_outs": {str(p): cap for p in PIDS},
        "game_shock_sd": shock,
        "scenarios": {
            "base": {"demand_multiplier": 1.0, "rate_multiplier": 1.0, "fatigue_multiplier": 1.0},
            "heavy_use": {
                "demand_multiplier": 1.3,
                "rate_multiplier": 1.0,
                "fatigue_multiplier": 2.0,
            },
        },
    }


def amap(s7, s8, s9, fb=()):
    return {
        slot: {"pitcher": p, "fallback": list(fb)}
        for slot, p in (("s7", s7), ("s8", s8), ("s9", s9))
    }


def options(**challengers):
    return {"hold": amap(13, 12, 14), "challengers": challengers or {"swap": amap(14, 12, 13)}}


def models(m=None):
    return series.load_model(json.dumps(m or model()))


def runs(assign, scen="base", draws=200, seed="s", m=None, pk=None):
    mdl = models(m)
    opts = series.load_options(json.dumps(assign), mdl)
    maps = {"hold": opts.hold, **opts.challengers}
    return series.run(pk or packet(), mdl, maps, scen, draws, seed)


def build(m=None, assign=None, pk=None, draws=100, seed="s"):
    pk_bytes = bullpen.canonical(pk or packet())
    return series.replay_input(
        packet_bytes=pk_bytes,
        model_raw=json.dumps(m or model()),
        options_raw=json.dumps(assign or options()),
        policy=POLICY,
        draws=draws,
        seed=seed,
        case_id="sim",
        mode="synthetic",
        expires=EXPIRES,
    )


def test_identical_actions_have_zero_gain():
    same = options(twin={k: dict(v, fallback=[11]) for k, v in amap(13, 12, 14).items()})
    out = runs(same)
    assert out["twin"] == out["hold"]


def test_options_share_variates_and_are_independent_of_each_other():
    one = runs(options())
    two = runs(options(swap=amap(14, 12, 13), other=amap(11, 12, 14)))
    assert one["swap"] == two["swap"] and one["hold"] == two["hold"]
    assert runs(options()) == one


def test_outs_are_conserved_or_the_run_stops():
    tight = model(cap=3)
    with pytest.raises(ValueError, match="UNALLOCATED/hold/base"):
        runs(options(), m=tight)
    spill = {
        "hold": amap(13, 12, 14, fb=(11,)),
        "challengers": {"x": amap(14, 14, 14, fb=(11, 12))},
    }
    assert len(runs(spill, m=model(cap=4))["x"]) == 200


def test_bad_inputs_are_rejected():
    mdl = models()
    with pytest.raises(ValueError, match="equal or be named hold"):
        series.load_options(json.dumps({**options(), "challengers": {"a": amap(13, 12, 14)}}), mdl)
    with pytest.raises(ValueError, match="missing from the model"):
        series.load_options(json.dumps(options(a=amap(99, 12, 14))), mdl)
    with pytest.raises(ValueError, match="every slot"):
        series.load_options(json.dumps(options(a={"s7": {"pitcher": 11, "fallback": []}})), mdl)
    with pytest.raises(ValueError):
        series.load_model('{"version": 1, "version": 1}')
    with pytest.raises(ValueError):
        series.load_model(json.dumps({**model(), "extra": 1}))


def test_unknown_and_unavailable_pitchers_are_not_guessed():
    fresh = options(new=amap(11, 12, 14))
    result, _ = build(pk=packet({11: "unknown"}), assign=fresh)
    new = next(o for o in result["options"] if o["id"] == "new")
    assert new["eligibility"] == "unknown" and new["outcomes"] is None
    assert decide(json.dumps(result))["disposition"] == "defer"
    result, _ = build(pk=packet({11: "confirmed_unavailable"}), assign=fresh)
    assert next(o for o in result["options"] if o["id"] == "new")["eligibility"] == "no"
    with pytest.raises(ValueError, match="hold is unusable"):
        build(pk=packet({13: "confirmed_unavailable"}))


def test_incomplete_packet_blocks_the_replay():
    result, _ = build(pk=packet(complete=False))
    assert decide(json.dumps(result))["disposition"] == "blocked"


def test_output_is_reproducible_and_never_overwritten(tmp_path: Path):
    a, _ = build()
    b, _ = build()
    assert a == b
    out = tmp_path / "r.json"
    series.write_replay(out, a)
    series.write_replay(out, b)
    c, _ = build(seed="other")
    with pytest.raises(FileExistsError):
        series.write_replay(out, c)


def test_expiry_must_precede_the_first_game():
    with pytest.raises(ValueError, match="precede"):
        series.replay_input(
            packet_bytes=bullpen.canonical(packet()),
            model_raw=json.dumps(model()),
            options_raw=json.dumps(options()),
            policy=POLICY,
            draws=10,
            seed="s",
            case_id="sim",
            mode="synthetic",
            expires="2026-06-10T00:00:00Z",
        )


def test_more_draws_shrink_error_and_stabilize_the_ranking():
    far = options(good=amap(14, 12, 13), bad=amap(11, 13, 12))
    ranks = []
    for seed in range(6):
        out = runs(far, draws=2500, seed=f"k{seed}")
        gains = {
            k: fmean(a - b for a, b in zip(out["hold"], out[k], strict=True))
            for k in ("good", "bad")
        }
        ranks.append(sorted(gains, key=lambda k: gains[k]))
    assert all(r == ranks[0] for r in ranks)
    _, small = build(draws=200, assign=far)
    _, large = build(draws=1800, assign=far)
    ratio = small["options"]["good"]["base"]["mc_se"] / large["options"]["good"]["base"]["mc_se"]
    assert 2 < ratio < 4.5


def test_model_uncertainty_is_separate_from_run_noise():
    flat = model(sd=0.0, shock=0.0)
    _, diag = build(m=flat, draws=300)
    for scen in diag["options"]["swap"].values():
        assert scen["model_uncertainty_share"] == 0.0
    result, _ = build(m=flat, draws=300)
    assert len(set(result["options"][0]["outcomes"]["base"])) > 1
    _, noisy = build(m=model(sd=0.6, shock=0.3), draws=600)
    assert noisy["options"]["swap"]["base"]["model_uncertainty_share"] > 0


def test_replay_input_passes_replay_and_registry(tmp_path: Path):
    result, _ = build()
    out = tmp_path / "r.json"
    series.write_replay(out, result)
    assert decide(out.read_text())["publishable"] is False
    conn = duckdb.connect(str(tmp_path / "d.db"))
    initialize(conn)
    _, disposition = register(conn, out.read_text(), now=datetime(2026, 6, 9, 17, tzinfo=UTC))
    assert disposition in {"prefer", "hold", "defer"}
    conn.close()


def make_table(tmp_path, truth, n=40):
    mdl = models(truth)
    rows = []
    for i in range(n):
        mapping = amap(13, 12, 14) if i % 2 else amap(14, 12, 13)
        packet_path = tmp_path / "pk.json"
        packet_path.write_text(json.dumps(packet()))
        outs = [9, 9, 9]
        actual = series.run(
            packet(),
            mdl,
            {"a": {k: series.Assignment.model_validate(v) for k, v in mapping.items()}},
            "base",
            1,
            f"truth/{i}",
            demand_override=outs,
        )["a"][0]
        rows.append(
            {
                "date": f"2026-04-{i + 1:02d}" if i < 28 else f"2026-05-{i - 27:02d}",
                "packet": "pk.json",
                "assignment": mapping,
                "outs_by_game": outs,
                "actual_runs": actual,
            }
        )
    return {
        "minimum_series": 20,
        "league_rate": 0.6,
        "draws": 200,
        "seed": "cal",
        "bootstrap": {"seed": "b", "resamples": 400},
        "series": rows,
    }


def test_calibration_passes_on_its_own_data_and_fails_without_pitcher_information(tmp_path):
    truth = model(sd=0.1, shock=0.05)
    table = make_table(tmp_path, truth)
    ok = calibrate.calibrate(models(truth), table, tmp_path)
    assert ok["status"] == "passed" and ok["mean_diff"] < 0
    flat = model(rates=(0.6,) * 4, sd=0.0, shock=0.0)
    flat["slots"] = [dict(s, leverage=1.0) for s in flat["slots"]]
    flat["fatigue"] = dict.fromkeys(flat["fatigue"], 1.0)
    bad = calibrate.calibrate(models(flat), table, tmp_path)
    assert bad["status"] == "failed"
    short = copy.deepcopy(table)
    short["series"] = short["series"][:5]
    assert calibrate.calibrate(models(truth), short, tmp_path)["status"] == "insufficient"
    shuffled = copy.deepcopy(table)
    shuffled["series"].reverse()
    with pytest.raises(ValueError, match="sorted"):
        calibrate.calibrate(models(truth), shuffled, tmp_path)


def test_crps_known_values():
    assert calibrate.crps([3, 3, 3], 3) == 0
    assert math.isclose(calibrate.crps([0, 10], 5), 5 - 2.5)


def test_cli_simulate_and_errors(tmp_path: Path):
    files = {
        "packet.json": bullpen.canonical(packet()).decode(),
        "model.json": json.dumps(model()),
        "options.json": json.dumps(options()),
        "policy.json": json.dumps(POLICY),
    }
    for name, text in files.items():
        (tmp_path / name).write_text(text)
    args = [
        "study",
        "simulate",
        "--packet",
        str(tmp_path / "packet.json"),
        "--model",
        str(tmp_path / "model.json"),
        "--options",
        str(tmp_path / "options.json"),
        "--policy",
        str(tmp_path / "policy.json"),
        "--out",
        str(tmp_path / "r.json"),
        "--case",
        "c",
        "--expires",
        EXPIRES,
        "--seed",
        "s",
        "--draws",
        "50",
        "--diagnostics",
        str(tmp_path / "d.json"),
    ]
    run = CliRunner()
    assert run.invoke(app, args).exit_code == 0
    assert decide((tmp_path / "r.json").read_text())["case_id"] == "c"
    assert json.loads((tmp_path / "d.json").read_text())["draws"] == 50
    (tmp_path / "model.json").write_text(json.dumps({**model(), "extra": 1}))
    assert run.invoke(app, [*args[:-2], "--diagnostics", str(tmp_path / "d2.json")]).exit_code == 2


def _gap_packet(dates):
    pk = packet()
    pk["schedule"] = [{"game_pk": 900 + i, "date": d} for i, d in enumerate(dates)]
    return pk


def _fatigue_model():
    m = model(rates=(0.5, 0.5, 0.5, 0.5), sd=0.0, shock=0.0)
    m["demand"] = [9]
    m["fatigue"] = {"0": 1.0, "1": 1.0, "2": 3.0, "3": 3.0}
    return m


def test_v1_ignores_calendar_gaps_and_v2_resets_the_streak():
    mdl = models(_fatigue_model())
    maps = {"hold": series.load_options(json.dumps(options()), mdl).hold}
    near = _gap_packet(["2026-06-01", "2026-06-02", "2026-06-03"])
    far = _gap_packet(["2026-06-01", "2026-06-02", "2026-06-06"])

    def go(pk, aware):
        return series.run(pk, mdl, maps, "base", 300, "s", calendar_aware=aware)["hold"]

    assert go(near, False) == go(far, False)
    assert go(near, True) == go(near, False)
    assert fmean(go(far, True)) < fmean(go(near, True))


def test_doubleheader_adds_no_second_consecutive_date():
    m = _fatigue_model()
    m["fatigue"] = {"0": 1.0, "1": 2.0, "2": 4.0, "3": 4.0}
    mdl = models(m)
    maps = {"hold": series.load_options(json.dumps(options()), mdl).hold}
    dh = _gap_packet(["2026-06-01", "2026-06-01", "2026-06-02"])
    far = _gap_packet(["2026-06-01", "2026-06-01", "2026-06-05"])
    a = series.run(dh, mdl, maps, "base", 200, "s", calendar_aware=True)["hold"]
    b = series.run(far, mdl, maps, "base", 200, "s", calendar_aware=True)["hold"]
    v1 = series.run(dh, mdl, maps, "base", 200, "s")["hold"]
    assert fmean(a) > fmean(b)
    assert fmean(v1) > fmean(a)


def test_negative_rate_is_rejected_and_unknown_hold_defers_in_v2():
    m = model()
    m["fatigue"] = {"0": 1.0, "1": 0.5, "2": 0.5, "3": 0.5}
    m["scenarios"]["bad"] = {
        "demand_multiplier": 1.0,
        "rate_multiplier": 1.0,
        "fatigue_multiplier": 5.0,
    }
    pk = packet()
    pk["workload"] = {str(p): {"consecutive_days": 1} for p in PIDS}
    with pytest.raises(ValueError, match="NEGATIVE_RATE"):
        runs(options(), scen="bad", m=m, pk=pk, draws=5)
    with pytest.raises(ValueError, match="hold is unusable"):
        series.replay_input(
            packet_bytes=bullpen.canonical(packet({13: "unknown"})),
            model_raw=json.dumps(model()),
            options_raw=json.dumps(options()),
            policy=POLICY,
            draws=5,
            seed="s",
            case_id="sim",
            mode="synthetic",
            expires=EXPIRES,
            calendar_aware=True,
        )


def _cli_args(tmp_path: Path, *extra: str) -> list[str]:
    files = {
        "packet.json": bullpen.canonical(packet()).decode(),
        "model.json": json.dumps(model()),
        "options.json": json.dumps(options()),
        "policy.json": json.dumps(POLICY),
    }
    for name, text in files.items():
        (tmp_path / name).write_text(text)
    return [
        "study", "simulate",
        "--packet", str(tmp_path / "packet.json"), "--model", str(tmp_path / "model.json"),
        "--options", str(tmp_path / "options.json"), "--policy", str(tmp_path / "policy.json"),
        "--out", str(tmp_path / "r.json"), "--case", "c", "--expires", EXPIRES, "--seed", "s",
        "--draws", "50", "--diagnostics", str(tmp_path / "d.json"), *extra,
    ]  # fmt: skip


def test_cli_routes_to_the_calendar_aware_simulator_only_when_asked(tmp_path: Path):
    run = CliRunner()
    one, two = tmp_path / "one", tmp_path / "two"
    one.mkdir()
    two.mkdir()
    assert run.invoke(app, _cli_args(one)).exit_code == 0
    v1 = json.loads((one / "r.json").read_text())
    d1 = json.loads((one / "d.json").read_text())
    assert v1["model"].startswith(series.PREFIX) and d1["sim_version"] == 1
    assert run.invoke(app, _cli_args(two, "--sim-version", "2")).exit_code == 0
    v2 = json.loads((two / "r.json").read_text())
    d2 = json.loads((two / "d.json").read_text())
    assert v2["model"].startswith(series.PREFIX_V2) and d2["sim_version"] == 2
    assert not v1["model"].startswith(series.PREFIX_V2)
    bad = tmp_path / "bad"
    bad.mkdir()
    assert run.invoke(app, _cli_args(bad, "--sim-version", "3")).exit_code == 2


def test_diagnostics_say_what_the_run_is_and_what_the_fatigue_arithmetic_does_not_show(
    tmp_path: Path,
):
    run = CliRunner()
    run.invoke(app, _cli_args(tmp_path, "--sim-version", "2"))
    d = json.loads((tmp_path / "d.json").read_text())
    assert "pregame" in d["basis"] and "not realized" in d["basis"]
    assert "not an estimate of a physiological effect" in d["fatigue_note"]


def test_v2_inherits_a_starting_streak_and_a_rest_day_clears_it():
    mdl = models(_fatigue_model())
    maps = {"hold": series.load_options(json.dumps(options()), mdl).hold}

    def go(streak, dates):
        pk = _gap_packet(dates)
        pk["workload"] = {str(p): {"consecutive_days": streak} for p in PIDS}
        return fmean(series.run(pk, mdl, maps, "base", 200, "s", calendar_aware=True)["hold"])

    # The packet is dated 2026-06-09 and its streak ends the day before, so a game that
    # day inherits it and a game the day after already follows a rest day.
    assert go(2, ["2026-06-09"]) > go(0, ["2026-06-09"])
    assert go(2, ["2026-06-10"]) == go(0, ["2026-06-10"])
    assert go(2, ["2026-06-09", "2026-06-10"]) > go(0, ["2026-06-09", "2026-06-10"])
    assert go(2, ["2026-06-09", "2026-06-13"]) < go(2, ["2026-06-09", "2026-06-10"])
