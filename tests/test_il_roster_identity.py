"""IL replacement by roster snapshots: the rule as written, cached offline, with both counts."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import pytest

from padres_analytics.study import il_replacement as il
from padres_analytics.study import il_roster_identity as ri

PADRES = 135
EL_PASO = 4904
INJURED = 1


def _roster(**players: str) -> ri.Roster:
    return {int(k[1:]): v for k, v in players.items()}


def test_exactly_one_new_pitcher_identifies() -> None:
    before = _roster(p1="P", p2="P", p3="C")
    after = _roster(p2="P", p3="C", p4="P", p5="SS")

    got = ri.identify_from_rosters(INJURED, before, after)

    assert got.status == ri.ADDED_ONE and got.replacement_id == 4


def test_the_injured_pitcher_is_never_the_replacement() -> None:
    got = ri.identify_from_rosters(INJURED, _roster(p2="P"), _roster(p2="P", p1="P"))

    assert got.status == ri.ADDED_NONE and got.replacement_id is None


def test_several_added_pitchers_stay_unidentified_and_are_listed() -> None:
    got = ri.identify_from_rosters(INJURED, _roster(p2="P"), _roster(p2="P", p4="P", p5="TWP"))

    assert got.status == ri.ADDED_SEVERAL and got.replacement_id is None
    assert got.added == (4, 5)


def test_a_hitter_added_is_not_a_replacement() -> None:
    got = ri.identify_from_rosters(INJURED, _roster(p2="P"), _roster(p2="P", p6="1B"))

    assert got.status == ri.ADDED_NONE


def test_an_injured_list_activation_is_flagged_not_dropped() -> None:
    got = ri.identify_from_rosters(INJURED, _roster(p2="P"), _roster(p2="P", p4="P"), {4})

    assert got.status == ri.ADDED_ONE and got.returned_from_injured_list


class FakeSource:
    def __init__(self, rows: dict[tuple[str, date], list[dict[str, Any]]]) -> None:
        self.rows = rows
        self.calls = 0

    def roster(
        self,
        team_id: int = PADRES,
        season: int | None = None,
        roster_type: str = "40Man",
        on: date | None = None,
    ) -> list[dict[str, Any]]:
        self.calls += 1
        assert team_id == PADRES and on is not None
        return self.rows.get((roster_type, on), [])


def _rows(**players: str) -> list[dict[str, Any]]:
    return [{"player_id": int(k[1:]), "position_code": v} for k, v in players.items()]


def test_a_roster_is_fetched_once_then_read_from_the_cache(tmp_path: Path) -> None:
    day = date(2022, 5, 9)
    source = FakeSource({(ri.ACTIVE, day): _rows(p2="P")})

    assert ri.load_roster(tmp_path, ri.ACTIVE, day) is None
    first = ri.load_roster(tmp_path, ri.ACTIVE, day, source)
    second = ri.load_roster(tmp_path, ri.ACTIVE, day, source)

    assert first == second == {2: "P"} and source.calls == 1


def test_eligibility_uses_the_forty_man_off_the_active_roster() -> None:
    active_before = _roster(p2="P")
    forty_before = _roster(p1="P", p2="P", p4="P", p7="P")
    forty_after = _roster(p1="P", p2="P", p4="P", p7="P", p9="P")

    on_it = ri.eligibility(INJURED, 4, active_before, forty_before, forty_after)
    outside = ri.eligibility(INJURED, 9, active_before, forty_before, forty_after)
    already_active = ri.eligibility(INJURED, 2, active_before, forty_before, forty_after)

    assert on_it.in_pool_before and on_it.in_pool_after and on_it.size_before == 2
    assert not outside.on_forty_before and not outside.in_pool_before and outside.in_pool_after
    assert not already_active.in_pool_before


@pytest.fixture
def conn() -> duckdb.DuckDBPyConnection:
    c = duckdb.connect(":memory:")
    c.execute(
        "CREATE TABLE transaction_legs (transaction_id INTEGER, leg_index INTEGER, "
        "txn_date DATE, effective_date DATE, type_code VARCHAR, description VARCHAR, "
        "from_team_id INTEGER, to_team_id INTEGER, player_id INTEGER, player_name VARCHAR, "
        "payload_sha256 VARCHAR DEFAULT 'a', "
        "first_observed_at TIMESTAMP DEFAULT '2026-12-14 00:00:00')"
    )
    c.execute("CREATE TABLE milb_clubs (season INTEGER, team_id INTEGER, parent_org_id INTEGER)")
    c.execute("INSERT INTO milb_clubs VALUES (2022, ?, ?)", [EL_PASO, PADRES])
    c.execute(
        "CREATE TABLE roster_snapshots (snapshot_id VARCHAR, team_id INTEGER, "
        "roster_type VARCHAR, captured_at TIMESTAMP)"
    )
    c.execute("CREATE TABLE roster_snapshot_players (snapshot_id VARCHAR, player_id INTEGER)")
    rows = [
        (1, "2022-05-10", "SC", "San Diego Padres placed RHP P1 on the 15-day injured list.", 1),
        (2, "2022-05-11", "CU", "San Diego Padres recalled RHP P2 from El Paso.", 2),
        (3, "2022-07-10", "SC", "San Diego Padres placed RHP P3 on the 15-day injured list.", 3),
    ]
    for tx, day, kind, text, pid in rows:
        c.execute(
            "INSERT INTO transaction_legs "
            "(transaction_id, leg_index, txn_date, effective_date, type_code, description, "
            "from_team_id, to_team_id, player_id, player_name) "
            "VALUES (?, 0, ?, NULL, ?, ?, NULL, ?, ?, ?)",
            [tx, day, kind, text, PADRES, pid, f"P{pid}"],
        )
    return c


def _cache(tmp_path: Path) -> Path:
    cache = tmp_path / "rosters"
    cache.mkdir()
    files = {
        (ri.ACTIVE, "2022-05-09"): _rows(p5="P", p6="P"),
        (ri.ACTIVE, "2022-05-12"): _rows(p2="P", p5="P", p6="P"),
        (ri.FORTY, "2022-05-09"): _rows(p1="P", p2="P", p5="P", p6="P"),
        (ri.FORTY, "2022-05-12"): _rows(p2="P", p5="P", p6="P"),
        (ri.ACTIVE, "2022-07-09"): _rows(p5="P", p6="P"),
        (ri.ACTIVE, "2022-07-12"): _rows(p5="P", p6="P", p8="P"),
        (ri.FORTY, "2022-07-09"): _rows(p3="P", p5="P", p6="P"),
        (ri.FORTY, "2022-07-12"): _rows(p3="P", p5="P", p6="P", p8="P"),
    }
    for (kind, day), rows in files.items():
        (cache / f"{kind}_{day}.json").write_text(json.dumps(rows))
    return cache


def test_transaction_identifications_are_kept_and_the_roster_rule_adds_the_rest(
    conn: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    recounted, combined = ri.run(conn, _cache(tmp_path))

    by_day = {str(o.pairing.placement.day): o for o in combined.outcomes}
    assert by_day["2022-05-10"].method == "transaction"
    assert by_day["2022-05-10"].replacement_id == 2
    assert by_day["2022-07-10"].method == "roster"
    assert by_day["2022-07-10"].replacement_id == 8
    assert (combined.frozen_alone, combined.combined, combined.total) == (1, 2, 2)
    assert recounted.identified == 1


def test_the_eligibility_rate_has_its_denominator_and_the_outside_selection_is_counted(
    conn: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    _, combined = ri.run(conn, _cache(tmp_path))

    # P2 was on the 40-man and off the active roster the day before; P8 was selected from
    # outside it, so he is in the after-state pool only.
    assert (combined.eligible_before, combined.eligible_after) == (1, 2)
    assert combined.selected_from_outside == 1
    assert combined.pool_rate_before == 0.5


def test_a_missing_roster_is_an_error_not_an_empty_roster(
    conn: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    with pytest.raises(FileNotFoundError, match="not cached"):
        ri.run(conn, tmp_path / "empty")


def test_the_report_and_the_revision_carry_both_counts_and_the_disclosure(
    conn: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    recounted, combined = ri.run(conn, _cache(tmp_path))

    text = ri.render(recounted, combined)
    revision = ri.proposed_revision(recounted, combined)

    assert "Post-hoc change, not pre-registered" in text
    assert "frozen transaction rule alone: 1 of 2" in text
    assert "identified combined: 2 of 2 (bar 30) -> FAILS" in text
    assert revision["post_hoc"] is True and revision["criteria_met"] is False
    assert revision["counts"]["identified_frozen_rule_alone"] == 1
    assert revision["counts"]["identified_combined"] == 2
    assert "Post-hoc change, not pre-registered" in revision["blocked_reason_addendum"]
    assert revision["rule_sha256"] == ri.RULE_SHA256


def test_the_api_forty_man_comparison_counts_matches(
    conn: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    _, combined = ri.run(conn, _cache(tmp_path))

    assert combined.replay_days == 2 and combined.replay_days_equal == 0
    assert combined.replay_diffs[0]["api"] == 4


def test_every_needed_roster_is_listed_once(
    conn: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    pairings = il.recount(conn).pairings

    wanted = ri.needed_rosters(pairings)

    assert len(wanted) == len(set(wanted)) == 8
    assert (ri.ACTIVE, date(2022, 5, 9)) in wanted and (ri.FORTY, date(2022, 7, 12)) in wanted


def test_one_pitcher_cannot_stand_for_two_placements_without_being_flagged(
    conn: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    conn.execute(
        "INSERT INTO transaction_legs "
        "(transaction_id, leg_index, txn_date, effective_date, type_code, description, "
        "from_team_id, to_team_id, player_id, player_name) VALUES (4, 0, '2022-07-10', NULL, 'SC', "
        "'San Diego Padres placed RHP P7 on the 15-day injured list.', NULL, ?, 7, 'P7')",
        [PADRES],
    )
    _, combined = ri.run(conn, _cache(tmp_path))

    assert combined.combined == 3  # both July placements take the same added pitcher
    assert combined.shared_replacement == 2
    assert "share one replacement" in ri.render(il.recount(conn), combined)
