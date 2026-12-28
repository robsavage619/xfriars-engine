"""One detector list for the CLI and the Studio, with the same execution rules."""

from __future__ import annotations

import subprocess
import sys
from datetime import date

import duckdb
import pytest

from padres_analytics.detect import base, inventory


def test_a_fresh_process_sees_every_detector_the_cli_does() -> None:
    code = "from padres_analytics.detect import inventory\nprint(' '.join(inventory.standing()))"
    cold = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    names = cold.stdout.split()
    assert {"weak_contact_hits", "trade_war_balance", "cold_streak"} <= set(names)
    assert names == inventory.standing()  # the same after this process has imported everything


def test_the_scanner_and_hypotheses_stay_on_their_own_paths() -> None:
    inventory.load()
    assert {"scan", "hypothesis"} <= set(base.all_detectors())
    assert not {"scan", "hypothesis"} & set(inventory.standing())


def test_one_broken_detector_does_not_stop_the_rest(
    padres_db: duckdb.DuckDBPyConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Stub:
        def __init__(self, name: str) -> None:
            self.name = name

        def run(self, conn: duckdb.DuckDBPyConnection, as_of: date) -> list:
            if self.name == "bad":
                raise RuntimeError("boom")
            return []

    monkeypatch.setattr(base, "_REGISTRY", {n: Stub(n) for n in ("after", "bad")})
    monkeypatch.setattr(inventory, "standing", lambda: ["bad", "after"])
    outcomes = inventory.run_standing(padres_db, date(2026, 7, 5))
    assert [(o.name, o.error) for o in outcomes] == [("bad", "boom"), ("after", None)]
    sources = [r[0] for r in padres_db.execute("SELECT source FROM ingest_runs").fetchall()]
    assert "detect/after" in sources  # an empty run is still recorded under its own name
