"""The reload verbs fail loudly instead of writing nothing and exiting 0."""

from __future__ import annotations

from contextlib import nullcontext
from datetime import date

import pytest
from typer.testing import CliRunner

from padres_analytics import cli
from padres_analytics.ingest import mlb_api, statcast_events
from padres_analytics.storage import db


@pytest.fixture()
def cli_db(padres_db, monkeypatch):
    monkeypatch.setattr(db, "connect", lambda *a, **kw: nullcontext(padres_db))
    return padres_db


def test_league_events_without_a_leaderboard_fails(cli_db) -> None:
    with pytest.raises(RuntimeError, match="pad ingest statcast"):
        statcast_events.ingest_league_events(cli_db, 2026)
    result = CliRunner().invoke(cli.app, ["ingest", "league-events", "--season", "2026"])
    assert result.exit_code != 0


def test_league_pitching_covers_every_team_and_season(cli_db, monkeypatch) -> None:
    calls: list[tuple[int, int]] = []

    def _fake(conn, start, end, team_id, stints):
        calls.append((start, team_id))
        return 0 if (start, team_id) == (2011, 2) and fail else 3

    monkeypatch.setattr(mlb_api, "league_team_ids", lambda _c: [1, 2])
    monkeypatch.setattr(mlb_api, "ingest_pitcher_seasons", _fake)
    args = ["ingest", "league-pitching", "--start", "2010", "--end", "2011"]
    args += ["--delay", "0"]

    fail = False
    assert CliRunner().invoke(cli.app, args).exit_code == 0
    assert calls == [(2010, 1), (2010, 2), (2011, 1), (2011, 2)]
    fail = True
    assert CliRunner().invoke(cli.app, args).exit_code != 0
    monkeypatch.setattr(mlb_api, "league_team_ids", lambda _c: [])
    assert CliRunner().invoke(cli.app, args).exit_code != 0


def test_league_windows_end_at_the_last_game(cli_db, monkeypatch) -> None:
    seen: list[date] = []
    cli_db.execute(
        "INSERT INTO game_schedule (game_pk, season, game_date) VALUES (1, 2026, DATE '2026-09-27')"
    )
    monkeypatch.setattr(
        mlb_api, "ingest_league_windows", lambda c, s, as_of, d: seen.append(as_of) or 5
    )
    args = ["ingest", "league-windows", "--season", "2026"]
    assert CliRunner().invoke(cli.app, args).exit_code == 0
    assert seen == [date(2026, 9, 27)]
    monkeypatch.setattr(mlb_api, "ingest_league_windows", lambda *a: 0)
    assert CliRunner().invoke(cli.app, args).exit_code != 0
