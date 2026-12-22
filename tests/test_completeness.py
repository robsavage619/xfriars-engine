"""A season is whole when a different source says so, not when it has rows."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date

import duckdb
import pytest

from padres_analytics.ingest.league_transactions import CLUB_IDS
from padres_analytics.storage import coverage as cov
from padres_analytics.storage.completeness import Official, measure_season

WINTER = date(2026, 12, 21)
PADRE, STAR = 135_00, 147_00


@pytest.fixture
def season(padres_db: duckdb.DuckDBPyConnection) -> duckdb.DuckDBPyConnection:
    """2025 and 2026 played in full: 30 clubs, 12 hitters each, 648 plate appearances a man.

    Every hitter bats 4 times in all 162 games, so totals agree across the season tables, the
    pitch table and the batted-ball table.
    """
    c = padres_db
    c.execute("CREATE TABLE clubs AS SELECT unnest(?::INTEGER[]) AS team", [list(CLUB_IDS)])
    c.execute("CREATE TABLE years AS SELECT unnest([2025, 2026]) AS y")
    c.execute(
        "CREATE TABLE men AS SELECT team * 100 + i AS pid, 'H' || (team * 100 + i) AS name, team "
        "FROM clubs, range(12) r(i)"
    )
    c.execute(
        "CREATE OR REPLACE TABLE standings AS SELECT team AS team_id, y AS season, 81 AS wins, "
        "81 AS losses, TIMESTAMP '2026-12-01' AS ingested_at FROM clubs, years"
    )
    # 81 pairings a round, 162 rounds: every club plays once a day.
    c.execute(
        "CREATE OR REPLACE TABLE game_schedule AS WITH t AS (SELECT team, row_number() OVER "
        "(ORDER BY team) - 1 AS k FROM clubs) SELECT (y * 100000 + d * 100 + h.k)::INTEGER AS "
        "game_pk, y AS season, (make_date(y, 4, 1) + d::INTEGER)::DATE AS game_date, "
        "'R' AS game_type, 'F' AS status, h.team AS home_team_id, a.team AS away_team_id, "
        "4 AS home_score, 3 AS away_score, TIMESTAMP '2026-12-01' AS ingested_at "
        "FROM years, range(162) g(d), t h JOIN t a ON a.k = h.k + 15"
    )
    c.execute(
        "CREATE OR REPLACE TABLE game_box AS SELECT game_pk, game_date FROM game_schedule "
        "WHERE 135 IN (home_team_id, away_team_id)"
    )
    c.execute(
        "CREATE OR REPLACE TABLE player_season_batting AS SELECT pid AS player_id, name AS "
        "player_name, y AS season, team AS team_id, 648 AS pa, 580 AS ab, 130 AS so, "
        "TIMESTAMP '2026-12-01' AS ingested_at FROM men, years"
    )
    c.execute(
        "CREATE OR REPLACE TABLE statcast_batting_expected AS SELECT pid AS player_id, name AS "
        "player_name, y AS year, 648 AS pa, 450 AS bip, TIMESTAMP '2026-12-01' AS ingested_at "
        "FROM men, years"
    )
    c.execute(
        "CREATE OR REPLACE TABLE statcast_batter_pitches AS SELECT pid AS batter_id, y AS season, "
        "'R' AS game_type, s.game_date, s.game_pk, (pid % 100) * 10 + n AS at_bat_number, "
        "1 AS pitch_number FROM men JOIN game_schedule s ON men.team IN (s.home_team_id, "
        "s.away_team_id) JOIN years ON y = s.season, range(4) p(n)"
    )
    return c


def _ok(c: duckdb.DuckDBPyConnection, cap: str, on: date = WINTER) -> tuple[bool, str]:
    return cov.can_support(cov.audit(c, on), cap)


BATTING, LUCK, TREND = cov.CAREER_BASELINE, cov.SEASON_LUCK, cov.APPROACH_TREND


def test_a_whole_season_backs_its_claims_and_shows_the_count(
    season: duckdb.DuckDBPyConnection,
) -> None:
    for cap in (BATTING, LUCK, cov.STANDINGS_RACE, cov.PARK_NEUTRAL, cov.TEAM_RESULTS):
        ok, why = _ok(season, cap)
        assert ok, why
    assert "7,776 of 7,776 plate appearances" in _ok(season, BATTING)[1]


@pytest.mark.parametrize(
    ("break_it", "cap", "says"),
    [
        (
            "DELETE FROM player_season_batting WHERE season = 2026 AND player_id <> 10800",
            BATTING,
            "648 of 233,280 plate appearances",
        ),
        (
            "DELETE FROM statcast_batting_expected WHERE year = 2026 AND player_id % 5 <> 0",
            LUCK,
            "of 233,280 plate appearances",
        ),
        ("DELETE FROM standings WHERE team_id <> 135", cov.STANDINGS_RACE, "1 of 30 clubs"),
        (
            "INSERT INTO statcast_batting_expected SELECT * FROM statcast_batting_expected",
            LUCK,
            "(200.0%)",
        ),
        (
            "DELETE FROM game_schedule WHERE month(game_date) = 6",
            cov.PARK_NEUTRAL,
            "of 2,430 finished games",
        ),
    ],
)
def test_a_season_with_rows_missing_or_doubled_backs_nothing(
    season: duckdb.DuckDBPyConnection, break_it: str, cap: str, says: str
) -> None:
    season.execute(break_it)
    ok, why = _ok(season, cap)
    assert not ok
    assert says in why


def test_a_short_source_does_not_condemn_the_whole_table_beside_it(
    season: duckdb.DuckDBPyConnection,
) -> None:
    season.execute("DELETE FROM statcast_batting_expected WHERE year = 2026 AND player_id % 5 <> 0")
    assert _ok(season, BATTING)[0]
    assert not _ok(season, LUCK)[0]


def test_missing_months_and_the_absent_regular_are_named(
    season: duckdb.DuckDBPyConnection,
) -> None:
    whole = measure_season(season, "statcast_batter_pitches", 2026)
    assert whole.ok and not whole.missing

    season.execute(f"DELETE FROM statcast_batter_pitches WHERE season = 2026 AND batter_id={PADRE}")
    league = measure_season(season, "statcast_batter_pitches", 2026)
    padres = measure_season(season, "statcast_batter_pitches", 2026, cohort="Padres")
    assert league.ok  # one hitter in 360 does not make a league average wrong
    assert padres.status == "PARTIAL"
    assert padres.missing == (f"H{PADRE} (0 of 648)",)
    ok, why = _ok(season, TREND)
    assert not ok and f"H{PADRE}" in why

    season.execute(
        "DELETE FROM statcast_batter_pitches WHERE season = 2026 AND month(game_date) = 6"
    )
    gone = measure_season(season, "statcast_batter_pitches", 2026)
    assert gone.status == "PARTIAL"
    assert sum("2026-06" in m for m in gone.missing) == 30 * 15


def test_a_change_claim_needs_the_season_before_to_be_whole(
    season: duckdb.DuckDBPyConnection,
) -> None:
    ok, why = _ok(season, TREND)
    assert ok, why
    season.execute(
        f"DELETE FROM statcast_batter_pitches WHERE season = 2025 AND batter_id <> {STAR}"
    )
    ok, why = _ok(season, TREND)
    assert not ok
    assert "2025 league: 648 of 233,280" in why
    # restoring the missing hitters restores the claim
    season.execute(
        "INSERT INTO statcast_batter_pitches SELECT batter_id, 2025, game_type, "
        "game_date - INTERVAL 1 YEAR, game_pk - 100000, at_bat_number, pitch_number "
        f"FROM statcast_batter_pitches WHERE season = 2026 AND batter_id <> {STAR}"
    )
    assert _ok(season, TREND)[0]


def test_a_named_cohort_is_judged_on_its_own_people(season: duckdb.DuckDBPyConnection) -> None:
    season.execute(
        f"DELETE FROM statcast_batter_pitches WHERE season = 2025 AND batter_id <> {STAR}"
    )
    season_of = lambda ids: measure_season(  # noqa: E731
        season, "statcast_batter_pitches", 2025, player_ids=ids
    )
    assert season_of([STAR]).ok
    assert season_of([STAR, PADRE]).status == "PARTIAL"
    assert season_of([999]).status == "UNMEASURED"


JUNE = date(2026, 6, 1)  # 61 days in


def _as_of_june(season: duckdb.DuckDBPyConnection) -> Callable[[str, int], object]:
    """Wind the store back to June 1; the result drops a table's last days before then."""
    cut: Callable[[str, int], object] = lambda table, days: season.execute(  # noqa: E731
        f"DELETE FROM {table} WHERE game_date > DATE '{JUNE}' - {days} AND year(game_date) = 2026"
    )
    cut("game_schedule", 0)
    cut("game_box", 0)
    season.execute("UPDATE standings SET wins = 31, losses = 31 WHERE season = 2026")
    season.execute(
        "UPDATE player_season_batting SET pa = 244, ab = 220, so = 45 WHERE season = 2026"
    )
    season.execute("UPDATE statcast_batting_expected SET pa = 244, bip = 170 WHERE year = 2026")
    return cut


def test_mid_season_allows_the_feed_lag_and_no_more(season: duckdb.DuckDBPyConnection) -> None:
    cut = _as_of_june(season)
    cut("statcast_batter_pitches", 3)
    ok, why = _ok(season, TREND, JUNE)
    assert ok, why
    cut("statcast_batter_pitches", 20)
    season.execute(  # one late game keeps the newest date fresh
        "INSERT INTO statcast_batter_pitches SELECT batter_id, season, game_type, "
        "DATE '2026-05-31', game_pk, at_bat_number, pitch_number FROM statcast_batter_pitches "
        "WHERE season = 2026 LIMIT 1"
    )
    ok, why = _ok(season, TREND, JUNE)
    assert not ok and "plate appearances" in why


def test_the_feed_lag_does_not_excuse_a_hole_in_an_earlier_week(
    season: duckdb.DuckDBPyConnection,
) -> None:
    cut = _as_of_june(season)
    cut("game_box", 3)
    cut("statcast_batter_pitches", 3)
    for cap in (TREND, cov.TEAM_RESULTS):
        ok, why = _ok(season, cap, JUNE)
        assert ok, why
    for table in ("game_box", "statcast_batter_pitches"):
        season.execute(
            f"DELETE FROM {table} WHERE game_date BETWEEN DATE '2026-05-04' AND DATE '2026-05-06'"
        )
    for cap in (TREND, cov.TEAM_RESULTS):
        ok, why = _ok(season, cap, JUNE)
        assert not ok and "missing 2026-05-04 game" in why


def test_two_short_feeds_cannot_vouch_for_each_other(season: duckdb.DuckDBPyConnection) -> None:
    season.execute("DELETE FROM player_season_batting WHERE player_id % 100 > 3")
    season.execute("DELETE FROM statcast_batting_expected WHERE player_id % 100 > 3")
    ok, why = _ok(season, LUCK)
    assert not ok
    assert "2,430 games" in why


def test_league_size_by_era() -> None:
    clubs = {y: Official(duckdb.connect(), y).clubs for y in (1900, 1930, 1969, 1993, 2026)}
    assert clubs == {1900: 0, 1930: 16, 1969: 24, 1993: 28, 2026: 30}
