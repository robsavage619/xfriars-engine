"""``pad sync`` names every step that failed and exits non-zero."""

from __future__ import annotations

from contextlib import nullcontext
from typing import TYPE_CHECKING

from typer.testing import CliRunner

from padres_analytics import cli
from padres_analytics.ingest.sync import StepResult

if TYPE_CHECKING:
    import duckdb
    import pytest


def test_a_failed_sync_step_is_named_and_fails_the_run(
    padres_db: duckdb.DuckDBPyConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("padres_analytics.storage.db.connect", lambda **k: nullcontext(padres_db))
    monkeypatch.setattr(
        "padres_analytics.ingest.sync.run_sync",
        lambda conn, season: [
            StepResult("standings", True, "30"),
            StepResult("team-events", False, "pitch event source unreachable"),
        ],
    )

    result = CliRunner().invoke(cli.app, ["sync", "--season", "2026"])

    assert result.exit_code != 0
    assert "team-events: FAILED" in result.output
    assert "1 failed" in result.output
