"""The park bias the engine cannot fix yet, and must therefore declare."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

from padres_analytics.detect.angles import StoryAngle, _apply_park_caveat
from padres_analytics.storage.coverage import (
    PARK_CAVEAT,
    PARK_NEUTRAL,
    audit,
    can_support,
    park_caveat,
)

if TYPE_CHECKING:
    import duckdb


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


def test_park_adjustment_is_unsupported_and_says_why(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """game_schedule has had a schema and no writer, so venue is unknown."""
    ok, reason = can_support(audit(padres_db), PARK_NEUTRAL)
    assert not ok
    assert "game_schedule" in reason or "venue" in reason.lower()


def test_the_caveat_fires_while_the_adjustment_is_missing(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    assert park_caveat(padres_db) == PARK_CAVEAT


def test_league_comparative_angles_are_stamped(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """A league percentile ranks a Padre against hitters in other parks."""
    angles = [_angle("player_luck"), _angle("approach_outlier")]
    _apply_park_caveat(padres_db, angles)
    for a in angles:
        assert PARK_CAVEAT in a.caveats
        assert "412 PA, 2026" in a.caveats  # existing caveats survive


def test_franchise_internal_angles_are_left_alone(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """A Padres-only comparison is same-park; the caveat would be noise."""
    angles = [_angle("manager_history")]
    _apply_park_caveat(padres_db, angles)
    assert PARK_CAVEAT not in angles[0].caveats


def test_stamping_is_idempotent(padres_db: duckdb.DuckDBPyConnection) -> None:
    """Re-running a discovery must not print the caveat twice on one card."""
    angles = [_angle("player_luck")]
    _apply_park_caveat(padres_db, angles)
    _apply_park_caveat(padres_db, angles)
    assert angles[0].caveats.count(PARK_CAVEAT) == 1


def test_the_caveat_disappears_once_venue_data_lands(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """The declaration is data-driven, not a hardcoded string on every card.

    Populating game_schedule for the current season is what retires it — so the
    caveat cannot outlive the gap it describes.
    """
    current = padres_db.execute("SELECT MAX(year) FROM statcast_batting_expected").fetchone()
    season = int(current[0]) if current and current[0] else date.today().year
    for pk in range(3):
        padres_db.execute(
            "INSERT INTO game_schedule (game_pk, season, game_date, home_team_id, "
            "away_team_id, venue_id, venue_name) VALUES (?, ?, ?, 135, 119, 2680, 'Petco Park')",
            [pk, season, date(season, 6, 1)],
        )
    assert park_caveat(padres_db) is None

    angles = [_angle("player_luck")]
    _apply_park_caveat(padres_db, angles)
    assert PARK_CAVEAT not in angles[0].caveats
