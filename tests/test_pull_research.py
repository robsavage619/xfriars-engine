"""The laptop pull keeps a copy only when it matches its manifest, and never replaces an old one."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "deploy" / "pull-research.sh"
pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="uses BSD stat")


@pytest.fixture
def remote(tmp_path: Path) -> Path:
    """A folder standing in for the other machine, reached through fake ssh and rsync."""
    home = tmp_path / "remote"
    (home / "copy").mkdir(parents=True)
    (home / "copy" / "padres.research.db").write_bytes(b"pitches" * 100)
    (home / "trades.db").write_bytes(b"trades" * 100)
    digest = hashlib.sha256(b"pitches" * 100).hexdigest()
    (home / "copy" / "padres.research.db.json").write_text(json.dumps({"sha256": digest}, indent=1))
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "ssh").write_text(f'#!/bin/zsh\ncd "{home}" && eval "${{@[-1]}}"\n')
    (fake / "rsync").write_text(f'#!/bin/zsh\ncp "{home}/${{@[-2]#*:}}" "${{@[-1]}}"\n')
    for f in fake.iterdir():
        f.chmod(0o755)
    return home


def _pull(remote: Path, dest: Path) -> subprocess.CompletedProcess[str]:
    env = os.environ | {
        "PATH": f"{remote.parent / 'bin'}:{os.environ['PATH']}",
        "REMOTE_TRADES": "trades.db",
    }
    cmd = ["zsh", str(SCRIPT), "someone@box", str(dest), "copy"]
    return subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)


def test_a_matching_copy_is_kept_read_only(remote: Path, tmp_path: Path) -> None:
    done = _pull(remote, tmp_path / "snap")
    assert done.returncode == 0, done.stderr
    assert (tmp_path / "snap" / "padres.research.db").stat().st_mode & 0o777 == 0o444
    again = _pull(remote, tmp_path / "snap")
    assert again.returncode == 1 and "exists" in again.stderr


def test_a_torn_copy_or_a_busy_source_is_refused(remote: Path, tmp_path: Path) -> None:
    (remote / "copy" / "padres.research.db").write_bytes(b"torn")
    torn = _pull(remote, tmp_path / "torn")
    assert torn.returncode == 1 and "does not match" in torn.stderr
    (remote / "trades.db.wal").write_bytes(b"x")
    busy = _pull(remote, tmp_path / "busy")
    assert busy.returncode == 1 and "unsaved writes" in busy.stderr
    assert not (tmp_path / "torn").exists() and not (tmp_path / "busy").exists()
