"""The coverage gate on discover/story/daily, and prediction logging on daily."""

from __future__ import annotations

from contextlib import nullcontext
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from typer.testing import CliRunner

from padres_analytics import cli, daily, predict
from padres_analytics.detect import angles as angles_mod
from padres_analytics.detect.angles import Stat, StoryAngle
from padres_analytics.predict import log_predictions

if TYPE_CHECKING:
    import duckdb

_AS_OF = date(2026, 6, 19)


@pytest.fixture(autouse=True)
def _clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real date is the day these calls are made."""
    monkeypatch.setattr(predict, "_today", lambda: _AS_OF)


def _angle(pid: int) -> StoryAngle:
    return StoryAngle(
        key="pitcher_luck",
        subject=f"Arm {pid}",
        title="T",
        headline=f"Arm {pid} outruns his FIP.",
        thesis="t",
        direction="down",
        effect=2.5,
        reliability=0.4,
        interest=1.0,
        confidence="low",
        as_of=_AS_OF,
        subject_id=pid,
        stats=[
            Stat("pit_era", 1.96, "count", "ERA", 100),
            Stat("pit_fip", 4.49, "count", "FIP", 100),
        ],
    )


def _pitching(conn: duckdb.DuckDBPyConnection, players: int) -> None:
    conn.execute(
        "CREATE TABLE player_season_pitching (player_id INTEGER, player_name VARCHAR, "
        "team_id INTEGER, tbf INTEGER, season INTEGER, ingested_at TIMESTAMP, era VARCHAR)"
    )
    for club in range(30):
        for pid in range(players):
            conn.execute(
                "INSERT INTO player_season_pitching VALUES (?, 'P', ?, 300, 2026, ?, NULL)",
                [100 * club + pid, 135 if club == 0 else 1000 + club, _AS_OF],
            )


def _brief(
    conn: duckdb.DuckDBPyConnection, monkeypatch: pytest.MonkeyPatch, *pids: int
) -> daily.Briefing:
    monkeypatch.setattr(daily, "discover", lambda *a, **k: [_angle(p) for p in pids])
    monkeypatch.setattr(daily, "verify_angle", lambda *a: None)
    monkeypatch.setattr(daily, "check_coherence", lambda *a: [])
    monkeypatch.setattr(daily, "_run_hypothesis_cycle", lambda *a: [])
    return daily.run_briefing(
        conn, 2026, as_of=_AS_OF, out_dir=Path("x"), render_fn=lambda a, d, s: d / s
    )


@pytest.mark.parametrize("command", ["discover", "story"])
def test_cli_reports_and_refuses_an_unsupported_lens(
    command: str, padres_db: duckdb.DuckDBPyConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(angles_mod, "discover", lambda *a, **k: [_angle(1)])
    monkeypatch.setattr(cli, "_require_fresh", lambda *a: None)
    monkeypatch.setattr(cli, "_la_today", lambda: _AS_OF)
    monkeypatch.setattr("padres_analytics.storage.db.connect", lambda **k: nullcontext(padres_db))

    result = CliRunner().invoke(cli.app, [command, "--season", "2026"])

    assert result.exit_code != 0
    assert "pitching-luck unsupported" in result.output
    assert "Arm 1" not in result.output


def test_daily_refuses_and_reports_an_unsupported_lens(
    padres_db: duckdb.DuckDBPyConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    b = _brief(padres_db, monkeypatch, 1)

    assert b.story is None and b.logged == 0
    assert any("pitching-luck unsupported" in n for n in b.notes)


def test_daily_logs_every_call_once(
    padres_db: duckdb.DuckDBPyConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    _pitching(padres_db, 10)

    first = _brief(padres_db, monkeypatch, 1, 2)
    second = _brief(padres_db, monkeypatch, 1, 2)

    assert (first.logged, second.logged) == (2, 0)  # not only the chosen story
    assert first.scorecard["open"] == 2


def test_a_graded_call_is_not_relogged_on_unchanged_data(
    padres_db: duckdb.DuckDBPyConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    log_predictions(padres_db, [_angle(1)], 2026, as_of=_AS_OF)
    padres_db.execute("UPDATE predictions SET outcome = 'push'")
    monkeypatch.setattr(predict, "_today", lambda: date(2026, 8, 1))

    assert log_predictions(padres_db, [_angle(1)], 2026, as_of=date(2026, 8, 1)) == 0


def test_daily_logs_nothing_once_the_season_is_over(
    padres_db: duckdb.DuckDBPyConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    _pitching(padres_db, 10)
    monkeypatch.setattr(predict, "expected_through", lambda *a: date(2026, 6, 1))

    b = _brief(padres_db, monkeypatch, 1)

    assert b.logged == 0
    assert any("season is over" in n for n in b.notes)


def test_every_lens_declares_what_it_needs() -> None:
    from padres_analytics.storage.coverage import LENS_NEEDS

    lenses = {d.__name__.removeprefix("detect_") for d in angles_mod._DETECTORS}
    assert lenses == set(LENS_NEEDS)


def test_funk_story_refuses_without_percentile_coverage(
    padres_db: duckdb.DuckDBPyConnection,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import typer

    monkeypatch.setattr(cli, "_require_fresh", lambda *a: None)
    monkeypatch.setattr(cli, "_la_today", lambda: _AS_OF)
    monkeypatch.setattr("padres_analytics.storage.db.connect", lambda **k: nullcontext(padres_db))
    # `pad story` resolves to the infographic command, so the funk path is called directly.
    with pytest.raises(typer.Exit) as exc:
        cli.story(kind="funk", season=2026)

    assert exc.value.exit_code == cli.GATE
    assert "approach-state unsupported" in capsys.readouterr().err
