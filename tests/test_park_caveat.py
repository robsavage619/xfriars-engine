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
    ok, _ = can_support(audit(padres_db, date(season, 6, 2)), PARK_NEUTRAL)
    assert ok


def test_the_caveat_still_fires_when_no_detector_quantified_it(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """The fallback path: a synthetic angle with no self-disclosure still warns.

    ``_apply_park_caveat`` is the backstop for whatever a detector didn't
    handle itself — no schedule data for the season, or (as here) an angle that
    never went through the real detector at all. It must not assume adjustment
    happened just because ``game_schedule`` has rows.
    """
    _games(padres_db, _PADRES, home_runs=7, road_runs=10)
    angles = [_angle("player_luck")]
    _apply_park_caveat(padres_db, angles)
    assert PARK_CAVEAT in angles[0].caveats


def test_league_control_always_gets_the_generic_caveat(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """league_control has no numeric park disclosure of its own — see its docstring."""
    angles = [_angle("league_control")]
    _apply_park_caveat(padres_db, angles)
    assert PARK_CAVEAT in angles[0].caveats
    assert "412 PA, 2026" in angles[0].caveats


def test_approach_and_power_outlier_are_never_caveated(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """Chase/whiff/barrel/hard-hit rates are swing-decision and contact-quality
    metrics a ballpark's dimensions cannot move — caveating them would
    manufacture doubt about a bias that isn't there.
    """
    angles = [_angle("approach_outlier"), _angle("power_outlier")]
    _apply_park_caveat(padres_db, angles)
    for a in angles:
        assert PARK_CAVEAT not in a.caveats
        assert a.caveats == ["412 PA, 2026"]


def test_a_self_quantified_angle_does_not_also_get_the_generic_warning(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """When a detector already discloses its own park share, the blanket
    'not park-adjusted' would be a second, contradictory caveat on the same card.
    """
    angle = _angle("player_luck")
    angle.caveats.append("of that, ~6 of 24 pts is Petco Park (0.951x), not luck")
    _apply_park_caveat(padres_db, [angle])
    assert PARK_CAVEAT not in angle.caveats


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


# ── the luck detectors' own disclosure ───────────────────────────────────────
#
# team_luck / player_luck / pitcher_luck disclose their park share inline
# rather than silently recomputing "owed"/"gap" — see park_share_caveat's
# docstring. These verify that end to end: the headline number is unchanged
# by park data, and the disclosure appears only when the share is real.


def _fip_const(conn: duckdb.DuckDBPyConnection, const: float = 3.10) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS league_pitching_constants (season INTEGER, fip_const DOUBLE, "
        "lg_era DOUBLE, lg_ip DOUBLE)"
    )
    conn.execute(
        "INSERT INTO league_pitching_constants (season, fip_const, lg_era, lg_ip) VALUES (?,?,?,?)",
        [2026, const, 4.20, 20000.0],
    )


def _pitching(conn: duckdb.DuckDBPyConnection, pid: int, name: str, **kw) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS player_season_pitching (player_id INTEGER, player_name "
        "VARCHAR, season INTEGER, ip VARCHAR, era VARCHAR, so INTEGER, bb INTEGER, hr INTEGER, "
        "hbp INTEGER, tbf INTEGER, team_id INTEGER DEFAULT 135)"
    )
    conn.execute(
        "INSERT INTO player_season_pitching (player_id, player_name, season, ip, era, so, bb, "
        "hr, hbp, tbf) VALUES (?,?,?,?,?,?,?,?,?,?)",
        [pid, name, 2026, kw["ip"], kw["era"], kw["so"], kw["bb"], kw["hr"], kw["hbp"], kw["tbf"]],
    )


def _batting_context(conn: duckdb.DuckDBPyConnection) -> None:
    """Roster + expected-stats rows a team_luck/player_luck detector needs."""
    conn.execute("CREATE TABLE IF NOT EXISTS team_rosters (player_id INTEGER, player_name VARCHAR)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS statcast_batting_expected (player_id INTEGER, player_name "
        "VARCHAR, year INTEGER, pa INTEGER, woba DOUBLE, est_woba DOUBLE)"
    )
    for i in range(6):
        conn.execute(
            "INSERT INTO statcast_batting_expected (player_id, player_name, year, pa, woba, "
            "est_woba) VALUES (?,?,?,?,?,?)",
            [900 + i, f"League, G{i}", 2026, 300, 0.320, 0.322],
        )
    conn.execute("INSERT INTO team_rosters VALUES (1, 'Machado, Manny')")
    # A raw wOBA well below xwOBA — the story fires regardless of park.
    conn.execute(
        "INSERT INTO statcast_batting_expected (player_id, player_name, year, pa, woba, "
        "est_woba) VALUES (1, 'Machado, Manny', 2026, 400, 0.270, 0.330)"
    )


def test_player_luck_discloses_park_share_without_moving_the_headline_number(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    from padres_analytics.detect.angles import _context, detect_player_luck

    _batting_context(padres_db)
    baseline_ctx = _context(padres_db, 2026, date(2026, 8, 16))
    assert baseline_ctx is not None
    baseline = detect_player_luck(baseline_ctx)
    assert baseline is not None
    assert not any(c.startswith("of that,") for c in baseline.caveats)

    _games(padres_db, _PADRES, home_runs=7, road_runs=10)
    park_ctx = _context(padres_db, 2026, date(2026, 8, 16))
    assert park_ctx is not None and park_ctx.park is not None
    adjusted = detect_player_luck(park_ctx)
    assert adjusted is not None

    # The printed "owed" number is exactly what was on the card before park
    # data existed — the design deliberately never touches it.
    assert adjusted.effect == baseline.effect
    assert any(c.startswith("of that,") for c in adjusted.caveats)


def test_pitcher_luck_discloses_park_share_without_moving_the_headline_number(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    from padres_analytics.detect.angles import _context, detect_pitcher_luck

    _batting_context(padres_db)  # _context() needs a league wOBA anchor regardless
    _fip_const(padres_db)
    padres_db.execute("INSERT INTO team_rosters VALUES (10, 'Lucky, Lou')")
    # A modest, realistic gap (raw ~0.73 runs, just above the 0.50 gate) — not
    # the blowout mismatch that would swamp park's ~31% share of it.
    _pitching(
        padres_db, 10, "Lucky, Lou", ip="40.0", era="2.80", so=35, bb=15, hr=3, hbp=1, tbf=165
    )

    baseline_ctx = _context(padres_db, 2026, date(2026, 8, 16))
    assert baseline_ctx is not None
    baseline = detect_pitcher_luck(baseline_ctx)
    assert baseline is not None
    assert not any(c.startswith("of that,") for c in baseline.caveats)

    _games(padres_db, _PADRES, home_runs=7, road_runs=10)
    park_ctx = _context(padres_db, 2026, date(2026, 8, 16))
    assert park_ctx is not None and park_ctx.park is not None
    adjusted = detect_pitcher_luck(park_ctx)
    assert adjusted is not None

    assert adjusted.effect == baseline.effect
    assert any(c.startswith("of that,") for c in adjusted.caveats)


def test_a_traded_player_is_left_unmapped_not_given_an_arbitrary_park(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    _games(padres_db, _PADRES, home_runs=7, road_runs=10)
    _games(padres_db, _COORS_TEAM, home_runs=13, road_runs=9)
    padres_db.execute(
        "CREATE TABLE IF NOT EXISTS player_season_batting (player_id INTEGER, "
        "season INTEGER, team_id INTEGER)"
    )
    for pid, team in ((1, _PADRES), (3, _PADRES), (3, _COORS_TEAM)):
        padres_db.execute(
            "INSERT INTO player_season_batting (player_id, season, team_id) VALUES (?, 2026, ?)",
            [pid, team],
        )

    by_player = player_park_factors(padres_db, 2026)
    _, unmapped = neutralize_leaderboard([(1, "Padre", 0.3), (3, "Traded", 0.3)], by_player)

    assert set(by_player) == {1} and unmapped == 1
