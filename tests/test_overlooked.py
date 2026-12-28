"""The opt-in search: finds a planted trade-off, ignores noise and the future."""

from __future__ import annotations

from datetime import date, timedelta

import duckdb
import numpy as np
import pytest

from padres_analytics.detect.overlooked import load, overlooked, search

SEASON = 2031
CUTOFF = date(SEASON, 8, 15)
_COLUMNS = (
    "season INT, game_type VARCHAR, game_date VARCHAR, game_pk INT, batter INT, pitcher INT, "
    "player_name VARCHAR, inning_topbot VARCHAR, home_team VARCHAR, away_team VARCHAR, "
    "description VARCHAR, events VARCHAR, type VARCHAR, bb_type VARCHAR, pitch_type VARCHAR, "
    "zone INT, balls INT, strikes INT, n_thruorder_pitcher INT, p_throws VARCHAR, stand VARCHAR, "
    "woba_denom INT, woba_value DOUBLE, estimated_woba_using_speedangle DOUBLE, "
    "launch_speed DOUBLE, release_speed DOUBLE, release_extension DOUBLE, bat_speed DOUBLE"
)


def _world(planted: bool, seed: int = 1) -> duckdb.DuckDBPyConnection:
    """20 hitters, 180 days; hitter 1's two pitch-group swing rates cross in July if planted."""
    rng = np.random.default_rng(seed)
    rows = []
    for day in range(180):
        when = date(SEASON, 4, 1) + timedelta(day)
        late = when >= date(SEASON, 7, 1)
        for hitter in range(1, 21):
            for n in range(12):
                pitch = "FF" if n % 2 else "SL"
                rate = 0.50
                if planted and hitter == 1 and late:
                    rate = 0.75 if pitch == "FF" else 0.25
                swung = rng.random() < rate
                rows.append((
                    SEASON, "R", when.isoformat(), day * 100 + hitter, hitter, 900,
                    "Arm, A", "Bot", "SD", "LAD",
                    "foul" if swung else "ball", None, "S" if swung else "B", None, pitch,
                    5, 1, 1, 1, "R", "R",
                    None, None, None, None, 93.0, 6.0, None,
                ))  # fmt: skip
    conn = duckdb.connect()
    conn.execute(f"CREATE TABLE statcast_all_pitches ({_COLUMNS})")
    names = [c.split()[0] for c in _COLUMNS.split(", ")]
    filled = {
        name: np.array([r[i] for r in rows])
        for i, name in enumerate(names)
        if rows[0][i] is not None and name not in ("events", "bb_type")
    }
    conn.register("w", filled)
    conn.execute("INSERT INTO statcast_all_pitches BY NAME SELECT * FROM w")
    return conn


def _run(conn: duckdb.DuckDBPyConnection) -> dict:
    return overlooked(conn, SEASON, cutoff=CUTOFF, shuffles=20)


def _swing_leads(result: dict) -> list[dict]:
    return [x for x in result["leads"] if x["role"] == "b" and x["cells"][0][0] == "swing"]


@pytest.fixture(scope="module")
def planted() -> duckdb.DuckDBPyConnection:
    return _world(planted=True)


def test_finds_the_planted_tradeoff_and_it_holds_later(planted) -> None:
    lead = _swing_leads(_run(planted))[0]
    assert (lead["player_id"], lead["kind"], lead["cells"][0][1]) == (1, "tradeoff", "pitch")
    assert lead["verified"] is True


def test_a_season_with_no_change_returns_nothing() -> None:
    assert _run(_world(planted=False))["leads"] == []


def test_rows_after_the_cutoff_do_not_move_the_selection(planted) -> None:
    def chosen(result: dict) -> list:
        return [(x["id"], x["before"], x["after"], x["score"]) for x in result["leads"]]

    full = chosen(_run(planted))
    early = overlooked(planted, SEASON, cutoff=CUTOFF, end=CUTOFF, shuffles=20)
    assert chosen(early) == full


def test_reruns_give_the_same_questions(planted) -> None:
    assert _run(planted)["leads"] == _run(planted)["leads"]


def test_a_change_from_last_season_is_found_by_the_year_comparison() -> None:
    conn = _world(planted=False)
    # Last season is this one moved back a year; this season hitter 1's swings cross.
    conn.execute(
        f"INSERT INTO statcast_all_pitches SELECT * REPLACE ({SEASON - 1} AS season, "
        "(game_date::DATE - INTERVAL 1 YEAR)::VARCHAR AS game_date, game_pk + 100000 AS game_pk) "
        "FROM statcast_all_pitches"
    )
    conn.execute(
        "UPDATE statcast_all_pitches SET description = CASE WHEN "
        "(pitch_type = 'FF') = (random() < 0.75) THEN 'foul' ELSE 'ball' END "
        f"WHERE season = {SEASON} AND batter = 1"
    )
    result = overlooked(conn, SEASON, cutoff=CUTOFF, against="year", shuffles=20)
    assert [x["player_id"] for x in _swing_leads(result)] == [1]


def test_a_pair_about_a_measure_left_out_is_skipped(planted) -> None:
    panel = load(planted, SEASON, "b", date(SEASON, 12, 31))
    pairs = [(("not measured", "all", "all"), ("swing", "all", "all"), 1.0)]
    _, account = search(panel, date(SEASON, 7, 1), CUTOFF, pairs, shuffles=2)
    assert account["missing"]["passing_shape"] == 0
