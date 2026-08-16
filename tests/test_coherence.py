"""Cross-level coherence — the parts and the whole must be able to both be true."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

from padres_analytics.detect.angles import Stat, StoryAngle
from padres_analytics.detect.reconcile import check_coherence

if TYPE_CHECKING:
    import duckdb

_AS_OF = date(2026, 8, 16)


def _angle(key: str, stats: list[Stat], *, subject_id: int | None = None, direction: str = "up"):
    return StoryAngle(
        key=key,
        subject=f"subject-{subject_id or 'team'}",
        title="T",
        headline="h",
        thesis="t",
        direction=direction,
        effect=1.0,
        reliability=0.5,
        interest=1.0,
        confidence="moderate",
        as_of=_AS_OF,
        subject_id=subject_id,
        stats=stats,
    )


def _roster(conn: duckdb.DuckDBPyConnection, players: list[tuple[int, float]]) -> None:
    """A roster plus the per-player rows a team wOBA decomposes into."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS team_rosters (player_id INTEGER, player_name VARCHAR, "
        "season INTEGER, status VARCHAR, team_id INTEGER)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS statcast_batting_expected (player_id INTEGER, year INTEGER, "
        "pa INTEGER, woba DOUBLE, est_woba DOUBLE, player_name VARCHAR)"
    )
    for pid, woba in players:
        conn.execute(
            "INSERT INTO team_rosters (player_id, player_name, season, status, team_id) "
            "VALUES (?, ?, 2026, 'ACTIVE', 135)",
            [pid, f"P{pid}"],
        )
        conn.execute(
            "INSERT INTO statcast_batting_expected (player_id, year, pa, woba, est_woba, "
            "player_name) VALUES (?, 2026, 200, ?, ?, ?)",
            [pid, woba, woba, f"P{pid}"],
        )


def test_a_coherent_board_is_silent(padres_db: duckdb.DuckDBPyConnection) -> None:
    """No team claim, or a team value inside its parts, means nothing to report."""
    _roster(padres_db, [(1, 0.300), (2, 0.340), (3, 0.380)])
    angles = [_angle("team_luck", [Stat("team_woba", 0.340, "woba", "wOBA", 600)])]
    assert check_coherence(padres_db, angles, 2026) == []


def test_a_team_value_outside_its_own_parts_is_caught(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """A weighted mean cannot exceed its inputs — this is arithmetic, not judgment.

    The real bug it catches: the aggregate and the player rows computed over
    different populations (stale roster filter, wrong season, leaked team id).
    """
    _roster(padres_db, [(1, 0.300), (2, 0.310), (3, 0.320)])
    angles = [_angle("team_luck", [Stat("team_woba", 0.395, "woba", "wOBA", 600)])]
    complaints = check_coherence(padres_db, angles, 2026)
    assert len(complaints) == 1
    assert "outside its own parts" in complaints[0]


def test_a_player_read_pointing_the_wrong_way_is_caught(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """'Carrying the offense' on a player below the team mean is backwards."""
    _roster(padres_db, [(1, 0.250), (2, 0.340), (3, 0.400)])
    angles = [
        _angle("team_luck", [Stat("team_woba", 0.330, "woba", "wOBA", 600)]),
        _angle("player_luck", [], subject_id=1, direction="up"),  # .250, below .330
    ]
    complaints = check_coherence(padres_db, angles, 2026)
    assert len(complaints) == 1
    assert "sits below the team's" in complaints[0]


def test_a_player_read_that_agrees_with_the_team_is_silent(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    _roster(padres_db, [(1, 0.250), (2, 0.340), (3, 0.400)])
    angles = [
        _angle("team_luck", [Stat("team_woba", 0.330, "woba", "wOBA", 600)]),
        _angle("player_luck", [], subject_id=3, direction="up"),  # .400, above .330
    ]
    assert check_coherence(padres_db, angles, 2026) == []


def test_a_board_with_no_team_claim_has_nothing_to_contradict(
    padres_db: duckdb.DuckDBPyConnection,
) -> None:
    """This is a contradiction detector, not a coverage gate."""
    _roster(padres_db, [(1, 0.300), (2, 0.340)])
    angles = [_angle("player_luck", [], subject_id=1)]
    assert check_coherence(padres_db, angles, 2026) == []


def test_too_few_parts_to_decompose_is_silent(padres_db: duckdb.DuckDBPyConnection) -> None:
    """One player is not a decomposition; complaining would be noise."""
    _roster(padres_db, [(1, 0.300)])
    angles = [_angle("team_luck", [Stat("team_woba", 0.395, "woba", "wOBA", 600)])]
    assert check_coherence(padres_db, angles, 2026) == []


def test_no_roster_is_silent(padres_db: duckdb.DuckDBPyConnection) -> None:
    angles = [_angle("team_luck", [Stat("team_woba", 0.395, "woba", "wOBA", 600)])]
    assert check_coherence(padres_db, angles, 2026) == []
