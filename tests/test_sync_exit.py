"""``pad sync`` names every step that failed and exits non-zero."""

from __future__ import annotations

from contextlib import nullcontext
from datetime import date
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


def test_the_league_pitch_step_stops_at_the_last_stored_game(
    padres_db: duckdb.DuckDBPyConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A winter sync must not ask Savant for months of empty days."""
    import pandas as pd

    from padres_analytics.ingest.sync import _league_pitches

    padres_db.execute(
        "INSERT INTO game_schedule (game_pk, season, game_date, game_type, status) "
        "VALUES (1, 2026, '2026-04-10', 'R', 'F')"
    )
    padres_db.execute(
        "INSERT INTO statcast_all_pitches (game_date, game_pk, at_bat_number, pitch_number) "
        "VALUES ('2026-04-09', 1, 1, 1)"
    )
    asked: list[date] = []
    monkeypatch.setattr(
        "padres_analytics.ingest.league_append._fetch_day",
        lambda day: asked.append(day) or pd.DataFrame(),
    )
    out = _league_pitches(padres_db, 2026)
    assert [d.isoformat() for d in asked] == [
        "2026-04-06", "2026-04-07", "2026-04-08", "2026-04-09", "2026-04-10",
    ]  # fmt: skip
    assert out.startswith("0 rows") and "5 empty days" in out
