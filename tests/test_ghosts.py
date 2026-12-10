"""Tests for the age-matched franchise bWAR comparison."""

from __future__ import annotations

from datetime import date

import duckdb
import pytest

from padres_analytics.detect import ghosts
from padres_analytics.detect.ghosts import AgeGhostDetector

AS_OF = date(2026, 12, 10)

# (mlb_id, name, birth_year, {season: bWAR as a Padre})
_PLAYERS = [
    (1, "Tony Gwynn", 1960, {1982: 0.5, 1983: 3.0, 1984: 6.0, 1985: 4.0, 1986: 5.0}),
    (2, "Dave Winfield", 1951, {1973: 2.0, 1974: 3.0, 1975: 4.0, 1976: 5.0, 1977: 6.0}),
    (3, "Young Star", 1999, {2022: 6.0, 2023: 7.0, 2024: 6.0, 2025: 6.0, 2026: 7.0}),
    (4, "Rookie Rate", 2003, {2026: 1.0}),
]


def _conn(*, star_war: float = 7.0) -> duckdb.DuckDBPyConnection:
    c = duckdb.connect()
    c.execute("CREATE SCHEMA hist")
    c.execute(
        "CREATE TABLE hist.bwar_player_seasons (mlb_id INT, name_common VARCHAR, "
        "year_id INT, team_id VARCHAR, war DOUBLE)"
    )
    c.execute("CREATE TABLE hist.mlb_people (mlb_player_id INT, birth_date DATE)")
    for pid, name, born, seasons in _PLAYERS:
        c.execute("INSERT INTO hist.mlb_people VALUES (?, ?)", [pid, f"{born}-06-01"])
        for year, war in seasons.items():
            w = star_war if (pid == 3 and year == 2026) else war
            c.execute(
                "INSERT INTO hist.bwar_player_seasons VALUES (?,?,?,'SDP',?)", [pid, name, year, w]
            )
    c.execute("INSERT INTO hist.bwar_player_seasons VALUES (3,'Young Star',2026,'LAD',50.0)")
    c.execute("INSERT INTO hist.bwar_player_seasons VALUES (9,'No Birthday',2026,'SDP',9.0)")
    return c


@pytest.fixture(autouse=True)
def _covered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ghosts, "_supported", lambda *_: True)


def test_leader_is_named_with_the_padre_who_is_next() -> None:
    (cand,) = AgeGhostDetector().run(_conn(), AS_OF)
    f = cand.facts_json["facts"]
    assert f["player_name"] == "Young Star" and f["age"] == 27
    assert (
        f["franchise_bwar"] == 32.0 and f["age_rank"] == 1
    )  # Winfield through 27: 20.0, Gwynn 18.5
    head = cand.facts_json["headline"]
    assert "more than any Padre at that age" in head and "Dave Winfield is next at 20.0" in head
    assert cand.claim_scope == "since_1969"


def test_only_padres_seasons_count() -> None:
    (cand,) = AgeGhostDetector().run(_conn(), AS_OF)
    assert cand.facts_json["facts"]["franchise_bwar"] == 32.0  # the 50.0 LAD season is excluded


def test_a_career_under_the_floor_or_without_a_birthday_is_skipped() -> None:
    names = [c.facts_json["facts"]["player_name"] for c in AgeGhostDetector().run(_conn(), AS_OF)]
    assert "Rookie Rate" not in names and "No Birthday" not in names


def test_second_place_names_who_is_ahead() -> None:
    c = _conn()
    c.execute("INSERT INTO hist.bwar_player_seasons VALUES (1,'Tony Gwynn',1981,'SDP',30.0)")
    (cand,) = AgeGhostDetector().run(c, AS_OF)  # Gwynn through 27 is now 48.5, ahead of 32.0
    assert cand.facts_json["facts"]["age_rank"] == 2
    assert "2nd-most at that age in club history, behind Tony Gwynn" in cand.facts_json["headline"]


def test_blocked_by_coverage_returns_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ghosts, "_supported", lambda *_: False)
    assert AgeGhostDetector().run(_conn(), AS_OF) == []


def test_series_is_a_running_total_in_sql_ending_on_the_ranked_total() -> None:
    (cand,) = AgeGhostDetector().run(_conn(), AS_OF)
    series = {s["player"]: s["points"] for s in cand.facts_json["series"]}
    star = series["Young Star"]
    assert star[0] == [23, 6.0] and star[-1] == [27, 32.0]
    assert [p[1] for p in star] == sorted(p[1] for p in star)
    assert series["Tony Gwynn"][-1][1] == 18.5  # through his age-26 season, all he had
