"""IL replacement collection: the frozen pairing rule, the records-based pool and the recount."""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from padres_analytics.study import il_replacement as il

PADRES = 135
EL_PASO = 4904
OTHER = 999
_TX = iter(range(1, 10_000))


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
    return c


def leg(
    c: duckdb.DuckDBPyConnection,
    day: str,
    type_code: str,
    description: str,
    player: int | None,
    *,
    to: int | None = PADRES,
    frm: int | None = None,
    tx: int | None = None,
    index: int = 0,
) -> None:
    c.execute(
        "INSERT INTO transaction_legs "
        "(transaction_id, leg_index, txn_date, effective_date, type_code, description, "
        "from_team_id, to_team_id, player_id, player_name) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [tx or next(_TX), index, day, None, type_code, description, frm, to, player, f"P{player}"],
    )


def placed(c: duckdb.DuckDBPyConnection, day: str, player: int, hand: str = "RHP") -> None:
    leg(
        c,
        day,
        "SC",
        f"San Diego Padres placed {hand} P{player} on the 15-day injured list.",
        player,
    )


def recalled(
    c: duckdb.DuckDBPyConnection, day: str, player: int | None, hand: str = "RHP", **kw: int
) -> None:
    leg(
        c, day, "CU", f"San Diego Padres recalled {hand} P{player} from El Paso Chihuahuas.",
        player, frm=EL_PASO, **kw,
    )  # fmt: skip


def result(c: duckdb.DuckDBPyConnection, day: str, player: int) -> il.Pairing:
    placements, every = il.load_placements(c)
    pairs = il.pair_placements(placements, il.load_recalls(c), every)
    (hit,) = [p for p in pairs if p.placement.player_id == player and str(p.placement.day) == day]
    return hit


def test_one_placement_and_one_recall_is_identified_with_both_legs(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    placed(conn, "2022-05-10", 1)
    recalled(conn, "2022-05-11", 2)

    got = result(conn, "2022-05-10", 1)

    assert got.status == il.IDENTIFIED and got.replacement is not None
    assert got.replacement.player_id == 2
    assert got.placement.ref().endswith("2022-05-10 SC")


def test_no_recall_is_a_visible_unmatched_and_a_nearby_recall_is_not_used(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    placed(conn, "2022-05-10", 1)
    recalled(conn, "2022-05-13", 2)

    got = result(conn, "2022-05-10", 1)

    assert got.status == il.NO_RECALL and got.replacement is None
    assert [r.player_id for r in got.nearby_recalls] == [2]


def test_two_placements_in_a_window_are_not_paired_greedily(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    placed(conn, "2022-05-10", 1)
    placed(conn, "2022-05-11", 3)
    recalled(conn, "2022-05-10", 2)
    recalled(conn, "2022-05-11", 4)

    first, second = (result(conn, "2022-05-10", 1), result(conn, "2022-05-11", 3))

    assert first.status == il.SEVERAL_BOTH and first.replacement is None
    # The rule looks forward from each placement, so the later one sees only itself and
    # one recall. It is counted as the frozen rule counts it, and the report also gives
    # the count with windows that look both ways.
    assert second.status == il.IDENTIFIED
    assert il.recount(conn).identified_symmetric == 0


def test_two_recalls_in_a_window_are_unidentified(conn: duckdb.DuckDBPyConnection) -> None:
    placed(conn, "2022-05-10", 1)
    recalled(conn, "2022-05-10", 2)
    recalled(conn, "2022-05-11", 3)

    assert result(conn, "2022-05-10", 1).status == il.SEVERAL_RECALLS


def test_the_injured_pitchers_own_recall_is_not_a_replacement(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    placed(conn, "2022-05-10", 1)
    recalled(conn, "2022-05-10", 1)

    got = result(conn, "2022-05-10", 1)

    assert got.status == il.ONLY_SELF_RECALL and got.replacement is None


def test_a_self_recall_beside_one_other_is_flagged_and_not_literal(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    placed(conn, "2022-05-10", 1)
    recalled(conn, "2022-05-10", 1)
    recalled(conn, "2022-05-10", 2)

    got = result(conn, "2022-05-10", 1)

    assert got.status == il.IDENTIFIED and got.self_recall_in_window
    assert not got.identified_literal


def test_bare_p_descriptions_are_excluded(conn: duckdb.DuckDBPyConnection) -> None:
    placed(conn, "2022-05-10", 1)
    leg(conn, "2022-05-10", "CU", "San Diego Padres recalled P P2 from El Paso.", 2, frm=EL_PASO)

    assert result(conn, "2022-05-10", 1).status == il.NO_RECALL


def test_a_second_leg_with_no_player_id_restates_the_named_leg(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    placed(conn, "2022-05-10", 1)
    tx = next(_TX)
    leg(
        conn,
        "2022-05-10",
        "SE",
        "San Diego Padres selected the contract of RHP P2,  and  x",
        2,
        tx=tx,
    )
    text = "San Diego Padres selected the contract of RHP P2,  and  x"
    leg(conn, "2022-05-10", "SE", text, None, tx=tx, index=1)

    assert result(conn, "2022-05-10", 1).status == il.IDENTIFIED


def test_a_recall_with_no_player_id_and_no_named_leg_blocks_the_match(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    placed(conn, "2022-05-10", 1)
    recalled(conn, "2022-05-10", None)

    got = result(conn, "2022-05-10", 1)

    assert got.status == il.UNNAMED_RECALL and got.replacement is None


def test_first_time_and_in_season_filters(conn: duckdb.DuckDBPyConnection) -> None:
    placed(conn, "2022-03-24", 1)  # before March 25
    placed(conn, "2022-05-10", 2)
    placed(conn, "2022-06-20", 2)  # 41 days after his last: not first-time
    placed(conn, "2022-11-02", 3)  # after October
    placed(conn, "2020-07-10", 4)  # before 2021

    firsts, everyone = il.load_placements(conn)

    assert [(p.player_id, str(p.day)) for p in firsts] == [(2, "2022-05-10")]
    assert len(everyone) == 4  # legs before 2020-11-01 are never read


def test_every_placement_leaves_with_a_cause(conn: duckdb.DuckDBPyConnection) -> None:
    for n, day in enumerate(("2022-05-10", "2022-06-10", "2022-07-10"), start=1):
        placed(conn, day, n)
    recalled(conn, "2022-06-10", 20)

    out = il.recount(conn)

    assert out.total == 3 and sum(out.causes.values()) == 3
    assert out.causes[il.IDENTIFIED] == 1 and out.causes[il.NO_RECALL] == 2


def test_pool_holds_a_pitcher_whose_last_leg_sends_him_to_the_organization(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    leg(conn, "2022-03-01", "ASG", "RHP P2 assigned to El Paso Chihuahuas.", 2, to=EL_PASO)
    placed(conn, "2022-05-10", 1)
    recalled(conn, "2022-05-10", 2)
    org = il.organization_ids(conn)

    pairing = result(conn, "2022-05-10", 1)
    check = il.check_pool(pairing, il.organization_legs(conn, org), org)

    assert check is not None and check.in_pool
    assert check.support is not None and check.support.type_code == "ASG"


def test_pool_excludes_a_released_pitcher_and_one_with_no_earlier_leg(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    leg(conn, "2022-03-01", "ASG", "RHP P2 assigned to El Paso Chihuahuas.", 2, to=EL_PASO)
    leg(conn, "2022-04-01", "REL", "San Diego Padres released RHP P2.", 2)
    placed(conn, "2022-05-10", 1)
    recalled(conn, "2022-05-10", 2)
    placed(conn, "2022-08-10", 5)
    recalled(conn, "2022-08-10", 6)
    org = il.organization_ids(conn)
    by_player = il.organization_legs(conn, org)

    released = il.check_pool(result(conn, "2022-05-10", 1), by_player, org)
    unknown = il.check_pool(result(conn, "2022-08-10", 5), by_player, org)

    assert released is not None and not released.in_pool
    assert unknown is not None and not unknown.in_pool


def _snapshot(conn: duckdb.DuckDBPyConnection, day: str, players: list[int]) -> None:
    sid = f"s-{day}"
    conn.execute(
        "INSERT INTO roster_snapshots VALUES (?, ?, '40Man', ?)", [sid, PADRES, f"{day} 18:00:00"]
    )
    conn.executemany(
        "INSERT INTO roster_snapshot_players VALUES (?, ?)", [(sid, p) for p in players]
    )


def test_the_replay_is_accepted_only_when_it_equals_the_snapshot(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    leg(
        conn,
        "2022-03-01",
        "SE",
        "San Diego Padres selected the contract of RHP P2.",
        2,
        frm=EL_PASO,
    )
    leg(
        conn,
        "2022-03-02",
        "OPT",
        "San Diego Padres optioned RHP P3 to El Paso.",
        3,
        frm=PADRES,
        to=EL_PASO,
    )
    leg(
        conn,
        "2022-03-03",
        "OUT",
        "San Diego Padres sent RHP P4 outright.",
        4,
        frm=PADRES,
        to=EL_PASO,
    )
    leg(
        conn,
        "2022-03-04",
        "SE",
        "San Diego Padres selected the contract of RHP P5.",
        5,
        frm=EL_PASO,
    )
    leg(conn, "2022-03-05", "REL", "San Diego Padres released RHP P5.", 5)
    _snapshot(conn, "2022-04-01", [2, 3])
    org = il.organization_ids(conn)
    by_player = il.organization_legs(conn, org)

    days, equal, diffs = il.compare_replay(conn, by_player)
    assert (days, equal) == (1, 1) and diffs[0]["only_stored"] == 0

    _snapshot(conn, "2022-04-02", [2, 3, 77])
    days, equal, diffs = il.compare_replay(conn, by_player)
    assert (days, equal) == (2, 1) and diffs[-1]["only_stored"] == 1


def test_no_snapshot_days_means_the_replay_is_not_accepted(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    placed(conn, "2022-05-10", 1)

    out = il.recount(conn)

    assert out.replay_days == 0 and not out.replay_accepted
    assert "NOT ACCEPTED" in il.render(out)


def test_the_report_prints_denominators_against_both_bars(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    placed(conn, "2022-05-10", 1)
    recalled(conn, "2022-05-11", 2)

    text = il.render(il.recount(conn))

    assert "identified under the frozen rule: 1 of 1 (bar 30) -> FAILS" in text
    assert "replacement in the rebuilt pool: 0 of 1 identified (bar 80%) -> FAILS" in text
    assert "unknown for every placement" in text


def test_a_backup_directory_is_read_through_views_and_a_db_file_read_only(
    conn: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    placed(conn, "2022-05-10", 1)
    recalled(conn, "2022-05-11", 2)
    folder = tmp_path / "backup"
    folder.mkdir()
    for table in ("transaction_legs", "milb_clubs", "roster_snapshots", "roster_snapshot_players"):
        conn.execute(f"COPY {table} TO '{folder / (table + '.parquet')}' (FORMAT PARQUET)")
    db = tmp_path / "x.db"
    file = duckdb.connect(str(db))
    for table in ("transaction_legs", "milb_clubs", "roster_snapshots", "roster_snapshot_players"):
        file.execute(
            f"CREATE TABLE {table} AS SELECT * FROM read_parquet('{folder / (table + '.parquet')}')"
        )
    file.close()

    from_dir = il.recount(il.open_source(folder))
    from_db = il.open_source(db)

    assert from_dir.identified == 1
    with pytest.raises(duckdb.InvalidInputException):
        from_db.execute("CREATE TABLE nope (x INTEGER)")
    assert il.recount(from_db).identified == 1


def test_dates_outside_the_window_of_the_data_are_counted_not_read(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    leg(conn, "3013-07-02", "SC", "San Diego Padres placed RHP P9 on the 15-day injured list.", 9)

    assert il.bad_date_count(conn) == 1
    assert il.load_placements(conn)[1] == []


def test_main_prints_a_report_and_needs_a_source(
    conn: duckdb.DuckDBPyConnection, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert il.main([]) == 2
    placed(conn, "2022-05-10", 1)
    folder = tmp_path / "backup"
    folder.mkdir()
    for table in ("transaction_legs", "milb_clubs", "roster_snapshots", "roster_snapshot_players"):
        conn.execute(f"COPY {table} TO '{folder / (table + '.parquet')}' (FORMAT PARQUET)")
    capsys.readouterr()

    assert il.main([str(folder)]) == 0

    assert "identified under the frozen rule: 0 of 1" in capsys.readouterr().out


def test_a_recall_corrected_to_a_status_change_stops_counting(
    conn: duckdb.DuckDBPyConnection,
) -> None:
    placed(conn, "2022-05-10", 1)
    recalled(conn, "2022-05-11", 2, tx=900)
    assert result(conn, "2022-05-10", 1).status == il.IDENTIFIED

    leg(conn, "2022-05-11", "SC", "San Diego Padres activated RHP P2.", 2, tx=900)
    conn.execute(
        "UPDATE transaction_legs SET payload_sha256 = 'b', first_observed_at = '2026-12-15' "
        "WHERE transaction_id = 900 AND type_code = 'SC'"
    )

    assert result(conn, "2022-05-10", 1).status == il.NO_RECALL
