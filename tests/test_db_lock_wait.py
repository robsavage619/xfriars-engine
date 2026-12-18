from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from padres_analytics.storage import db


def _locked(monkeypatch: pytest.MonkeyPatch, fails: int) -> list[int]:
    calls: list[int] = []
    real = duckdb.connect

    def connect(path: str, read_only: bool = False):
        calls.append(1)
        if len(calls) <= fails:
            raise duckdb.IOException('Could not set lock on file "x": Conflicting lock')
        return real(path, read_only=read_only)

    monkeypatch.setattr(db.duckdb, "connect", connect)
    monkeypatch.setattr(db.time, "sleep", lambda s: None)
    return calls


def test_a_locked_file_is_retried_until_released(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PADRES_DB_LOCK_WAIT", "900")
    calls = _locked(monkeypatch, 2)
    with db.connect(tmp_path / "p.db") as conn:
        assert conn.execute("SELECT 1").fetchone() == (1,)
    assert len(calls) == 3


def test_no_wait_fails_at_once_and_the_wait_has_an_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PADRES_DB_LOCK_WAIT", "0")
    calls = _locked(monkeypatch, 5)
    with pytest.raises(duckdb.IOException), db.connect(tmp_path / "p.db"):
        pass
    assert len(calls) == 1
