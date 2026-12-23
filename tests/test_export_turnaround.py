from __future__ import annotations

import duckdb
import numpy as np
import pytest

from padres_analytics.export import ExportError
from padres_analytics.export.chase import _LAB
from padres_analytics.export.turnaround import (
    _COLS,
    _COMPOSITION_METHOD,
    _PA,
    Profile,
    _metrics,
    _search_measures,
    best_break,
    build_outcomes,
    compose,
    date_warning,
    decompose,
    refuse_missing,
    search_test,
)


def _at_bat(
    conn: duckdb.DuckDBPyConnection, ab: int, pitches: list[tuple[str, str, float | None]]
) -> None:
    for i, (desc, kind, x) in enumerate(pitches, start=1):
        conn.execute(
            "INSERT INTO statcast_batter_pitches (batter_id, season, game_type, game_date,"
            " game_pk, at_bat_number, pitch_number, description, type, estimated_woba)"
            " VALUES (7, 2026, 'R', DATE '2026-05-01', 1, ?, ?, ?, ?, ?)",
            [ab, i, desc, kind, x],
        )


def test_outcomes_follow_the_count(padres_db: duckdb.DuckDBPyConnection) -> None:
    s, b = ("called_strike", "S", None), ("ball", "B", None)
    foul = ("foul", "S", None)
    _at_bat(padres_db, 1, [s, foul, foul, foul, ("swinging_strike", "S", 0.0)])
    _at_bat(padres_db, 2, [b, b, s, b, ("blocked_ball", "B", 0.698)])
    _at_bat(padres_db, 3, [s, ("hit_by_pitch", "B", 0.729)])
    _at_bat(padres_db, 4, [b, ("hit_into_play", "X", 0.9)])
    _at_bat(padres_db, 5, [s])  # inning ended on the bases
    _at_bat(padres_db, 6, [b, b, ("ball", "B", 0.698)])  # a ball-four pitch missing upstream
    _at_bat(padres_db, 7, [foul, ("called_strike", "S", None)])  # two strikes, then nothing
    padres_db.execute(
        "INSERT INTO statcast_batted_balls (player_id, season, game_type, game_date, game_pk,"
        " at_bat_number, pitch_number, events) VALUES (7, 2026, 'R', DATE '2026-05-01', 1, 4, 2,"
        " 'double')"
    )
    build_outcomes(padres_db, 2026)
    got = padres_db.execute(f"SELECT at_bat_number, outcome, events FROM {_PA} ORDER BY 1")
    assert got.fetchall() == [
        (1, "k", None),
        (2, "bb", None),
        (3, "hbp", None),
        (4, "bip", "double"),
        (5, None, None),
        (6, "bb", None),
        (7, None, None),
    ]


def test_best_break_finds_the_step_and_ignores_doubleheader_cuts() -> None:
    y = np.array([3.0] * 30 + [5.0] * 30) + np.tile([0.4, -0.4], 30)
    w = np.ones(60)
    best, before, after, fit = best_break(y, w, np.arange(20, 41))
    assert best == 30
    assert before[10] == 3.0 and after[10] == 5.0
    assert 0.8 < fit.max() <= 1.0


def test_decomposition_parts_sum_to_the_woba_change() -> None:
    def sums(k: int, bb: int, bip: int, con: float, actual: float) -> dict[str, np.ndarray]:
        s: dict[str, float] = dict.fromkeys(_COLS, 0.0)
        s.update(
            pa=k + bb + bip + 1, den=k + bb + bip + 1, xden=k + bb + bip + 1, k=k, bb=bb, hbp=1,
            xk=k, xbb=bb, xhbp=1, xbip=bip, xnum_bb=0.7 * bb, xnum_hbp=0.73, xnum_bip=con * bip,
        )  # fmt: skip
        s["xnum"] = s["xnum_bb"] + s["xnum_hbp"] + s["xnum_bip"]
        s["num"] = 0.7 * bb + 0.73 + actual * bip
        return {key: np.array([v]) for key, v in s.items()} | {
            "rf": np.array([0.0]), "ra": np.array([0.0]), "tg": np.array([1.0]),
        }  # fmt: skip

    parts = decompose(sums(230, 85, 685, 0.36, 0.33), sums(200, 90, 710, 0.37, 0.40))
    named = ("strikeouts", "walks_and_hbp", "contact_quality", "results_over_expected")
    assert abs(sum(parts[k][0] for k in named) - parts["total"][0]) < 1e-9
    assert parts["strikeouts"][0] > 0 and parts["results_over_expected"][0] > 0


def _season(seed: int, jump: float) -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    runs = rng.poisson(4.4, 162) + np.where(np.arange(162) >= 78, rng.poisson(jump, 162), 0)
    return runs[None, :].astype(float), np.arange(162) // 3


def test_the_best_date_of_a_level_season_is_not_a_change() -> None:
    """The search is inside the test: about 1 level season in 20 passes, not 1 in 2 (A5-10)."""
    cuts, w = np.arange(20, 143), np.ones((1, 162))
    level = jumped = 0
    for seed in range(40):
        for jump in (0.0, 2.0):
            y, series = _season(seed, jump)
            diff, half, top, p, _ = search_test(
                y, w, cuts, series, np.random.default_rng(seed), 1999
            )
            apart = abs(diff[0, top[0]]) > half[0, top[0]]
            assert apart == (p[0] <= 0.05) or abs(p[0] - 0.05) < 0.01
            if jump:
                jumped += apart
            else:
                level += apart
    assert level <= 6
    assert jumped >= 28


def test_an_explanation_warns_when_its_date_could_be_a_lucky_pick() -> None:
    """16 of 40 made-up level seasons, asked at their best date, got causes and no warning."""
    lucky, real = (Profile.model_construct(supports=[s]) for s in ("cannot_tell", "change"))
    assert len(date_warning(lucky)) == 1
    assert date_warning(real) == []


def test_the_date_search_covers_every_measure_the_record_compares() -> None:
    """Showing eight measures and searching four makes the best one look rarer than it is."""
    rng = np.random.default_rng(3)
    m = rng.integers(20, 40, (30, len(_COLS) + 3)).astype(float)
    m[:, _COLS.index("xden")] = m[:, _COLS.index("den")]
    m[:, -1] = 1
    sums = {c: m[:, i].sum(keepdims=True) for i, c in enumerate((*_COLS, "rf", "ra", "tg"))}
    compared = {k: v[0] for k, v in _metrics(sums).items() if k != "runs_against_per_game"}
    searched = {name: np.average(y, weights=w) for name, y, w, _ in _search_measures(m)}
    assert searched.keys() == compared.keys()
    assert all(abs(searched[k] - compared[k]) < 1e-9 for k in compared)


def test_new_hitters_are_not_counted_as_the_same_hitters_improving() -> None:
    """Three hitters repeat their rates exactly; one leaves and a better one arrives (A3-03)."""
    den0 = np.array([[300.0, 300.0, 300.0, 100.0, 0.0]])
    den1 = np.array([[250.0, 350.0, 200.0, 0.0, 200.0]])
    rate = np.array([[0.300, 0.330, 0.360, 0.250, 0.420]])
    parts = compose(rate * den0, den0, rate * den1, den1, (den0[0] > 0) & (den1[0] > 0))
    named = ("same_hitters", "playing_time", "arrivals", "departures")
    assert abs(sum(parts[k][0] for k in named) - parts["total"][0]) < 1e-12
    assert abs(parts["same_hitters"][0]) < 1e-12
    assert parts["arrivals"][0] > 0.01 and parts["departures"][0] > 0
    better = compose(rate * den0, den0, (rate + 0.03) * den0, den0, den0[0] > 0)
    assert abs(better["same_hitters"][0] - 0.03) < 1e-12
    assert abs(better["playing_time"][0]) < 1e-12
    # An easier schedule lifts the same rates alike, so the record must not credit the hitters.
    assert "not proof they improved" in _COMPOSITION_METHOD


def _stored(conn: duckdb.DuckDBPyConnection) -> None:
    """Two Padres hitters, 100 plate appearances each, half of them balls in play."""
    conn.execute(
        "CREATE OR REPLACE TEMP TABLE _turn_pa AS SELECT 1 AS game_pk, 7 + i // 100 AS batter_id, "
        "make_date(2026, 7 + (i % 100) // 50, 1) AS game_date, "
        "if(i % 2 = 0, 'bip', 'k') AS outcome, "
        "'single' AS events, 0.3 AS x FROM range(200) t(i)"
    )
    conn.execute(
        f"CREATE OR REPLACE TEMP TABLE {_LAB} AS SELECT 1 AS game_pk, unnest([7, 8]) AS batter_id, "
        "'P' AS side"
    )
    conn.execute(
        "CREATE OR REPLACE TEMP TABLE player_season_batting AS SELECT 2026 AS season, "
        "135 AS team_id, "
        "p AS player_id, 'Hitter ' || p AS player_name, 101 AS pa FROM (SELECT unnest([7, 8]) AS p)"
    )


def test_a_missing_hitter_or_month_stops_the_export() -> None:
    conn = duckdb.connect()
    _stored(conn)
    refuse_missing(conn, 2026)  # 200 of 202: the usual few automatic walks
    conn.execute("DELETE FROM _turn_pa WHERE batter_id = 8 AND month(game_date) = 8")
    with pytest.raises(ExportError, match=r"150 of 202 .*Hitter 8 50 of 101"):
        refuse_missing(conn, 2026)
    for column in ("events", "x"):
        _stored(conn)
        conn.execute(f"UPDATE _turn_pa SET {column} = NULL WHERE month(game_date) = 8")
        with pytest.raises(ExportError, match="month 8: 50 of 50"):
            refuse_missing(conn, 2026)
