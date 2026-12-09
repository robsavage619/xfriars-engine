"""Tests for the deadline-history detector."""

from __future__ import annotations

from datetime import date

import duckdb

from padres_analytics.detect.trades import DeadlineHistoryDetector


def _conn(legs: list[tuple[int, str, str]]) -> duckdb.DuckDBPyConnection:
    """legs = (season, iso_date, player_name) acquired by SDP."""
    conn = duckdb.connect()
    conn.execute("CREATE SCHEMA hist")
    conn.execute("""
        CREATE TABLE hist.trade_player_unified (
            trade_season INTEGER, date DATE, to_team_bref VARCHAR, player_name VARCHAR
        )
    """)
    for season, d, name in legs:
        conn.execute(
            "INSERT INTO hist.trade_player_unified VALUES (?, ?, 'SDP', ?)", [season, d, name]
        )
    return conn


def test_deadline_history_counts_by_year_and_names_latest() -> None:
    legs = [
        (2023, "2023-07-31", "Player A"),
        (2024, "2024-07-30", "Tanner Scott"),
        (2024, "2024-07-30", "Jason Adam"),
        (2025, "2025-07-31", "Nestor Cortes"),
        (2025, "2025-07-31", "Ramón Laureano"),
        (2025, "2025-07-31", "Freddy Fermin"),
        (2024, "2024-03-13", "Dylan Cease"),  # March — not a deadline add, excluded
    ]
    cands = DeadlineHistoryDetector().run(_conn(legs), date(2026, 6, 16))
    assert len(cands) == 1
    f = cands[0].facts_json
    assert f["facts"]["latest_year"] == 2025
    assert f["facts"]["latest_additions"] == 3  # only July 2025 legs
    assert "added 3 players at the 2025 deadline" in f["headline"]
    assert "Nestor Cortes" in f["headline"]
    assert "2026 deadline" in f["headline"]
    # March acquisition (Cease) excluded from deadline counts
    rows = {r[0]: r[1] for r in f["rows"]}
    assert rows["2024"] == 2


def test_deadline_history_excludes_current_year() -> None:
    legs = [(y, f"{y}-07-31", f"P{y}") for y in (2022, 2023, 2024, 2025)]
    legs.append((2026, "2026-07-31", "Should Not Count"))  # current year excluded
    cands = DeadlineHistoryDetector().run(_conn(legs), date(2026, 6, 16))
    years = {r[0] for r in cands[0].facts_json["rows"]}
    assert "2026" not in years


def test_deadline_history_empty_without_data() -> None:
    assert DeadlineHistoryDetector().run(_conn([]), date(2026, 6, 16)) == []


def test_deadline_in_august_is_counted() -> None:
    """2022's deadline was Aug 2: calendar-July counting dropped Soto, Bell and Hader."""
    legs = [(y, f"{y}-07-31", f"P{y}") for y in (2019, 2021, 2023, 2024, 2025)]
    legs += [(2022, "2022-08-01", "Josh Hader"), (2022, "2022-08-02", "Juan Soto")]
    legs.append((2022, "2022-08-03", "After The Deadline"))  # the day after: excluded
    cands = DeadlineHistoryDetector().run(_conn(legs), date(2026, 6, 16))
    rows = {r[0]: r[1] for r in cands[0].facts_json["rows"]}
    assert rows["2022"] == 2


def test_deadline_history_includes_current_year_after_its_deadline() -> None:
    legs = [(y, f"{y}-07-31", f"P{y}") for y in (2023, 2024, 2025)]
    legs += [(2026, "2026-08-03", "Casey Mize"), (2026, "2026-08-03", "Robbie Ray")]
    cands = DeadlineHistoryDetector().run(_conn(legs), date(2026, 12, 9))
    f = cands[0].facts_json
    assert f["facts"]["latest_year"] == 2026
    assert "ahead of" not in f["headline"]


def test_deadline_rows_carry_names_and_deadline_date() -> None:
    """The nameplate card draws one plate per player, so names must match the count."""
    legs = [(y, f"{y}-07-31", f"P{y}") for y in (2023, 2024, 2025)]
    legs += [(2022, "2022-08-01", "Josh Hader"), (2022, "2022-08-02", "Juan Soto")]
    f = DeadlineHistoryDetector().run(_conn(legs), date(2026, 6, 16))[0].facts_json
    assert f["card_hint"] == "nameplates"
    assert f["title"] == "1 DEADLINE ADDITION IN 2025"
    assert f["source"] == "MLB Stats API transactions"
    by_year = {r[0]: r for r in f["rows"]}
    assert by_year["2022"][1:] == [2, "Josh Hader; Juan Soto", "Aug 2"]
    assert all(r[1] == (len(r[2].split("; ")) if r[2] else 0) for r in f["rows"])


def test_same_day_acquisitions_have_a_stable_order() -> None:
    """Several players land on one date; without a tie-break the row and its id change per run."""
    base = [(y, f"{y}-07-30", f"P{y}") for y in (2023, 2024)]
    day = [(2025, "2025-07-31", n) for n in ("Mason Miller", "Freddy Fermin", "JP Sears")]
    runs = [
        DeadlineHistoryDetector().run(_conn(base + order), date(2026, 6, 16))[0]
        for order in (day, day[::-1])
    ]
    assert runs[0].candidate_id == runs[1].candidate_id
    assert runs[0].facts_json["rows"][-1][2] == "Freddy Fermin; JP Sears; Mason Miller"
