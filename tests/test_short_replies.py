"""A source that answers with nothing, or half, never replaces what is stored or reads as done."""

from __future__ import annotations

import sys
from datetime import date
from types import SimpleNamespace
from typing import Any

import duckdb
import pandas as pd
import pytest

from padres_analytics.ingest import league_append, mlb_api, statcast_events
from padres_analytics.ingest.runs import ShortReplyError, last_complete_run, record_run, report


class Client:
    """The MLB client with canned answers; each attribute is a list, or an error to raise."""

    def __init__(self, **answers: Any) -> None:
        self.answers = {"traded_stints": {}} | answers

    def __enter__(self) -> Client:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def __getattr__(self, name: str) -> Any:
        def answer(*args: Any, **_kw: Any) -> Any:
            got = self.answers[name]
            got = got(*args) if callable(got) else got
            if isinstance(got, Exception):
                raise got
            return got

        return answer


def _hitters(n: int, pa: int = 100) -> list[dict[str, Any]]:
    keys = [
        "games",
        "pa",
        "ab",
        "runs",
        "hits",
        "doubles",
        "triples",
        "hr",
        "rbi",
        "sb",
        "bb",
        "so",
    ]
    return [
        {"player_id": i, "player_name": f"H{i}", **dict.fromkeys(keys, pa)}
        | dict.fromkeys(["avg", "obp", "slg", "ops"], ".250")
        for i in range(n)
    ]


def _clubs(n: int) -> list[dict[str, Any]]:
    return [
        {"team_id": i, "team_abbr": "X", "team_name": "X", "division_id": 1, "wins": 81}
        | {"losses": 81, "win_pct": 0.5, "games_back": "-"}
        for i in range(n)
    ]


def _last(conn: duckdb.DuckDBPyConnection) -> tuple[bool, int | None]:
    row = conn.execute(
        "SELECT complete, rows_written FROM ingest_runs ORDER BY started_at DESC LIMIT 1"
    ).fetchone()
    assert row is not None
    return row[0], row[1]


def _count(conn: duckdb.DuckDBPyConnection, sql: str) -> int:
    row = conn.execute(sql).fetchone()
    assert row is not None
    return row[0]


@pytest.fixture
def answers(monkeypatch: pytest.MonkeyPatch) -> Any:
    def give(**kw: Any) -> None:
        monkeypatch.setattr(mlb_api, "MlbStatsClient", lambda: Client(**kw))

    return give


@pytest.mark.parametrize(("got", "kept"), [(0, 26), (13, 26), (25, 25), (27, 27)])
def test_a_season_reload_keeps_the_stored_rows_unless_the_answer_is_whole(
    padres_db: duckdb.DuckDBPyConnection, answers: Any, got: int, kept: int
) -> None:
    answers(team_season_hitting=_hitters(26))
    mlb_api.ingest_player_seasons(padres_db, 2026, 2026)
    assert _last(padres_db) == (True, 26)

    answers(team_season_hitting=_hitters(got, pa=200))
    mlb_api.ingest_player_seasons(padres_db, 2026, 2026)
    assert _count(padres_db, "SELECT count(*) FROM player_season_batting") == kept
    assert _last(padres_db)[0] is (kept == got)


def test_one_failed_season_of_several_is_not_a_complete_run(
    padres_db: duckdb.DuckDBPyConnection, answers: Any
) -> None:
    def one_down(_team: int, season: int) -> Any:
        return mlb_api.MlbApiError("503") if season == 2025 else _hitters(26)

    answers(team_season_hitting=one_down)
    mlb_api.ingest_player_seasons(padres_db, 2024, 2026)
    assert _last(padres_db) == (False, 52)
    assert _count(padres_db, "SELECT count(DISTINCT season) FROM player_season_batting") == 2


def test_standings_survive_an_empty_answer(
    padres_db: duckdb.DuckDBPyConnection, answers: Any
) -> None:
    answers(standings=_clubs(30))
    mlb_api.ingest_standings(padres_db, 2026)
    answers(standings=[])
    with pytest.raises(ShortReplyError, match="0 rows over 30"):
        mlb_api.ingest_standings(padres_db, 2026)
    assert _count(padres_db, "SELECT count(*) FROM standings WHERE season = 2026") == 30
    assert _last(padres_db)[0] is False


def test_a_hitter_who_does_not_answer_keeps_his_game_log(
    padres_db: duckdb.DuckDBPyConnection, answers: Any
) -> None:
    game = {"game_date": "2026-05-01", "game_pk": 1, "ab": 4, "hits": 1, "bb": 0, "hbp": 0}
    answers(team_season_hitting=_hitters(3), player_game_log=[game])
    mlb_api.ingest_player_seasons(padres_db, 2026, 2026)
    mlb_api.ingest_game_logs(padres_db, 2026)
    assert _last(padres_db) == (True, 3)

    answers(player_game_log=lambda pid, _s: mlb_api.MlbApiError("503") if pid == 1 else [game])
    mlb_api.ingest_game_logs(padres_db, 2026)
    assert _count(padres_db, "SELECT count(*) FROM player_game_batting") == 3
    assert _last(padres_db) == (False, 0)


@pytest.mark.parametrize(
    ("day", "complete"), [(date(2026, 12, 21), True), (date(2026, 6, 15), False)]
)
def test_no_hitters_is_an_answer_in_winter_and_a_failure_in_june(
    padres_db: duckdb.DuckDBPyConnection, answers: Any, day: date, complete: bool
) -> None:
    padres_db.execute(
        "INSERT INTO game_schedule (game_pk, season, game_date, game_type, home_score, away_score,"
        " home_team_id, away_team_id) SELECT i, 2026, DATE '2026-04-01' + i::INTEGER, 'R', 4, 3, "
        "135, 147 FROM range(180) t(i)"
    )
    answers(league_window_hitting=[])
    mlb_api.ingest_league_windows(padres_db, 2026, day)
    assert _last(padres_db)[0] is complete


def test_an_empty_player_reply_is_kept_out_and_a_new_player_with_none_is_fine(
    padres_db: duckdb.DuckDBPyConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = SimpleNamespace(statcast_batter=lambda *_: pd.DataFrame())
    monkeypatch.setitem(sys.modules, "pybaseball", fake)
    padres_db.execute(
        "INSERT INTO statcast_batter_pitches (batter_id, season, game_pk, at_bat_number, "
        "pitch_number) SELECT 7, 2026, 1, i, 1 FROM range(50) t(i)"
    )
    done = statcast_events.ingest_batter_pitches_for(padres_db, 2026, [(7, "A"), (8, "B")])
    assert done == {"A": 0, "B": 0}
    assert _count(padres_db, "SELECT count(*) FROM statcast_batter_pitches") == 50
    runs = padres_db.execute(
        "SELECT source, complete FROM ingest_runs WHERE source LIKE '%/7' OR source LIKE '%/8' "
        "ORDER BY source"
    ).fetchall()
    assert [ok for _, ok in runs] == [False, True]


def test_an_empty_game_day_fails_the_append_and_an_off_day_does_not(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    padres_db.execute(
        "INSERT INTO game_schedule (game_pk, season, game_date, game_type, home_score, away_score,"
        " home_team_id, away_team_id) VALUES (1, 2026, '2026-07-10', 'R', 4, 3, 135, 147)"
    )
    for day, complete in ((date(2026, 7, 10), False), (date(2026, 7, 14), True)):
        league_append.run_append(padres_db, day, day, lambda _d: None)
        assert _last(padres_db) == (complete, 0)


def test_a_loader_that_never_said_is_not_a_loader_that_wrote_none(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    with record_run(padres_db, "silent"):
        pass
    assert _last(padres_db) == (True, None)
    with record_run(padres_db, "failed-check") as run:
        run["rows_written"] = 5
        run["checks"] = {"whole": {"ok": False, "detail": "half"}}
    assert _last(padres_db) == (False, 5)
    assert last_complete_run(padres_db, "failed-check") is None
    got = report(padres_db)
    flags = {s["source"]: s["flags"] for s in got["sources"]}  # type: ignore[union-attr, index]
    assert "NO_ROWS" in flags["silent"] and flags["failed-check"][0] == "CHECK_FAILED"
    assert got["fail"] is True


@pytest.mark.parametrize(
    ("ingest", "lists", "table", "column"),
    [
        (mlb_api.ingest_player_seasons, "team_season_hitting", "batting", "pa"),
        (mlb_api.ingest_pitcher_seasons, "team_season_pitching", "pitching", "so"),
    ],
)
def test_a_traded_players_stint_the_team_list_leaves_out_is_stored(
    padres_db: duckdb.DuckDBPyConnection,
    answers: Any,
    ingest: Any,
    lists: str,
    table: str,
    column: str,
) -> None:
    def row(player_id: int, n: int) -> dict[str, Any]:
        base = _hitters(1, pa=n)[0] | dict.fromkeys(
            ["gs", "wins", "losses", "saves", "hbp", "er", "tbf"], n
        )
        return base | dict.fromkeys(["ip", "era", "whip"], "1.0") | {"player_id": player_id}

    # Player 1 is in the team list and the stints; player 2 left and is only in the stints.
    answers(
        **{lists: [row(1, 10)]},
        traded_stints={135: [row(1, 99), row(2, 20)], 111: [row(2, 5)]},
        league_pitching_constant={"fip_const": 3.1, "lg_era": 4.0, "lg_ip": 1.0},
    )
    ingest(padres_db, 2025, 2025, 135)
    assert padres_db.execute(
        f"SELECT player_id, {column} FROM player_season_{table} ORDER BY 1"
    ).fetchall() == [(1, 10), (2, 20)]
