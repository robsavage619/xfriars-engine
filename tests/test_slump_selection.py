from __future__ import annotations

import hashlib
import json
from pathlib import Path

import duckdb
import pytest

from padres_analytics.study.slump_selection import freeze, select

STAR = 999


@pytest.fixture
def conn() -> duckdb.DuckDBPyConnection:
    """Twenty-four weak regulars; a higher ID has more PA, a lower ID has the better history."""
    c = duckdb.connect(":memory:")
    c.execute(
        "CREATE TABLE statcast_batting_expected "
        "(year INTEGER, player_id INTEGER, pa INTEGER, woba DOUBLE)"
    )
    for year in (2023, 2024, 2025):
        rows = [(year, i, 300 + i, 0.300 - i / 1000) for i in range(1, 25)]
        rows += [(year, STAR, 20000, 0.340), (year, 500, 299, 0.200), (year, 501, 49, 0.900)]
        c.executemany("INSERT INTO statcast_batting_expected VALUES (?, ?, ?, ?)", rows)
    return c


def test_eligibility_and_league_mean(conn: duckdb.DuckDBPyConnection) -> None:
    got = select(conn, 2025)
    pool = [(300 + i, 0.300 - i / 1000) for i in range(1, 25)] + [(20000, 0.340), (299, 0.200)]
    mean = sum(p * w for p, w in pool) / sum(p for p, _ in pool)
    assert got["eligible"] == 24
    assert got["league_woba"]["2025"] == pytest.approx(mean, abs=1e-6)


def test_tied_rank_sums_fall_to_history(conn: duckdb.DuckDBPyConnection) -> None:
    # every rank-sum is 25 here, so the history order decides the whole list
    five = select(conn, 2025)["lists"]["5"]
    assert five["pa_sort"] == [24, 23, 22, 21, 20]
    assert five["combined"] == [1, 2, 3, 4, 5]
    assert five["combined_only"] == [1, 2, 3, 4, 5]


def test_history_weights_recent_years_more(conn: duckdb.DuckDBPyConnection) -> None:
    conn.execute(
        "DELETE FROM statcast_batting_expected WHERE player_id IN (23, 24) AND year < 2025"
    )
    conn.execute("UPDATE statcast_batting_expected SET pa = 400, woba = 0.2 WHERE player_id > 22")
    conn.execute("UPDATE statcast_batting_expected SET pa = 20000 WHERE player_id = 999")
    conn.execute("UPDATE statcast_batting_expected SET woba = 0.34 WHERE player_id = 999")
    conn.execute(
        "INSERT INTO statcast_batting_expected VALUES (2023, 23, 400, 0.5), (2024, 24, 400, 0.5)"
    )
    order = select(conn, 2025)["lists"]["20"]["combined"]
    # equal PA puts 23 ahead on the ID tie-break, so only the heavier 2024 weight lifts 24
    assert order.index(24) < order.index(23)


def test_later_seasons_cannot_change_the_lists(conn: duckdb.DuckDBPyConnection) -> None:
    before = select(conn, 2025)
    conn.execute(
        "INSERT INTO statcast_batting_expected SELECT 2026, player_id, 700, 0.500 "
        "FROM statcast_batting_expected WHERE year = 2025"
    )
    assert select(conn, 2025) == before


def test_missing_history_season_is_refused(conn: duckdb.DuckDBPyConnection) -> None:
    conn.execute("DELETE FROM statcast_batting_expected WHERE year = 2024")
    with pytest.raises(ValueError, match="2024"):
        select(conn, 2025)


def test_freeze_hashes_the_file_and_never_overwrites(
    conn: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    out = tmp_path / "lists.json"
    digest = freeze(conn, 2025, out)
    assert digest == hashlib.sha256(out.read_bytes()).hexdigest()
    assert json.loads(out.read_text()) == select(conn, 2025)
    with pytest.raises(FileExistsError):
        freeze(conn, 2025, out)


@pytest.fixture
def uneven() -> duckdb.DuckDBPyConnection:
    """Seasons with different league means, set by one huge-PA hitter, plus boundary rows."""
    c = duckdb.connect(":memory:")
    c.execute(
        "CREATE TABLE statcast_batting_expected "
        "(year INTEGER, player_id INTEGER, pa INTEGER, woba DOUBLE)"
    )
    rows: list[tuple[int, int, int, float | None]] = [
        (2023, STAR, 1000, 0.360),
        (2024, STAR, 1000, 0.320),
        (2025, STAR, 10**9, 0.340),
        (2023, 1, 1000, 0.300),
        (2024, 2, 50, 0.320),
        (2024, 3, 49, 0.900),
        (2025, 1, 300, 0.300),
        (2025, 40, 299, 0.200),
        (2025, 41, 600, None),
    ]
    rows += [(2025, i, 400, 0.300) for i in range(2, 25)]
    c.executemany("INSERT INTO statcast_batting_expected VALUES (?, ?, ?, ?)", rows)
    return c


def test_history_score_matches_hand_arithmetic(uneven: duckdb.DuckDBPyConnection) -> None:
    got = select(uneven, 2025)
    # 2023 mean .330 (two hitters, 1000 PA each), 2024 mean .320, 2025 mean .340
    assert got["league_woba"] == {"2023": 0.33, "2024": 0.32, "2025": 0.34}
    score = got["history_score"]
    # 1: (3*300*-.04 + 1*1000*-.03) / (660 + 900 + 1000)
    assert score["1"] == pytest.approx(-66 / 2560, abs=1e-6)
    # 2: 2024 counts at exactly 50 PA: (3*400*-.04 + 2*50*0) / (660 + 1200 + 100)
    assert score["2"] == pytest.approx(-48 / 1960, abs=1e-6)
    # 3: its 49-PA 2024 row adds nothing to either sum
    assert score["3"] == pytest.approx(-48 / 1860, abs=1e-6)


def test_boundaries_and_nulls(uneven: duckdb.DuckDBPyConnection) -> None:
    got = select(uneven, 2025)
    assert got["eligible"] == 24
    assert "1" in got["history_score"]
    assert not {"40", "41"} & set(got["history_score"])


def test_every_tie_falls_to_the_lower_id(uneven: duckdb.DuckDBPyConnection) -> None:
    got = select(uneven, 2025)
    five = got["lists"]["5"]
    # 2 leads on history; 3 to 24 tie on history and on PA
    assert list(got["history_score"])[:4] == ["2", "1", "3", "4"]
    assert five["pa_sort"] == [2, 3, 4, 5, 6]
    assert five["combined"] == [2, 3, 4, 5, 6]


def test_unshared_picks_are_the_set_differences(conn: duckdb.DuckDBPyConnection) -> None:
    twenty = select(conn, 2025)["lists"]["20"]
    assert twenty["combined"] == list(range(1, 21))
    assert twenty["pa_sort"] == list(range(24, 4, -1))
    assert twenty["combined_only"] == [1, 2, 3, 4]
    assert twenty["pa_sort_only"] == [21, 22, 23, 24]


def test_input_hash_moves_with_woba(conn: duckdb.DuckDBPyConnection) -> None:
    before = select(conn, 2025)["input_sha256"]
    conn.execute("UPDATE statcast_batting_expected SET woba = 0.201 WHERE player_id = 500")
    assert select(conn, 2025)["input_sha256"] != before


def test_rank_sum_tie_prefers_history_over_lower_id(conn: duckdb.DuckDBPyConnection) -> None:
    # mirror the fixture: now the higher ID has the better history and the lower ID more PA
    conn.execute(
        "UPDATE statcast_batting_expected SET pa = 325 - player_id, "
        "woba = 0.275 + player_id / 1000.0 WHERE player_id < 25"
    )
    assert select(conn, 2025)["lists"]["5"]["combined"] == [24, 23, 22, 21, 20]
