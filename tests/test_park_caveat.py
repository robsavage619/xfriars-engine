"""Park factors: the measurement, the adjustment, and the caveat where neither ran."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

from padres_analytics.detect.angles import StoryAngle, _apply_park_caveat
from padres_analytics.detect.park import (
    MIN_HOME_GAMES,
    PARK_CAVEAT,
    ParkFactor,
    compute_park_factors,
    neutralize,
    neutralize_leaderboard,
    player_park_factors,
)
from padres_analytics.storage.coverage import PARK_NEUTRAL, audit, can_support

if TYPE_CHECKING:
    import duckdb

_PADRES, _COORS_TEAM = 135, 115


def _angle(key: str) -> StoryAngle:
    return StoryAngle(
        key=key,
        subject="Machado",
        title="T",
        headline="h",
        thesis="t",
        direction="up",
        effect=1.0,
        reliability=0.5,
        interest=1.0,
        confidence="moderate",
        as_of=date(2026, 8, 16),
        caveats=["412 PA, 2026"],
    )


def _games(
    conn: duckdb.DuckDBPyConnection,
    team_id: int,
    home_runs: int,
    road_runs: int,
    n: int = 40,
    season: int = 2026,
) -> None:
    """n home games at home_runs total, n road games at road_runs total."""
    base = team_id * 100_000
    for i in range(n):
        conn.execute(
            "INSERT INTO game_schedule (game_pk, season, game_date, home_team_id, away_team_id, "
            "venue_id, venue_name, home_score, away_score) VALUES (?,?,?,?,?,?,?,?,?)",
            [
                base + i,
                season,
                date(season, 6, 1),
                team_id,
                999,
                team_id,
                f"Park{team_id}",
                home_runs,
                0,
            ],
        )
        conn.execute(
            "INSERT INTO game_schedule (game_pk, season, game_date, home_team_id, away_team_id, "
            "venue_id, venue_name, home_score, away_score) VALUES (?,?,?,?,?,?,?,?,?)",
            [
                base + 50_000 + i,
                season,
                date(season, 6, 1),
                998,
                team_id,
                998,
                "Away",
                road_runs,
                0,
            ],
        )


# ── the measurement ──────────────────────────────────────────────────────────


def test_a_pitchers_park_measures_below_one(padres_db: duckdb.DuckDBPyConnection) -> None:
    _games(padres_db, _PADRES, home_runs=7, road_runs=10)
    pf = compute_park_factors(padres_db, 2026)[_PADRES]
    assert pf.raw < 1.0
    assert pf.factor < 1.0


def test_a_hitters_park_measures_above_one(padres_db: duckdb.DuckDBPyConnection) -> None:
    _games(padres_db, _COORS_TEAM, home_runs=13, road_runs=9)
    pf = compute_park_factors(padres_db, 2026)[_COORS_TEAM]
    assert pf.raw > 1.0
    assert pf.factor > 1.0


def test_the_factor_is_shrunk_toward_neutral(padres_db: duckdb.DuckDBPyConnection) -> None:
    """An unshrunk half-season factor is mostly sampling error."""
    _games(padres_db, _PADRES, home_runs=7, road_runs=10)
    pf = compute_park_factors(padres_db, 2026)[_PADRES]
    assert abs(pf.factor - 1.0) < abs(pf.raw - 1.0)


def test_the_applied_factor_is_halved(padres_db: duckdb.DuckDBPyConnection) -> None:
    """A player bats half his games at home; the full factor over-corrects."""
    _games(padres_db, _PADRES, home_runs=7, road_runs=10)
    pf = compute_park_factors(padres_db, 2026)[_PADRES]
    assert pf.applied == 1.0 + (pf.factor - 1.0) / 2.0
    assert abs(pf.applied - 1.0) < abs(pf.factor - 1.0)


def test_a_park_with_too_few_home_games_gets_no_factor(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """1.000 would be indistinguishable from a measured-neutral park."""
    _games(padres_db, _PADRES, home_runs=7, road_runs=10, n=MIN_HOME_GAMES - 5)
    assert _PADRES not in compute_park_factors(padres_db, 2026)


def test_no_scored_games_yields_no_factors(padres_db: duckdb.DuckDBPyConnection) -> None:
    """Callers must read empty as 'cannot adjust', never 'no adjustment needed'."""
    assert compute_park_factors(padres_db, 2026) == {}


# ── the adjustment ───────────────────────────────────────────────────────────


def test_a_pitchers_park_raises_the_neutralized_rate(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """The bias this whole chain exists to remove: Petco understates its hitters."""
    _games(padres_db, _PADRES, home_runs=7, road_runs=10)
    pf = compute_park_factors(padres_db, 2026)[_PADRES]
    assert neutralize(0.320, pf) > 0.320


def test_neutralize_without_a_factor_is_a_no_op() -> None:
    assert neutralize(0.320, None) == 0.320


def test_the_whole_leaderboard_moves_not_just_the_padre(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """Adjusting one side of a comparison trades one bias for another."""
    _games(padres_db, _PADRES, home_runs=7, road_runs=10)
    _games(padres_db, _COORS_TEAM, home_runs=13, road_runs=9)
    padres_db.execute(
        "CREATE TABLE IF NOT EXISTS player_season_batting (player_id INTEGER, "
        "season INTEGER, team_id INTEGER)"
    )
    for pid, team in ((1, _PADRES), (2, _COORS_TEAM)):
        padres_db.execute(
            "INSERT INTO player_season_batting (player_id, season, team_id) VALUES (?, 2026, ?)",
            [pid, team],
        )

    by_player = player_park_factors(padres_db, 2026)
    rows = [(1, "Padre", 0.320), (2, "Rockie", 0.320)]
    adjusted, unmapped = neutralize_leaderboard(rows, by_player)

    assert unmapped == 0
    padre, rockie = adjusted[0][2], adjusted[1][2]
    assert padre > 0.320 > rockie  # identical raw lines, opposite corrections


def test_an_unmapped_player_is_left_raw_and_counted() -> None:
    """Half-adjusting a leaderboard is worse than not adjusting it."""
    rows = [(1, "Unknown", 0.320)]
    pf = ParkFactor(99, "P", 40, 40, 8.0, 8.0, 1.0, 1.0)
    adjusted, unmapped = neutralize_leaderboard(rows, {2: pf})
    assert unmapped == 1
    assert adjusted[0][2] == 0.320


def test_no_factors_means_no_adjustment_at_all() -> None:
    rows = [(1, "Padre", 0.320)]
    adjusted, unmapped = neutralize_leaderboard(rows, {})
    assert adjusted == rows
    assert unmapped == len(rows)


# ── coverage and the caveat ──────────────────────────────────────────────────


def test_park_capability_is_unbacked_until_venue_data_lands(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    ok, _ = can_support(audit(padres_db), PARK_NEUTRAL)
    assert not ok


def test_park_capability_backs_once_the_schedule_is_ingested(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    current = padres_db.execute("SELECT MAX(year) FROM statcast_batting_expected").fetchone()
    season = int(current[0]) if current and current[0] else 2026
    _games(padres_db, _PADRES, home_runs=7, road_runs=10, season=season)
    ok, _ = can_support(audit(padres_db), PARK_NEUTRAL)
    assert ok


def test_the_caveat_does_not_vanish_when_the_data_lands(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """The trust property: ingesting venue data makes adjustment *possible*.

    The luck lenses still do not adjust, so their cards must keep saying so. A
    caveat keyed on data availability would have dropped here — exactly when the
    card looked most trustworthy and was no more correct than before.
    """
    _games(padres_db, _PADRES, home_runs=7, road_runs=10)
    angles = [_angle("player_luck")]
    _apply_park_caveat(padres_db, angles)
    assert PARK_CAVEAT in angles[0].caveats


def test_league_comparative_angles_are_stamped(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    angles = [_angle("player_luck"), _angle("approach_outlier")]
    _apply_park_caveat(padres_db, angles)
    for a in angles:
        assert PARK_CAVEAT in a.caveats
        assert "412 PA, 2026" in a.caveats


def test_franchise_internal_angles_are_left_alone(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """A Padres-only comparison is same-park; the caveat would be noise."""
    angles = [_angle("manager_history")]
    _apply_park_caveat(padres_db, angles)
    assert PARK_CAVEAT not in angles[0].caveats


def test_stamping_is_idempotent(padres_db: duckdb.DuckDBPyConnection) -> None:
    angles = [_angle("player_luck")]
    _apply_park_caveat(padres_db, angles)
    _apply_park_caveat(padres_db, angles)
    assert angles[0].caveats.count(PARK_CAVEAT) == 1
