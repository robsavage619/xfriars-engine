from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from padres_analytics.cli import app
from padres_analytics.study.replay import decide

EXAMPLE = Path(__file__).parents[1] / "openspec/changes/lab-decision-replay/example.json"


@pytest.fixture
def packet():
    return json.loads(EXAMPLE.read_text())


def test_private_replay_is_atomic_and_reproducible(tmp_path):
    out = tmp_path / "result.json"
    args = ["study", "replay", str(EXAMPLE), "--out", str(out)]
    runner = CliRunner()
    assert runner.invoke(app, args).exit_code == 0
    data = out.read_bytes()
    row = json.loads(data)
    assert row["selected"] == "swap" and not row["publishable"]
    assert "DOWNSIDE/stretch/base" in row["reasons"]
    assert [c["mean_gain"] for c in row["comparisons"]] == ["1.200000"] * 2 + ["0.600000"] * 2
    assert runner.invoke(app, args).exit_code == 0 and out.read_bytes() == data
    out.write_text("other")
    assert runner.invoke(app, args).exit_code != 0 and out.read_text() == "other"


def test_freeze_and_pairing(packet):
    packet["evidence"][0]["known_at"] = "2026-06-01T16:00:01Z"
    with pytest.raises(ValueError, match="known_at"):
        decide(json.dumps(packet))
    packet["evidence"][0]["known_at"] = packet["cutoff"]
    packet["draws"][0] = "d2"
    with pytest.raises(ValueError, match="distinct"):
        decide(json.dumps(packet))
    packet["draws"][0] = "d1"
    packet["options"][0]["outcomes"]["base"].pop()
    with pytest.raises(ValueError, match="unpaired"):
        decide(json.dumps(packet))


@pytest.mark.parametrize(
    "change", ["hash", "stale", "duplicate", "malformed", "nan", "numeric", "boolean"]
)
def test_malformed_or_stale(packet, change):
    if change == "stale":
        packet["evidence"][0]["valid_until"] = packet["decision_at"]
        assert decide(json.dumps(packet))["disposition"] == "blocked"
        return
    if change == "hash":
        packet["evidence"][0]["sha256"] = "bad"
    if change == "malformed":
        packet["options"][0]["eligibility"] = "no"
    if change == "nan":
        packet["policy"]["minimum"] = float("nan")
    if change == "numeric":
        packet["policy"]["minimum"] = "0.2"
    if change == "boolean":
        packet["version"] = True
    raw = json.dumps(packet)
    if change == "duplicate":
        raw = '{"version": 1,' + raw[1:]
    with pytest.raises(ValueError):
        decide(raw)


def test_evidence_precedes_eligibility(packet):
    for option in packet["options"][1:]:
        option.update(eligibility="no", outcomes=None)
    assert decide(json.dumps(packet))["selected"] == "hold"
    packet["options"][1]["eligibility"] = "unknown"
    assert decide(json.dumps(packet))["disposition"] == "defer"
    packet["options"][2]["evidence"] = ["missing"]
    packet["evidence"][0]["status"] = "not_run"
    assert decide(json.dumps(packet))["reasons"] == [
        "EVIDENCE_MISSING/missing",
        "EVIDENCE_NOT_RUN/roster",
    ]


def test_threshold_ties_and_reversals(packet):
    policy = packet["policy"]
    policy["minimum"] = 1.3
    assert decide(json.dumps(packet))["selected"] == "hold"
    policy["minimum"] = 0.6
    assert decide(json.dumps(packet))["selected"] == "swap"
    policy["max_downside"] = 2
    _, swap, stretch = packet["options"]
    stretch["outcomes"]["heavy_use"] = [8, 10, 11, 9, 14]
    assert decide(json.dumps(packet))["reasons"] == ["TIE"]
    stretch["outcomes"]["heavy_use"] = [8, 10, 11, 10, 13]
    swap["outcomes"]["heavy_use"] = [8, 10, 11, 9, 13]
    assert decide(json.dumps(packet))["reasons"] == ["REVERSAL"]


def test_second_order_statistic_and_draw_order(packet):
    packet["policy"]["percent"] = 21
    before = decide(json.dumps(packet))
    assert before["selected"] == "stretch"
    packet["draws"].reverse()
    for option in packet["options"]:
        for values in option["outcomes"].values():
            values.reverse()
    assert decide(json.dumps(packet))["comparisons"] == before["comparisons"]
