from __future__ import annotations

import copy
import json
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
import pytest
from typer.testing import CliRunner

from padres_analytics.cli import app
from padres_analytics.storage.schemas import initialize
from padres_analytics.study import registry
from padres_analytics.study.registry import decisions, register

EXAMPLE = Path(__file__).parents[1] / "openspec/changes/lab-decision-replay/example.json"
EARLY = datetime(2026, 6, 1, 17, tzinfo=UTC)


@pytest.fixture
def base():
    return json.loads(EXAMPLE.read_text())


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "t.db"
    conn = duckdb.connect(str(path))
    initialize(conn)
    yield conn
    conn.close()


def raw(d):
    return json.dumps(d)


def counts(conn):
    return [
        conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
        for t in ("lab_events", "evidence_manifest", "decision_dependencies")
    ]


def revision2(conn, base, **evidence_change):
    register(conn, raw(base), now=EARLY)
    row = conn.execute("SELECT payload FROM lab_events").fetchone()
    nxt = copy.deepcopy(base)
    nxt["revision"] = 2
    nxt["previous"] = json.loads(row[0])["input_sha256"]
    nxt["evidence"][0].update(evidence_change)
    return nxt


def test_identical_resubmission_is_a_noop(db, base):
    a = register(db, raw(base), now=EARLY)
    assert register(db, raw(base), now=EARLY) == a
    assert counts(db) == [1, 1, 1]


def test_divergent_retry_and_bad_parent_write_nothing(db, base):
    register(db, raw(base), now=EARLY)
    other = copy.deepcopy(base)
    other["model"] = "different"
    with pytest.raises(ValueError, match="Divergent"):
        register(db, raw(other), now=EARLY)
    bad = revision2(db, base)
    bad["previous"] = "f" * 64
    with pytest.raises(ValueError, match="Previous"):
        register(db, raw(bad), now=EARLY)
    gap = copy.deepcopy(bad)
    gap["revision"] = 3
    with pytest.raises(ValueError, match="gap"):
        register(db, raw(gap), now=EARLY)
    assert counts(db) == [1, 1, 1]


def test_expiry_equality_unknown_study_and_supplied_result(db, base):
    with pytest.raises(ValueError, match="Expired"):
        register(db, raw(base), now=datetime(2026, 6, 1, 22, tzinfo=UTC))
    with pytest.raises(ValueError, match="Unknown study"):
        register(db, raw(base), ["nope"], now=EARLY)
    with pytest.raises(ValueError):
        register(db, raw(dict(base, result_sha256="a" * 64)), now=EARLY)
    assert counts(db) == [0, 0, 0]


def test_interrupted_registration_leaves_nothing(db, base):
    real = db.execute

    def failing(sql, *a, **k):
        if "INTO decision_dependencies" in sql:
            raise duckdb.Error("killed")
        return real(sql, *a, **k)

    wrapper: Any = type("W", (), {"__getattr__": lambda self, n: getattr(db, n)})()
    wrapper.execute = failing
    with pytest.raises(duckdb.Error):
        register(wrapper, raw(base), now=EARLY)
    assert counts(db) == [0, 0, 0]
    register(db, raw(base), now=EARLY)
    assert counts(db) == [1, 1, 1]


def test_race_of_identical_submissions_writes_once(db, base):
    results, errors = [], []

    def go():
        try:
            results.append(register(db.cursor(), raw(base), now=EARLY))
        except duckdb.Error as exc:
            errors.append(exc)

    threads = [threading.Thread(target=go) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert counts(db) == [1, 1, 1]
    assert len(set(results)) == 1 and len(results) + len(errors) == 2 and results


def test_correction_invalidates_only_dependents(db, base):
    other = copy.deepcopy(base)
    other["case_id"] = "other-series"
    other["evidence"][0]["id"] = "ledger"
    for o in other["options"]:
        o["evidence"] = [("ledger" if i == "roster" else i) for i in o["evidence"]]
    register(db, raw(base), now=EARLY)
    register(db, raw(other), now=EARLY)
    stored = db.execute("SELECT payload FROM lab_events ORDER BY item").fetchall()
    before = [p for (p,) in stored]
    corrected = copy.deepcopy(base)
    corrected["case_id"] = "third"
    corrected["evidence"][0]["sha256"] = "b" * 64
    register(db, raw(corrected), now=EARLY)
    rows = {d["case_id"]: d for d in decisions(db, now=EARLY)}
    assert rows["synthetic-series"]["reasons"] == ["EVIDENCE_CORRECTED/roster"]
    assert not rows["synthetic-series"]["current"]
    assert rows["other-series"]["current"] and rows["third"]["current"]
    after = [p for (p,) in db.execute("SELECT payload FROM lab_events ORDER BY item").fetchall()]
    assert after[0] == before[0]


def test_replacement_revision_supersedes_and_blocked_is_kept(db, base):
    nxt = revision2(db, base, sha256="c" * 64)
    nxt["evidence"][0]["status"] = "not_run"
    _, disposition = register(db, raw(nxt), now=EARLY)
    assert disposition == "blocked"
    rows = decisions(db, "synthetic-series", now=EARLY)
    assert rows[0]["reasons"] == ["SUPERSEDED_REVISION", "EVIDENCE_CORRECTED/roster"]
    assert rows[1]["current"] and rows[1]["disposition"] == "blocked"
    assert registry.decisions(db, now=datetime(2026, 6, 2, tzinfo=UTC))[1]["reasons"] == ["EXPIRED"]


def test_cli_exit_codes(tmp_path, base, monkeypatch):
    monkeypatch.setattr("padres_analytics.storage.db.DUCKDB_PATH", tmp_path / "c.db")
    with duckdb.connect(str(tmp_path / "c.db")) as c:
        initialize(c)
    runner = CliRunner()
    p = tmp_path / "in.json"
    p.write_text(raw(base))
    res = runner.invoke(app, ["study", "register", str(p)])
    assert res.exit_code == 2 and "Expired" in res.output
