"""The development seasons hold what they claim, measured by the engine's own exporter."""

from __future__ import annotations

from pathlib import Path

import duckdb
import numpy as np
import pytest

from padres_analytics.export import turnaround
from padres_analytics.storage.schemas import initialize
from tests.worlds import SEASON, Truth, build_world

ROWS = "SELECT * EXCLUDE (bat_speed, ingested_at) FROM statcast_batter_pitches ORDER BY ALL"


def _world(kind: str, seed: int, **kw: bool) -> tuple[duckdb.DuckDBPyConnection, Truth]:
    conn = duckdb.connect()
    initialize(conn)
    return conn, build_world(conn, kind, seed, **kw)


def _moves(kind: str, tmp_path: Path) -> dict[str, float]:
    got = []
    for seed in range(2):
        conn, truth = _world(kind, seed)
        rec = turnaround.export_turnaround(conn, SEASON, truth.last_before, tmp_path)
        c, who = rec.change, rec.composition
        got.append([
            c["runs_per_game"].padres.value, 1000 * c["woba"].padres.value,
            1000 * c["xwoba"].padres.value, 1000 * who.same_hitters.value,
        ])  # fmt: skip
    return dict(zip(("runs", "woba", "xwoba", "same"), np.mean(got, 0).tolist(), strict=True))


@pytest.fixture(autouse=True)
def _quick(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, reps in (("SEARCH_REPS", 49), ("REPS", 50), ("BREAK_REPS", 20)):
        monkeypatch.setattr(turnaround, name, reps)


def test_each_world_moves_what_it_claims_and_nothing_else(tmp_path: Path) -> None:
    level = _moves("null", tmp_path)

    def net(kind: str) -> dict[str, float]:
        return {k: v - level[k] for k, v in _moves(kind, tmp_path).items()}

    for kind in ("skill", "opponent", "park", "results", "sequencing", "new_hitters"):
        assert 0.6 < net(kind)["runs"] < 2.2, kind
    assert abs(_moves("opposed", tmp_path)["runs"]) < 0.6
    assert net("results")["xwoba"] < 15 < net("results")["woba"]
    assert abs(net("sequencing")["woba"]) < 3  # runs moved without the events
    assert net("definition")["xwoba"] > 25 and abs(net("definition")["woba"]) < 1
    assert net("new_hitters")["woba"] > 25 and abs(net("new_hitters")["same"]) < 12


def test_a_definition_change_leaves_the_league_total_alone() -> None:
    q = "SELECT avg(estimated_woba) FROM statcast_batted_balls"
    before, after = (_world(k, 3)[0].execute(q).fetchone() for k in ("null", "definition"))
    assert before and after and before[0] == pytest.approx(after[0], abs=1e-9)


def test_twins_are_identical_until_bat_speed_is_shown() -> None:
    a, b = _world("twin_skill", 5)[0], _world("twin_soft_pitching", 5)[0]
    assert a.execute(ROWS).fetchall() == b.execute(ROWS).fetchall()
    q = "SELECT count(bat_speed) FROM statcast_batter_pitches"
    assert a.execute(q).fetchone() == b.execute(q).fetchone() == (0,)
    q = "SELECT avg(bat_speed) FROM statcast_batter_pitches WHERE batter_id < 1006"
    shown = [_world(k, 5, bat_speed=True)[0].execute(q).fetchone() for k in
             ("twin_skill", "twin_soft_pitching")]  # fmt: skip
    assert shown[0] and shown[1] and shown[0][0] - shown[1][0] > 0.4
