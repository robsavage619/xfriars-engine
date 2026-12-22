from __future__ import annotations

import duckdb
import numpy as np

from padres_analytics.export.turnaround import _COLS, _PA, best_break, build_outcomes, decompose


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
