from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from padres_analytics.storage.schemas import initialize
from padres_analytics.study import protocol as pr

SHA = "a" * 64


def proto(**over):
    base = dict(
        question_id="q", question_revision=1, change_id="c", revision=1, estimand="gain",
        units="woba", action="hold", arms=["a", "b"], cohort_sql_version="1", clock="game date",
        exclusions=[], split="time", thresholds={"gain": None}, family_of_tests="one",
        stopping_rule="fixed", reviewer=None, rollback="restore", disconfirming_result="x",
        simpler_explanation="y", decision_changing_fact="z",
    )  # fmt: skip
    return pr.Protocol(**{**base, **over})


def pred(arm, key, est=0.3, **kw):
    return pr.Prediction(
        key=key, arm=arm, model_digest=SHA, trained_through="2026-01-01T00:00:00Z",
        issued="2026-01-02T00:00:00Z", estimate=est, **kw,
    )  # fmt: skip


def out(key):
    return pr.Outcome(key=key, label_version="v1", settled="2026-02-01T00:00:00Z",
                      status="observed", weight=10.0, value=0.3)  # fmt: skip


@pytest.fixture
def db(tmp_path: Path):
    conn = duckdb.connect(str(tmp_path / "p.db"))
    initialize(conn)
    return conn


def test_digest_is_order_free_and_refuses_nan():
    assert pr.digest({"a": 1, "b": [1, 2]}) == pr.digest({"b": [1, 2], "a": 1})
    with pytest.raises(ValueError):
        pr.digest({"a": float("nan")})


def test_store_is_idempotent_and_conflicts_on_changed_content(db):
    one = pr.store(db, "protocol", "q", 1, proto())
    assert pr.store(db, "protocol", "q", 1, proto()) == one
    assert db.execute("SELECT count(*) FROM lab_events WHERE kind='protocol'").fetchone() == (1,)
    with pytest.raises(pr.ProtocolError, match="conflict"):
        pr.store(db, "protocol", "q", 1, proto(units="runs"))


def test_a_historical_replay_cannot_be_labeled_prospective():
    kw = dict(registered="2026-04-01T00:00:00Z", issued="2026-04-02T00:00:00Z",
              first_target_game="2026-04-03T00:00:00Z")  # fmt: skip
    assert pr.label(**kw, first_known=["2026-04-01T12:00:00Z"]) == "prospective"
    assert pr.label(**kw, first_known=[None]) == "retrospective"
    assert pr.label(**kw, first_known=["2026-04-02T01:00:00Z"]) == "retrospective"
    late = {**kw, "registered": "2026-04-02T05:00:00Z"}
    assert pr.label(**late, first_known=["2026-04-01T12:00:00Z"]) == "retrospective"
    with pytest.raises(pr.ProtocolError):
        pr.utc("2026-04-01T00:00:00")


def test_pairing_is_a_full_outer_join():
    keys = {"k1", "k2"}
    arms = {"a": [pred("a", k) for k in keys], "b": [pred("b", k, 0.2) for k in keys]}
    paired = pr.pair(keys, arms, [out("k1")])
    assert paired["k2"]["outcome"] is None and set(paired["k1"]["predictions"]) == {"a", "b"}
    bad = [
        ({**arms, "a": arms["a"][:1]}, "missing"),
        ({**arms, "a": arms["a"] + [pred("a", "k1")]}, "duplicate"),
        ({**arms, "a": arms["a"] + [pred("a", "k9")]}, "extra"),
        ({**arms, "a": [pred("a", "k1", lower=0.1), pred("a", "k2")]}, "bounds"),
    ]
    for case, word in bad:
        with pytest.raises(pr.ProtocolError, match=word):
            pr.pair(keys, case, [])
    with pytest.raises(ValueError):
        pred("a", "k1", float("inf"))
    with pytest.raises(pr.ProtocolError, match="unfrozen"):
        pr.pair(keys, arms, [out("k9")])
    with pytest.raises(pr.ProtocolError, match="duplicate outcome"):
        pr.pair(keys, arms, [out("k1"), out("k1")])


def test_eligibility_has_one_row_per_subject_and_cutoff():
    def row(entity, cutoff="2026-06-01", dig=SHA, eligible=True):
        return pr.EligibilityRow(
            protocol_digest=dig, cutoff=cutoff, entity_id=entity, role="hitter",
            eligible=eligible, reason="ok" if eligible else "under 100 PA",
        )  # fmt: skip

    pr.check_eligibility([row("1"), row("1", "2026-07-01"), row("2", eligible=False)], SHA)
    with pytest.raises(pr.ProtocolError, match="duplicate"):
        pr.check_eligibility([row("1"), row("1")], SHA)
    with pytest.raises(pr.ProtocolError, match="different protocol"):
        pr.check_eligibility([row("1", dig="b" * 64)], SHA)


def test_resolution_waits_for_the_delay_and_complete_feeds():
    from datetime import UTC, datetime

    end = datetime(2026, 6, 30, 23, 0, tzinfo=UTC)
    st = pr.resolution_state
    assert st(end, datetime(2026, 7, 3, 22, 59, tzinfo=UTC), True) == "wait"
    assert st(end, datetime(2026, 7, 4, 0, 0, tzinfo=UTC), True) == "ready"
    assert st(end, datetime(2026, 7, 4, 0, 0, tzinfo=UTC), False) == "wait_incomplete"
    with pytest.raises(pr.ProtocolError):
        st(end.replace(tzinfo=None), end, True)
