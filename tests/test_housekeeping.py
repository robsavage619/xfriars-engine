"""Housekeeping removes only what it lists as safe."""

from __future__ import annotations

import importlib.util
import os
import sys
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "deploy" / "housekeeping.py"
spec = importlib.util.spec_from_file_location("housekeeping", SCRIPT)
assert spec
assert spec.loader
housekeeping = importlib.util.module_from_spec(spec)
sys.modules["housekeeping"] = housekeeping
spec.loader.exec_module(housekeeping)


def _age(path: Path, days: float) -> None:
    then = time.time() - days * 86400
    os.utime(path, (then, then))


@pytest.fixture
def home(tmp_path: Path) -> Path:
    db = tmp_path / "Projects" / "padres-analytics" / "data" / "duckdb"
    db.mkdir(parents=True)
    for name, days in (
        ("", 0),
        (".pre-v52", 4),
        (".pre-v50", 6),
        (".pre-v49", 7),
        (".pre-v30", 15),
    ):
        (db / f"padres.db{name}").write_text("x")
        _age(db / f"padres.db{name}", days)
    for name, days in (("old-20261201", 9), ("fresh-20261227-1200", 0)):
        run = tmp_path / ".cache" / name
        (run / "repo" / ".venv" / "lib").mkdir(parents=True)
        (run / "REPORT.md").write_text("x")
        _age(run, days)
    (tmp_path / ".cache" / "uv").mkdir()
    return tmp_path


def _calls(home: Path) -> dict[str, str]:
    items = housekeeping.survey(home, home / "Projects" / "padres-analytics")
    return {str(i.path.relative_to(home)): i.call for i in items}


def test_lists_old_copies_and_installs_but_leaves_runs_to_a_person(home: Path) -> None:
    db = "Projects/padres-analytics/data/duckdb/padres.db"
    assert _calls(home) == {
        f"{db}.pre-v49": "clear",
        f"{db}.pre-v30": "clear",
        ".cache/old-20261201/repo/.venv": "clear",
        ".cache/old-20261201": "ask",
    }


def test_refuses_the_whole_request_when_any_path_is_not_safe(home: Path) -> None:
    db = home / "Projects" / "padres-analytics" / "data" / "duckdb"
    old, live, run = db / "padres.db.pre-v30", db / "padres.db", home / ".cache" / "old-20261201"
    for bad in (live, run, db / "padres.db.pre-v52"):
        assert housekeeping.main(["--home", str(home), "--delete", str(old), str(bad)]) == 2
        assert old.exists()
        assert bad.exists()
    assert housekeeping.main(["--home", str(home), "--delete", str(old)]) == 0
    assert not old.exists()
    assert live.exists()


def test_says_when_a_folder_cannot_be_read(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    locked = home / ".cache" / "old-20261201" / "locked"
    locked.mkdir()
    _age(locked.parent, 9)
    locked.chmod(0)
    try:
        assert ".cache/old-20261201/repo/.venv" in _calls(home)
    finally:
        locked.chmod(0o755)
    assert f"could not read {locked}" in capsys.readouterr().err
