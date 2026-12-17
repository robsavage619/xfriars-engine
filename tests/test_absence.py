from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Any

import duckdb
import pytest

from padres_analytics.ingest import league_transactions as lt
from padres_analytics.storage.schemas import initialize
from padres_analytics.study import absence


@pytest.fixture
def db(tmp_path: Path) -> duckdb.DuckDBPyConnection:
    conn = duckdb.connect(str(tmp_path / "p.db"))
    initialize(conn)
    return conn


def put(db, tid: int, eff: str, desc: str, seen: str, pid: int | None = 7, club: int = 135) -> None:
    leg: dict[str, Any] = {
        "transaction_id": tid, "txn_date": eff, "effective_date": eff, "resolution_date": None,
        "type_code": "SC", "type_desc": "Status Change", "description": desc,
        "from_team_id": club, "to_team_id": None, "player_id": pid, "player_name": "P",
    }  # fmt: skip
    legs = lt.index_legs([leg])
    lt._store(db, legs, datetime.fromisoformat(seen), "stats_api")


def one(db, as_of="2026-12-31", basis="dated"):
    return absence.episodes(db, date.fromisoformat(as_of), basis)  # type: ignore[arg-type]


def test_classify_sentences():
    base = {"effective_date": "2018-06-30", "txn_date": "2018-06-30", "to_team_id": 135}
    c = absence.classify({**base, "description": "Padres placed 3B Deven Marrero on the 10-day "
        "disabled list retroactive to June 29, 2018. Left oblique strain."})  # fmt: skip
    assert c and (c["kind"], c["reason"], c["list"]) == ("placed", "injury", "10-day")
    assert str(c["onset_date"]) == "2018-06-29" and c["injury_text"] == "left oblique strain."
    c = absence.classify(
        {**base, "description": "Padres placed P Joakim Soria on the 10 day disabled list."}
    )
    assert c and c["list"] == "10-day"
    c = absence.classify({**base, "description": "X placed C A on the bereavement list."})
    assert c and c["reason"] == "bereavement"
    c = absence.classify(
        {
            **base,
            "description": "Tigers recalled RHP B from Erie. Placed on the 60-day injured list. Elbow.",  # noqa: E501
        }
    )
    assert c and c["kind"] == "placed" and c["list"] == "60-day"
    c = absence.classify(
        {
            **base,
            "description": "A transferred LHP from the 15-day injured list to the 60-day injured list.",  # noqa: E501
        }
    )
    assert c and c["kind"] == "transferred" and c["list"] == "60-day"
    c = absence.classify(
        {
            "effective_date": "2020-01-01",
            "to_team_id": 99999,
            "description": "Club activated C from the 7-day injured list.",
        }
    )
    assert c and c["kind"] == "activated" and c["level"] == "minor"
    assert absence.classify({**base, "description": "Padres signed RHP to a contract."}) is None


def test_episode_lifecycle_open_transfer_rehab_and_close(db):
    put(
        db,
        1,
        "2026-05-01",
        "Padres placed RHP A on the 15-day injured list retroactive to April 29, 2026. Elbow.",
        "2026-05-02",
    )
    put(
        db,
        2,
        "2026-05-20",
        "Padres transferred RHP A from the 15-day injured list to the 60-day injured list.",
        "2026-05-20",
    )
    put(db, 3, "2026-06-10", "El Paso sent RHP A on a rehab assignment to El Paso.", "2026-06-10")
    ep = one(db)["episodes"][0]
    assert (
        ep["status"] == "open" and ep["end_date"] is None and str(ep["start_date"]) == "2026-04-29"
    )
    assert ep["list_history"] == ["15-day", "60-day"] and ep["rehab_count"] == 1
    put(db, 4, "2026-07-01", "Padres activated RHP A from the 60-day injured list.", "2026-07-03")
    ep = one(db)["episodes"][0]
    assert ep["status"] == "closed" and str(ep["end_date"]) == "2026-07-01"


def test_superseded_orphans_and_special_list_separate(db):
    put(db, 1, "2026-05-01", "Padres placed C B on the 10-day injured list.", "2026-05-01", pid=8)
    put(db, 2, "2026-05-09", "Padres placed C B on the 10-day injured list.", "2026-05-09", pid=8)
    put(db, 3, "2026-05-10", "Padres placed C B on the paternity list.", "2026-05-10", pid=8)
    put(
        db,
        4,
        "2026-05-12",
        "Padres activated C D from the 10-day injured list.",
        "2026-05-12",
        pid=9,
    )
    put(
        db, 5, "2026-05-13", "Padres placed C E on the 10-day injured list.", "2026-05-13", pid=None
    )
    out = one(db)
    assert out["superseded"] == 1 and out["orphans"]["activated"] == 1 and out["no_player"] == 1
    reasons = sorted((e["reason"], e["status"]) for e in out["episodes"])
    assert reasons == [("injury", "open"), ("injury", "superseded"), ("paternity", "open")]


def test_dated_versus_known_and_required_args(db):
    put(db, 1, "2020-05-01", "Padres placed RHP A on the 10-day injured list.", "2020-05-09")
    put(db, 2, "2020-05-20", "Padres activated RHP A from the 10-day injured list.", "2020-05-25")
    assert len(one(db, "2020-05-05", "dated")["episodes"]) == 1
    assert one(db, "2020-05-05", "known")["episodes"] == []
    ep = one(db, "2020-05-22", "known")["episodes"][0]
    assert ep["status"] == "open"
    assert one(db, "2020-05-22", "dated")["episodes"][0]["status"] == "closed"
    with pytest.raises(TypeError):
        absence.episodes(db)  # type: ignore[call-arg]
    with pytest.raises(ValueError):
        absence.episodes(db, date(2020, 1, 1), "both")  # type: ignore[arg-type]


def test_check_fails_on_unclassified_wording(db):
    put(db, 1, "2026-05-01", "Padres placed RHP A on the 10-day injured list.", "2026-05-01")
    assert absence.check(db, date(2026, 12, 1))["fail"] is False
    put(db, 2, "2026-05-02", "Padres moved RHP A to the pandemic injured list thing.", "2026-05-02")
    out = absence.check(db, date(2026, 12, 1))
    assert out["fail"] is True and out["unclassified"]["count"] == 1


def test_bare_activation_closes_duplicates_ignored_and_next_move_recorded(db):
    put(db, 1, "2026-05-01", "Padres placed RHP A on the 10-day injured list.", "2026-05-01")
    put(db, 2, "2026-05-01", "Padres placed RHP A on the 10-day injured list.", "2026-05-01")
    put(db, 3, "2026-06-01", "Padres activated RHP A.", "2026-06-01")
    out = one(db)
    assert out["duplicate_placements"] == 1 and len(out["episodes"]) == 1
    assert out["episodes"][0]["status"] == "closed"
    put(db, 4, "2026-07-01", "Padres placed RHP B on the 60-day injured list.", "2026-07-01", pid=9)
    put(db, 5, "2026-08-01", "Padres released RHP B.", "2026-08-01", pid=9)
    ep = next(e for e in one(db)["episodes"] if e["player_id"] == 9)
    assert ep["status"] == "open" and ep["next_move_kind"] == "released"
    assert str(ep["next_move_date"]) == "2026-08-01"


def test_a_same_day_repeat_of_an_activation_is_a_duplicate_not_an_orphan(db):
    put(db, 1, "2025-05-01", "X placed C A on the 10-day injured list.", "2025-05-01")
    for tid in (2, 3):
        put(db, tid, "2025-05-12", "X activated C A from the 10-day injured list.", "2025-05-12")
    put(db, 4, "2025-05-20", "X activated C A from the 10-day injured list.", "2025-05-20")
    out = one(db)
    assert out["duplicate_activations"] == 1
    assert out["orphans"]["activated"] == 1  # a later day has no spell to close
