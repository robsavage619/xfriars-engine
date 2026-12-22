"""A write to a store older than the code is refused with the fix named, and nothing else is."""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from padres_analytics.storage.db import SchemaVersionError, connect
from padres_analytics.storage.schemas import SCHEMA_VERSION, initialize


def _store(tmp_path: Path, version: int) -> Path:
    path = tmp_path / "old.db"
    conn = duckdb.connect(str(path))
    conn.execute("CREATE TABLE schema_version (version INTEGER)")
    conn.execute("INSERT INTO schema_version VALUES (?)", [version])
    conn.close()
    return path


def test_old_store_refuses_writes_but_reads_and_migrates(tmp_path: Path) -> None:
    path = _store(tmp_path, 27)
    with pytest.raises(SchemaVersionError, match=r"schema 27.*pad init"), connect(path):
        pass
    with connect(path, read_only=True) as conn:
        assert conn.execute("SELECT max(version) FROM schema_version").fetchone() == (27,)
    with connect(path, migrate=True) as conn:
        initialize(conn)
    with connect(path) as conn:
        assert conn.execute("SELECT max(version) FROM schema_version").fetchone() == (
            SCHEMA_VERSION,
        )


def test_new_file_and_current_store_open(tmp_path: Path) -> None:
    with connect(tmp_path / "new.db") as conn:
        assert conn.execute("SELECT 1").fetchone() == (1,)
    with connect(_store(tmp_path, SCHEMA_VERSION)) as conn:
        assert conn.execute("SELECT 1").fetchone() == (1,)
