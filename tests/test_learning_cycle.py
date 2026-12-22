"""What the engine learns from graded calls, corrected sources and cleared cards."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

from padres_analytics import predict
from padres_analytics.detect.angles import Stat, StoryAngle
from padres_analytics.learn.apply import latest_reliability, latest_stats
from padres_analytics.learn.features import collect
from padres_analytics.learn.priors import feature_stats
from padres_analytics.learn.run import learn, report

if TYPE_CHECKING:
    import duckdb

_CALL = date(2026, 6, 1)
_DUE = _CALL + timedelta(days=30)
_ARMS = range(1, 9)


def _angle(key: str, pid: int, interest: float) -> StoryAngle:
    return StoryAngle(
        key=key, subject=f"Arm {pid}", title="T", headline=f"{key} {pid}", thesis="t",
        direction="down", effect=2.5, reliability=0.4, interest=interest, confidence="low",
        as_of=_CALL, subject_id=pid,
        stats=[Stat("pit_era", 2.0, "count", "ERA", 100), Stat("pit_fip", 4.5, "count", "FIP", 1)],
    )  # fmt: skip


def _fetch(conn: duckdb.DuckDBPyConnection, day: date, era: str) -> None:
    conn.execute(
        "CREATE OR REPLACE TABLE player_season_pitching "
        "(player_id INT, season INT, era VARCHAR, team_id INT, ingested_at TIMESTAMP)"
    )
    for pid in _ARMS:
        conn.execute(
            "INSERT INTO player_season_pitching VALUES (?, 2026, ?, 135, ?)",
            [pid, era, datetime.combine(day, datetime.min.time())],
        )


def _graded(conn: duckdb.DuckDBPyConnection, monkeypatch, era: str) -> dict[str, int]:
    """Eight calls that ERA will rise from 2.00, graded a month later at ``era``."""
    monkeypatch.setattr(predict, "_today", lambda: _CALL)
    _fetch(conn, _CALL, "2.00")
    calls = [_angle("pitcher_luck", pid, 1.0) for pid in _ARMS]
    assert predict.log_predictions(conn, calls, 2026, as_of=_CALL) == len(_ARMS)
    monkeypatch.setattr(predict, "_today", lambda: _DUE)
    _fetch(conn, _DUE, era)
    return predict.grade_predictions(conn, as_of=_DUE)


def _season_over(conn: duckdb.DuckDBPyConnection, last: date) -> None:
    conn.execute("CREATE TABLE standings (season INT, team_id INT, wins INT, losses INT)")
    conn.execute("INSERT INTO standings (season, team_id, wins, losses) VALUES (2026, 135, 90, 72)")
    conn.execute(
        "INSERT INTO game_box (game_pk, game_date) SELECT i, ?::DATE - i::INT FROM range(162) t(i)",
        [last],
    )


def test_a_source_corrected_after_grading_corrects_the_grade_once(padres_db, monkeypatch) -> None:
    _graded(padres_db, monkeypatch, "3.80")
    _season_over(padres_db, _DUE - timedelta(days=1))
    learn(padres_db)
    before = latest_reliability(padres_db)["pitcher_luck"]
    _fetch(padres_db, _DUE + timedelta(days=3), "1.20")
    predict.grade_predictions(padres_db, as_of=_DUE)
    predict.grade_predictions(padres_db, as_of=_DUE)
    card = predict.scorecard(padres_db)
    assert (card["correct"], card["incorrect"], card["corrected"]) == (0, 8, 8)
    kept = padres_db.execute("SELECT what_was_wrong FROM corrections").fetchall()
    assert len(kept) == 8
    assert kept[0][0] == "ERA was 3.8, now 1.2; grade was correct, now incorrect"
    learn(padres_db)
    assert latest_reliability(padres_db)["pitcher_luck"] < 1.0 < before


def test_a_number_that_moves_while_games_go_on_is_not_a_correction(padres_db, monkeypatch) -> None:
    _graded(padres_db, monkeypatch, "3.80")
    _fetch(padres_db, _DUE, "1.20")
    predict.grade_predictions(padres_db, as_of=_DUE)
    card = predict.scorecard(padres_db)
    assert (card["correct"], card["corrected"]) == (8, 0)


def test_a_grade_given_long_after_the_due_date_is_counted_apart(padres_db, monkeypatch) -> None:
    _graded(padres_db, monkeypatch, "3.80")
    padres_db.execute("UPDATE predictions SET resolved_at = resolves_by + 7")
    assert predict.scorecard(padres_db)["late"] == 0
    padres_db.execute("UPDATE predictions SET resolved_at = resolves_by + 8")
    assert predict.scorecard(padres_db)["late"] == 8


def _card(conn, cid: str, kind: str, title: str, status: str = "new", age: int = 0) -> None:
    conn.execute(
        "INSERT INTO board_cards (card_id, kind, angle_key, subject, title, headline, status, "
        "created_at, image_path) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'x.png')",
        [cid, kind, kind, "s", title, cid, status, datetime.now() - timedelta(days=age)],
    )


def test_clearing_old_game_cards_teaches_nothing(padres_db) -> None:
    for i in range(12):
        _card(padres_db, f"q{i}", "season_story", "t", "queued" if i % 2 else "dismissed")
    before = feature_stats(collect(padres_db), date.today())
    for i in range(324):
        _card(padres_db, f"g{i}", "game_card", "Game card · 2026-09-01", "dismissed")
    after = feature_stats(collect(padres_db), date.today())
    assert after == before


def test_the_backlog_separates_past_games_from_real_decisions(padres_db) -> None:
    from padres_analytics.learn.features import backlog

    today = date.today()
    _card(padres_db, "old", "game_card", f"Game card · {today - timedelta(days=15)}", age=1)
    _card(padres_db, "fresh", "game_card", f"Game card · {today - timedelta(days=14)}", age=1)
    _card(padres_db, "story", "season_story", "t", age=40)
    _card(padres_db, "again", "season_story", "t", age=3)
    got = backlog(padres_db, today)
    assert (got["undecided"], got["past"]) == (4, 1)
    assert [r["card_id"] for r in got["to_decide"]] == ["fresh", "again", "story"]
    assert "3 need a decision" in report(learn(padres_db, dry_run=True))
    left = padres_db.execute("SELECT DISTINCT status FROM board_cards").fetchall()
    assert left == [("new",)]


def test_graded_forecasts_do_not_replace_what_editors_taught(padres_db) -> None:
    padres_db.execute("INSERT INTO learning_runs (run_id, as_of) VALUES ('r', current_date)")
    for kind, mult in (("editorial", 0.8), ("reliability", 1.1)):
        padres_db.execute(
            "INSERT INTO learned_priors (prior_id, run_id, kind, feature, n_pos, n_total, "
            "multiplier) VALUES (?, 'r', ?, 'detector:scan', 1, 9, ?)",
            [kind, kind, mult],
        )
    assert latest_stats(padres_db)["detector:scan"].multiplier == pytest.approx(0.8)
    assert latest_reliability(padres_db) == {"scan": pytest.approx(1.1)}
