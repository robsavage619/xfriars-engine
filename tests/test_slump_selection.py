from __future__ import annotations

import hashlib
import json
from pathlib import Path

import duckdb
import pytest

from padres_analytics.study.slump_selection import _season_rows, freeze, score, select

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


@pytest.fixture
def frozen(conn: duckdb.DuckDBPyConnection, tmp_path: Path) -> tuple[Path, str]:
    """Lists frozen on 2025, then a 2026 season where exactly hitters 1 to 4 rebound."""
    out = tmp_path / "f.json"
    digest = freeze(conn, 2025, out)
    conn.execute(
        "CREATE TABLE league_plate_appearances "
        "(season INTEGER, game_type VARCHAR, game_pk INTEGER, batter INTEGER, is_pa BOOLEAN)"
    )
    conn.execute(
        "INSERT INTO league_plate_appearances VALUES "
        "(2026, 'R', 100, 1, true), (2026, 'R', 101, 24, false), (2026, 'S', 102, 24, true)"
    )
    conn.execute("CREATE TABLE game_schedule (season INTEGER, game_type VARCHAR, status VARCHAR)")
    conn.execute(
        "INSERT INTO game_schedule VALUES (2026, 'R', 'F'), (2026, 'R', 'F'), (2026, 'R', 'C'), "
        "(2026, 'P', 'S')"
    )
    conn.execute("CREATE TABLE standings (season INTEGER, team_id INTEGER, wins INT, losses INT)")
    conn.execute("INSERT INTO standings VALUES (2026, 135, 90, 72)")
    rows = [(2026, i, 300, 0.331) for i in range(1, 5)]
    rows += [(2026, 5, 299, 0.400), (2026, 6, 300, 0.329)]
    rows += [(2026, i, 400, 0.300) for i in range(7, 24)]
    rows += [(2026, STAR, 10**9, 0.330)]
    conn.executemany("INSERT INTO statcast_batting_expected VALUES (?, ?, ?, ?)", rows)
    return out, digest


def test_score_reads_every_hitter_and_splits_the_outcome(
    conn: duckdb.DuckDBPyConnection, frozen: tuple[Path, str]
) -> None:
    got = score(conn, *frozen, _season_rows(conn, 2026)[1])
    assert got["season"] == 2026
    # combined order runs 1 to 24 and the PA sort 24 to 1, so the AUCs are 1 and 0
    primary = got["primary_rebound"]
    assert (primary["hitters"], primary["hits"]) == (24, 4)
    assert primary["auc"] == {"combined": 1.0, "pa_sort": 0.0, "history": 1.0}
    assert primary["combined_minus_pa"] == 1.0
    assert primary["ci95"] == [1.0, 1.0]
    assert primary["reading"] == "above zero"
    # 5 fell one PA short and 24 has no row; 6 played but fell short of the league mean
    assert got["reached_300"]["hits"] == 22
    assert got["rebound_if_played"]["hitters"] == 22
    assert got["rebound_if_played"]["hits"] == 4
    assert got["slots"]["5"]["combined"] == {"picks": 5, "reached_300": 4, "rebounds": 4}


def test_auc_by_hand(conn: duckdb.DuckDBPyConnection, frozen: tuple[Path, str]) -> None:
    conn.execute(
        "UPDATE statcast_batting_expected SET woba = 0.1 WHERE year = 2026 AND player_id < 4"
    )
    conn.execute(
        "UPDATE statcast_batting_expected SET woba = 0.4 WHERE year = 2026 AND player_id = 6"
    )
    # rebounds are 4 and 6: 19 + 18 misses sit below them, over 2 * 22 pairs
    got = score(conn, *frozen, _season_rows(conn, 2026)[1])["primary_rebound"]
    assert got["auc"]["combined"] == pytest.approx(37 / 44, abs=1e-4)
    assert got["auc"]["pa_sort"] == pytest.approx(7 / 44, abs=1e-4)
    assert got["ci95"][0] < got["combined_minus_pa"] < got["ci95"][1]


@pytest.mark.parametrize(
    ("sql", "match"),
    [
        ("INSERT INTO league_plate_appearances VALUES (2026, 'R', 101, 24, true)", "24"),
        ("DELETE FROM league_plate_appearances", "not a complete season"),
        (
            "UPDATE statcast_batting_expected SET woba = NULL WHERE year = 2026 AND player_id = 7",
            "null",
        ),
    ],
)
def test_data_gaps_block_scoring(
    conn: duckdb.DuckDBPyConnection, frozen: tuple[Path, str], sql: str, match: str
) -> None:
    conn.execute(sql)
    with pytest.raises(ValueError, match=match):
        score(conn, *frozen, _season_rows(conn, 2026)[1])


def test_a_changed_frozen_file_is_refused(
    conn: duckdb.DuckDBPyConnection, frozen: tuple[Path, str]
) -> None:
    path, digest = frozen
    path.write_text(path.read_text() + " ")
    with pytest.raises(ValueError, match="sha256"):
        score(conn, path, digest, _season_rows(conn, 2026)[1])


def test_reloaded_outcome_rows_are_refused(
    conn: duckdb.DuckDBPyConnection, frozen: tuple[Path, str]
) -> None:
    recorded = _season_rows(conn, 2026)[1]
    conn.execute("UPDATE statcast_batting_expected SET pa = 301 WHERE year = 2026 AND pa = 300")
    with pytest.raises(ValueError, match="rows do not match"):
        score(conn, *frozen, recorded)


def test_every_reading_is_named(conn: duckdb.DuckDBPyConnection, frozen: tuple[Path, str]) -> None:
    def reading(rebounders: list[int]) -> str:
        conn.execute(
            "UPDATE statcast_batting_expected SET woba = 0.1 WHERE year = 2026 AND pa < 900"
        )
        conn.execute(
            "UPDATE statcast_batting_expected SET woba = 0.5 "
            "WHERE year = 2026 AND list_contains(?, player_id)",
            [rebounders],
        )
        report = score(conn, *frozen, _season_rows(conn, 2026)[1])
        return report["primary_rebound"]["reading"]

    assert reading([20, 21, 22, 23]) == "below zero"
    assert reading([2, 12, 13, 23]) == "includes zero"
    assert reading([]) == "blocked: one class only"


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE standings SET wins = 80",
        "INSERT INTO game_schedule VALUES (2026, 'R', 'S')",
        "INSERT INTO game_schedule VALUES (2026, 'R', NULL)",
        "INSERT INTO game_schedule VALUES (2026, 'R', 'F')",
        "INSERT INTO league_plate_appearances VALUES (2026, 'R', 103, 1, true)",
        "DELETE FROM standings",
        "DELETE FROM game_schedule",
    ],
)
def test_an_incomplete_season_is_blocked(
    conn: duckdb.DuckDBPyConnection, frozen: tuple[Path, str], sql: str
) -> None:
    conn.execute(sql)
    with pytest.raises(ValueError, match="not a complete season"):
        score(conn, *frozen, _season_rows(conn, 2026)[1])


def test_exactly_160_games_passes_and_an_empty_season_does_not(
    conn: duckdb.DuckDBPyConnection, frozen: tuple[Path, str]
) -> None:
    conn.execute("UPDATE standings SET wins = 88, losses = 72")
    assert score(conn, *frozen, _season_rows(conn, 2026)[1])["season"] == 2026
    conn.execute("DELETE FROM game_schedule")
    conn.execute("DELETE FROM league_plate_appearances")
    with pytest.raises(ValueError, match="not a complete season"):
        score(conn, *frozen, _season_rows(conn, 2026)[1])
