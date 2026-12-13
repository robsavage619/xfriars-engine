"""Canary: planted club-level values must not reach a candidate, and a swallowed refusal shows."""

from __future__ import annotations

import contextlib
import json
from typing import Any

import duckdb
import pytest

from padres_analytics.detect.discovery import discover_metrics
from padres_analytics.detect.hypothesis.spec import HypothesisSpec
from padres_analytics.detect.hypothesis.validate import validate
from padres_analytics.storage.history import create_views
from padres_analytics.storage.schemas import initialize

PLANTED = (4321, 8765, 31415)  # club totals that only a team sum can produce
WITHHELD = "withheld"


class RecordingConnection:
    """Proxy for a DuckDB connection (a C extension, so it can't be subclassed).

    ``execute`` records any withholding error before re-raising it, so a detector's
    ``except Exception`` can't hide a refusal, and returns the proxy so chained calls such as
    ``conn.execute(...).fetchall()`` stay inside it. A ``conn.sql()`` relation raises only at
    fetch and is not covered; no detect/ module calls it today.
    """

    def __init__(self, conn: duckdb.DuckDBPyConnection) -> None:
        self._conn = conn
        self.hits: list[str] = []

    def execute(self, sql: str, *args: Any) -> RecordingConnection:
        try:
            self._conn.execute(sql, *args)
        except duckdb.Error as exc:
            if WITHHELD in str(exc):
                self.hits.append(sql)
            raise
        return self

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)


@pytest.fixture
def proxy() -> RecordingConnection:
    c = duckdb.connect(":memory:")
    initialize(c)
    c.execute(
        "INSERT INTO lahman_teams "
        "(yearID, lgID, teamID, franchID, teamIDretro, name, G, W, L, R, RA) "
        "VALUES (1935, 'NNL', 'KCM', 'KCM', 'KCM', 'Monarchs', 80, 4321, 10, 8765, 31415), "
        "(1950, 'NL', 'SDN', 'SDN', 'SDN', 'Padres', 154, 70, 84, 600, 700)"
    )
    c.execute(
        "INSERT INTO statcast_batter_percentile_ranks (player_id, player_name, year, xwoba) "
        "VALUES (1, 'X', 2026, 91)"
    )
    create_views(c, temporary=True)
    return RecordingConnection(c)


def test_a_club_sum_over_the_withheld_rows_is_refused_and_recorded(
    proxy: RecordingConnection,
) -> None:
    with pytest.raises(duckdb.Error, match=WITHHELD):
        proxy.execute("SELECT sum(W) FROM team_seasons").fetchall()
    assert proxy.hits == ["SELECT sum(W) FROM team_seasons"]


def test_a_swallowed_refusal_is_still_recorded(proxy: RecordingConnection) -> None:
    with contextlib.suppress(Exception):  # the handler pattern the canary has to see through
        proxy.execute("SELECT max(R) FROM team_seasons").fetchall()
    assert len(proxy.hits) == 1


@pytest.mark.parametrize("table", ["lahman_teams", "team_seasons", "games", "retrosheet_events"])
def test_the_hypothesis_path_never_reaches_a_history_table(
    proxy: RecordingConnection, table: str
) -> None:
    spec = HypothesisSpec.model_validate(
        {"id": "t", "label": "T", "rationale": "x", "table": table, "value_col": "W"}
    )
    assert validate(proxy, spec).code == "denied_table"  # type: ignore[arg-type]
    assert proxy.hits == []


def test_discovery_yields_no_planted_club_value(proxy: RecordingConnection) -> None:
    metrics = discover_metrics(proxy)  # type: ignore[arg-type]
    blob = json.dumps([m.model_dump() if hasattr(m, "model_dump") else str(m) for m in metrics])
    assert not any(str(v) in blob for v in PLANTED)
    assert all(not m.table.startswith(("lahman_", "negro_league_")) for m in metrics)
    assert proxy.hits == []
