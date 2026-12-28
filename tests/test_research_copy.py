"""The research copy replaces the last good one only after the new one validates."""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb
import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "deploy" / "research-copy.sh"
pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="needs an APFS clone")


def _live(path: Path, rows: int = 10, age_hours: int = 1, schema: int = 52) -> None:
    path.unlink(missing_ok=True)
    done = datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=age_hours)
    with duckdb.connect(str(path)) as conn:
        conn.execute("CREATE TABLE schema_version AS SELECT ?::INT AS version", [schema])
        conn.execute(
            "CREATE TABLE ingest_runs AS SELECT ?::TIMESTAMP AS finished_at, true AS complete",
            [done],
        )
        conn.execute(
            "CREATE TABLE statcast_all_pitches AS SELECT 2025 + i % 2 AS season, 'R' AS game_type, "
            "i AS game_pk, DATE '2026-04-01' AS game_date FROM range(?) t(i)",
            [rows],
        )


@pytest.fixture
def box(tmp_path: Path) -> dict[str, str]:
    code = tmp_path / "repo" / "src" / "padres_analytics" / "storage"
    code.mkdir(parents=True)
    (code / "schemas.py").write_text("SCHEMA_VERSION = 52\n")
    _live(tmp_path / "live.db")
    return os.environ | {
        "LIVE_REPO": str(tmp_path / "repo"),
        "LIVE_DB": str(tmp_path / "live.db"),
        "RESEARCH_ROOT": str(tmp_path / "research"),
        "RESEARCH_PYTHON": sys.executable,
        "MIN_PITCHES": "5",
    }


def _run(env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    """Run it the way ssh does: the script on stdin."""
    return subprocess.run(
        ["/bin/zsh", "-s", *args], input=SCRIPT.read_text(), env=env, text=True, capture_output=True
    )


def _rows(env: dict[str, str], name: str = "padres.research.db") -> int:
    with duckdb.connect(str(Path(env["RESEARCH_ROOT"]) / name), read_only=True) as conn:
        row = conn.execute("SELECT count(*) FROM statcast_all_pitches").fetchone()
    assert row
    return row[0]


def test_refresh_keeps_the_previous_copy_and_rolls_back(box: dict[str, str]) -> None:
    first = _run(box)
    assert first.returncode == 0, first.stderr
    _live(Path(box["LIVE_DB"]), rows=20)
    assert _run(box).returncode == 0
    assert (_rows(box), _rows(box, "padres.research.prev.db")) == (20, 10)
    assert _run(box, "rollback").returncode == 0
    assert (_rows(box), _rows(box, "padres.research.prev.db")) == (10, 20)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"rows": 2}, "expected at least 5"),
        ({"age_hours": 90}, "older than 48 hours"),
        ({"schema": 51}, "code expects 52"),
    ],
)
def test_a_bad_source_leaves_the_last_good_copy(
    box: dict[str, str], change: dict[str, int], message: str
) -> None:
    assert _run(box).returncode == 0
    _live(Path(box["LIVE_DB"]), **change)
    done = _run(box)
    assert done.returncode == 1
    assert message in done.stdout
    assert _rows(box) == 10
    assert not list(Path(box["RESEARCH_ROOT"]).glob("padres.staging*"))


def test_unsaved_writes_and_an_interrupted_copy_are_refused(box: dict[str, str]) -> None:
    assert _run(box).returncode == 0
    wal = Path(box["LIVE_DB"] + ".wal")
    wal.write_text("x")
    assert "unsaved writes" in _run(box).stderr
    wal.unlink()
    stub = Path(box["RESEARCH_ROOT"]).parent / "bin"
    stub.mkdir()
    (stub / "cp").write_text('#!/bin/sh\nhead -c 100 "$2" > "$3"; exit 1\n')
    (stub / "cp").chmod(0o755)
    broken = _run(box | {"PATH": f"{stub}:{box['PATH']}"})
    assert broken.returncode == 1
    assert "clone failed" in broken.stderr
    assert _rows(box) == 10
    assert not list(Path(box["RESEARCH_ROOT"]).glob("padres.staging*"))


def test_a_second_run_is_refused_and_leaves_the_first_alone(box: dict[str, str]) -> None:
    root = Path(box["RESEARCH_ROOT"])
    (root / "lock").mkdir(parents=True)
    staged = root / "padres.staging.db"
    staged.write_text("the first run's file")
    second = _run(box)
    assert second.returncode == 1
    assert "another run holds" in second.stderr
    assert staged.exists()
    (root / "lock").rmdir()
    assert _run(box).returncode == 0
    assert not (root / "lock").exists()
