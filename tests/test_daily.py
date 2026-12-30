"""Tests for the daily briefing — the engine's orchestration heartbeat."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from padres_analytics.board import list_cards
from padres_analytics.daily import run_briefing
from padres_analytics.detect.angles import Stat, StoryAngle

if TYPE_CHECKING:
    import duckdb

_NOW = datetime(2026, 6, 20, 0, 0, 0)


def _stub_render(angle: StoryAngle, out_dir: Path, stem: str) -> Path:
    """A render that doesn't spin up a browser — just names the file."""
    return out_dir / f"{stem}.png"


def _league(conn: duckdb.DuckDBPyConnection) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS team_rosters (player_id INTEGER, player_name VARCHAR)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS player_game_batting (player_id INTEGER, player_name VARCHAR, "
        "season INTEGER, game_date DATE, game_pk INTEGER, ab INTEGER, hits INTEGER, bb INTEGER, "
        "hbp INTEGER, source VARCHAR, ingested_at TIMESTAMP)"
    )
    for i in range(6):
        conn.execute(
            "INSERT INTO statcast_batting_expected (player_id, player_name, year, pa, bip, ba, "
            "est_ba, slg, est_slg, woba, est_woba, ingested_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            [900 + i, f"Lg {i}", 2026, 300, 270, 0.25, 0.25, 0.40, 0.40, 0.320, 0.322, _NOW],
        )
    for i in range(10):  # enough players for the coverage gate to back game trends
        conn.execute(
            "INSERT INTO player_game_batting (player_id, season, game_date) "
            "VALUES (?, 2026, '2026-06-30')",
            [900 + i],
        )


def _cold_stretch(conn: duckdb.DuckDBPyConnection) -> None:
    """One hitter: 45 hot games (.500), then 45 cold ones (.125), April 5 to July 3."""
    _league(conn)
    conn.execute("INSERT INTO team_rosters VALUES (1, 'Sheets, Gavin')")
    _game = (
        "INSERT INTO player_game_batting (player_id, player_name, season, game_date, game_pk, "
        "ab, hits, bb, hbp, source, ingested_at) "
        "VALUES (1,'Sheets, Gavin',2026,?,?,4,?,0,0,'t',?)"
    )
    for i in range(90):
        day = date(2026, 4, 5) + timedelta(days=i)
        conn.execute(_game, [day, i, 2 if i < 45 else i % 2, _NOW])


def test_run_briefing_holds_a_detector_with_no_noise_test(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """The largest streak on the roster is what noise looks like, so it never queues itself."""
    _cold_stretch(padres_db)
    b = run_briefing(
        padres_db, 2026, as_of=date(2026, 7, 5), out_dir=Path("/tmp"), render_fn=_stub_render
    )
    assert b.story is None and b.caption is None and b.image_path is None
    assert any("Held" in n and "change (Gavin Sheets)" in n for n in b.notes)
    assert not list_cards(padres_db)


def test_run_briefing_queues_a_verified_story(
    padres_db: duckdb.DuckDBPyConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A noise-tested angle verifies, gets an engagement-shaped post, lands on Board."""
    monkeypatch.setattr("padres_analytics.daily.NOISE_TESTED", frozenset({"change"}))
    _cold_stretch(padres_db)
    b = run_briefing(
        padres_db, 2026, as_of=date(2026, 7, 5), out_dir=Path("/tmp"), render_fn=_stub_render
    )
    assert b.story is not None and b.story.key == "change"
    assert b.caption and "?" in b.caption  # the post ends on a reply hook
    assert b.reply and "In plain terms" in b.reply  # the gloss rides in the first reply
    assert not b.warnings  # a clean, algorithm-aligned post
    assert b.image_path and b.image_path.endswith(".png")
    cards = list_cards(padres_db)
    assert any(c["angle_key"] == "change" for c in cards)  # queued for approval


def test_run_briefing_reports_a_quiet_day(padres_db: duckdb.DuckDBPyConnection) -> None:
    """No qualifying story → no card, but grading and the scorecard still run."""
    _league(padres_db)
    padres_db.execute("INSERT INTO team_rosters VALUES (1, 'Quiet, Quinn')")
    padres_db.execute(
        "INSERT INTO statcast_batting_expected (player_id, player_name, year, pa, bip, ba, est_ba, "
        "slg, est_slg, woba, est_woba, ingested_at) VALUES (1,'Quiet, Quinn',2026,300,270,.25,.25,"
        ".40,.40,.321,.321,?)",
        [_NOW],
    )
    b = run_briefing(
        padres_db, 2026, as_of=date(2026, 7, 5), out_dir=Path("/tmp"), render_fn=_stub_render
    )
    assert b.story is None
    assert any("No story" in n for n in b.notes)
    assert b.scorecard["graded"] == 0  # grading ran, nothing to grade


def test_machine_subjects_become_readable_names(padres_db: duckdb.DuckDBPyConnection) -> None:
    """The Leads lane is where a human picks what to work on — it can't read as a DB dump."""
    from padres_analytics.daily import _readable_subject

    padres_db.execute(
        "CREATE TABLE IF NOT EXISTS team_rosters (player_id INTEGER, player_name VARCHAR)"
    )
    padres_db.execute(
        "INSERT INTO team_rosters (player_id, player_name) VALUES (665487, 'Fernando Tatis Jr.')"
    )

    assert _readable_subject(padres_db, "SDP|CONJUNCTION|665487|2026", {}) == "Fernando Tatis Jr."
    assert _readable_subject(padres_db, "Manny Machado", {}) == "Manny Machado"


def test_facts_name_wins_over_an_id_lookup(padres_db: duckdb.DuckDBPyConnection) -> None:
    from padres_analytics.daily import _readable_subject

    subject = "SDP|PCTL_B_OAA|999999|2026"
    assert _readable_subject(padres_db, subject, {"player": "Jackson Merrill"}) == "Jackson Merrill"


def test_an_unresolvable_subject_is_left_alone(padres_db: duckdb.DuckDBPyConnection) -> None:
    """Better a machine key than a wrong name."""
    from padres_analytics.daily import _readable_subject

    subject = "SDP|CONJUNCTION|123456|2026"
    assert _readable_subject(padres_db, subject, {}) == subject


def test_a_caption_number_with_no_stat_behind_it_is_never_queued(
    padres_db: duckdb.DuckDBPyConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    angle = StoryAngle(
        key="change",
        subject="Gavin Sheets",
        title="t",
        headline="Gavin Sheets is 999 points off his prior form.",
        thesis="999",  # prose is not evidence
        direction="down",
        effect=176,
        reliability=0.9,
        interest=1.0,
        confidence="high",
        as_of=date(2026, 7, 5),
        stats=[Stat("chg_delta", 176, "pts", "points of OBP change", 60)],
    )
    monkeypatch.setattr("padres_analytics.daily.NOISE_TESTED", frozenset({"change"}))
    monkeypatch.setattr("padres_analytics.daily.discover", lambda *_, **__: [angle])
    monkeypatch.setattr("padres_analytics.daily.verify_angle", lambda *_: None)
    monkeypatch.setattr("padres_analytics.daily.check_coherence", lambda *_: [])
    _league(padres_db)

    b = run_briefing(
        padres_db, 2026, as_of=date(2026, 7, 5), out_dir=Path("/tmp"), render_fn=_stub_render
    )
    assert b.story is None and b.caption is None
    assert any("digit audit" in n and "999" in n for n in b.notes)
    assert not list_cards(padres_db)


def test_briefing_refreshes_the_cutting_room_and_reports_a_missing_site_dir(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    """The page data is rewritten when a site dir is given; a bad dir is a visible note."""
    _league(padres_db)
    padres_db.execute(
        "INSERT INTO stat_candidates (candidate_id, detector, subject, as_of, payload_kind,"
        " facts_json, provenance_json, coverage_window, claim_scope, novelty_score, status)"
        " VALUES ('c1', 'd', 'T', '2026-06-09', 'dataset', ?, '[]', 'w', 'since_2015', 0.5, 'new')",
        [json.dumps({"headline": "T did a thing", "facts": {"padre_percentile": 55}})],
    )
    run = {"as_of": date(2026, 7, 5), "out_dir": tmp_path, "render_fn": _stub_render}
    b = run_briefing(padres_db, 2026, site_dir=tmp_path, **run)
    assert "Cutting room page data refreshed." in b.notes
    assert (tmp_path / "cutting-room.json").is_file()
    b = run_briefing(padres_db, 2026, site_dir=tmp_path / "nope", **run)
    assert any("Cutting room not refreshed" in n for n in b.notes)
    assert not [n for n in run_briefing(padres_db, 2026, **run).notes if "Cutting room" in n]


def test_roster_note_reports_missing_stale_and_fresh(padres_db: duckdb.DuckDBPyConnection) -> None:
    from datetime import datetime, timedelta

    from padres_analytics.daily import _roster_note
    from padres_analytics.ingest import roster_snapshots

    assert "none captured" in _roster_note(padres_db)[0]
    rows = [
        {
            "player_id": 11,
            "player_name": "A",
            "position_code": "P",
            "position_name": "Pitcher",
            "status": "Active",
            "jersey_number": "1",
        }
    ]
    roster_snapshots.capture(padres_db, players=rows)
    assert _roster_note(padres_db) == []
    later = roster_snapshots._now() + timedelta(hours=100)
    assert isinstance(later, datetime)
    assert "stale" in _roster_note(padres_db, later)[0]


def test_a_held_story_is_not_reported_as_no_story() -> None:
    from types import SimpleNamespace

    from padres_analytics.app.chains import _no_story

    held = SimpleNamespace(notes=["Held, no noise test passed: luck (Merrill)."])
    assert _no_story(held).startswith("Held")  # type: ignore[arg-type]
    assert _no_story(SimpleNamespace(notes=[])).startswith("No story")  # type: ignore[arg-type]


def test_a_study_refuses_a_day_its_season_totals_cannot_answer(tmp_path, monkeypatch) -> None:
    import duckdb
    from typer.testing import CliRunner

    from padres_analytics.cli import app
    from padres_analytics.storage.schemas import initialize

    path = tmp_path / "t.db"
    with duckdb.connect(str(path)) as conn:
        initialize(conn)
        conn.execute("INSERT INTO game_box (game_pk, game_date) VALUES (1, '2026-09-27')")
    monkeypatch.setattr("padres_analytics.storage.db.DUCKDB_PATH", path)
    run = CliRunner().invoke(app, ["study", "run", "1", "--date", "2026-06-01"])
    assert run.exit_code != 0
    assert "2026-09-27" in run.output
