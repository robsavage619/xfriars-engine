"""The scorecard says which calls were late, overdue or corrected."""

from __future__ import annotations

from contextlib import nullcontext

from typer.testing import CliRunner

from padres_analytics import cli
from padres_analytics.storage import db


def test_scorecard_prints_late_and_overdue_calls(padres_db, monkeypatch) -> None:
    monkeypatch.setattr(db, "connect", lambda **_: nullcontext(padres_db))
    out = CliRunner().invoke(cli.app, ["predictions", "scorecard"]).output
    assert "Open past due: 0" in out and "week late: 0" in out and "corrected source: 0" in out
