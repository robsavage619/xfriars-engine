from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pytest

from padres_analytics.storage.schemas import initialize
from padres_analytics.study import identity_reject as ir

REG = (
    "INSERT INTO people_register (person_key, mlbam_id, retro_id, bbref_id, register_commit) "
    "VALUES (?, ?, ?, ?, 'c')"
)


@pytest.fixture
def db() -> duckdb.DuckDBPyConnection:
    c = duckdb.connect(":memory:")
    initialize(c)
    c.execute(REG, ["p1", None, "aaaaa001", "aaaaa01"])
    c.execute(REG, ["p2", None, "bbbbb002", "bbbbb02"])
    for pid, bb, rt in [
        ("aaaaa01", "aaaaa01", None),
        ("other01", None, "aaaaa001"),
        ("mixed01", "bbbbb02", "aaaaa001"),
    ]:
        c.execute(
            "INSERT INTO lahman_people (playerID, bbrefID, retroID, debut, finalGame) "
            "VALUES (?, ?, ?, '2000-04-01', '2010-09-30')",
            [pid, bb, rt],
        )
    return c


def row(pid: str, claim: str = "retro", evidence: str = "class: two different people") -> dict:
    return {"player_id": pid, "claim": claim, "evidence": evidence}


def test_dry_run_shows_the_effect_and_writes_nothing(db: duckdb.DuckDBPyConnection) -> None:
    out = ir.apply(db, [row("other01")], "Rob", write=False)
    assert out["before"]["c5_rows"] == 2 and out["after"]["c5_rows"] == 1
    assert out["keys"]["other01"] == ["p1", None]
    assert out["new"] == 1 and out["written"] is False
    assert db.execute("SELECT count(*) FROM xw_lahman_rejections").fetchone() == (0,)


def test_write_stores_the_rows_and_a_second_write_adds_none(db: duckdb.DuckDBPyConnection) -> None:
    ir.apply(db, [row("other01")], "Rob", write=True)
    assert db.execute("SELECT count(*) FROM xw_lahman_rejections").fetchone() == (1,)
    again = ir.apply(db, [row("other01")], "Rob", write=True)
    assert again["new"] == 0
    assert db.execute("SELECT count(*) FROM xw_lahman_rejections").fetchone() == (1,)


def test_write_is_refused_when_c5_does_not_end_where_expected(
    db: duckdb.DuckDBPyConnection,
) -> None:
    with pytest.raises(ir.RejectError, match="expected 0"):
        ir.apply(db, [row("other01")], "Rob", write=True, expect_c5=0)
    assert db.execute("SELECT count(*) FROM xw_lahman_rejections").fetchone() == (0,)


def test_a_different_existing_rejection_is_refused(db: duckdb.DuckDBPyConnection) -> None:
    ir.apply(db, [row("other01")], "Rob", write=True)
    with pytest.raises(ir.RejectError, match="different rejection"):
        ir.apply(db, [row("other01", evidence="another reason")], "Rob", write=True)


@pytest.mark.parametrize(
    ("bad", "message"),
    [
        (row("ghost01"), "not in lahman_people"),
        (row("aaaaa01", "retro"), "no retro claim"),
        (row("other01", "bbref"), "no bbref claim"),
        (row("other01", "mlbam"), "claim must be"),
        (row("other01", evidence="  "), "no evidence"),
    ],
)
def test_bad_rows_are_named_and_nothing_is_written(
    db: duckdb.DuckDBPyConnection, bad: dict, message: str
) -> None:
    with pytest.raises(ir.RejectError, match=message):
        ir.apply(db, [bad], "Rob", write=True)
    assert db.execute("SELECT count(*) FROM xw_lahman_rejections").fetchone() == (0,)


def test_the_same_player_twice_in_one_file_is_refused(db: duckdb.DuckDBPyConnection) -> None:
    with pytest.raises(ir.RejectError, match="appears twice"):
        ir.apply(db, [row("other01"), row("other01")], "Rob", write=False)


def test_load_reads_a_json_list(tmp_path: Path) -> None:
    f = tmp_path / "r.json"
    f.write_text(json.dumps([row("x")]))
    assert ir.load(f)[0]["player_id"] == "x"
    f.write_text("{}")
    with pytest.raises(ir.RejectError):
        ir.load(f)


def test_allowlisting_a_reviewed_ambiguity_clears_it_from_c5_and_a_stale_entry_fails(
    db: duckdb.DuckDBPyConnection,
) -> None:
    from padres_analytics.study import identity_allow as ia

    entry = {
        "kind": "lahman_bbref_retro_disagree", "source": "lahman_people",
        "source_id": "mixed01", "reason": "register error, Lahman's retro ID is right",
    }  # fmt: skip
    dry = ia.allow_ambiguous(db, [entry], "Rob", write=False)
    assert dry["c5_problems_after"] == 1 and dry["written"] is False
    assert db.execute("SELECT count(*) FROM xw_allowlist").fetchone() == (0,)
    ia.allow_ambiguous(db, [entry], "Rob", write=True)
    assert db.execute("SELECT count(*) FROM xw_allowlist").fetchone() == (1,)
    with pytest.raises(ia.IdentityError, match="no current ambiguity"):
        ia.allow_ambiguous(db, [{**entry, "source_id": "nobody01"}], "Rob", write=True)
    db.execute("DELETE FROM lahman_people WHERE playerID = 'mixed01'")
    from padres_analytics.storage.history import create_views, run_checks

    create_views(db, temporary=True)
    c5 = run_checks(db, ("C5",))[0]
    assert any(r[0] == "stale allowlist entry" for r in c5.sample)
