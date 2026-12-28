"""List leftover database copies and research clutter on this machine, and clear what is safe.

Standard library only, so it also runs over SSH with nothing installed:
    ssh user@host /usr/bin/python3 - < deploy/housekeeping.py
Reports by default. Removes only paths named with --delete, and only when this run lists them
under "clear"; "ask" items are Rob's call and are never removed here.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import NamedTuple

KEEP_DB_COPIES = 2
DB_COPY_DAYS = 3
RUN_DAYS = 3
FAILED_BACKUP_DAYS = 14
RUN_FOLDER = re.compile(r"-20\d{6}(-\d{4})?$")
INSTALLS = (".venv", "node_modules")


class Item(NamedTuple):
    """One leftover: whether it is safe to clear, and why."""

    path: Path
    call: str  # "clear" or "ask"
    mb: int
    why: str


def _days(path: Path) -> float:
    return (time.time() - path.stat().st_mtime) / 86400


def _mb(path: Path) -> int:
    done = subprocess.run(["du", "-sm", str(path)], capture_output=True, text=True, check=False)
    return int(done.stdout.split()[0]) if done.stdout else 0


def _installs(folder: Path) -> list[Path]:
    """Top-most package installs under a folder; each can be reinstalled from its lock file."""
    found, stack = [], [folder]
    while stack:
        here = stack.pop()
        try:
            with os.scandir(here) as entries:
                folders = [e for e in entries if e.is_dir(follow_symlinks=False)]
        except PermissionError:
            sys.stderr.write(f"could not read {here}; its size and contents are not counted\n")
            continue
        for e in folders:
            if e.name in INSTALLS:
                found.append(Path(e.path))
            elif e.name != ".git":
                stack.append(Path(e.path))
    return sorted(found)


def survey(home: Path, repo: Path) -> list[Item]:
    """Every leftover this project is known to make under ``home`` and ``repo``."""
    items = []
    copies = [
        p
        for p in (repo / "data" / "duckdb").glob("padres.db.*")
        if p.is_file() and p.suffix != ".wal"
    ]
    copies.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    for p in copies[KEEP_DB_COPIES:]:
        if _days(p) >= DB_COPY_DAYS:
            why = f"old database copy; the newest {KEEP_DB_COPIES} are kept"
            items.append(Item(p, "clear", _mb(p), why))
    staging = home / "padres-research"
    for p in [*staging.glob("padres.staging*"), *staging.glob("padres.swap*")]:
        if _days(p) >= 1:
            items.append(Item(p, "clear", _mb(p), "left by an interrupted research copy"))
    for root in (home / "lab-backups", home / "lab-backups-mirror"):
        for p in [*root.glob("*-failed"), *root.glob("*.part")]:
            if _days(p) >= FAILED_BACKUP_DAYS:
                items.append(Item(p, "ask", _mb(p), "failed backup; read why before removing"))
    cache = home / ".cache"
    for run in sorted(cache.iterdir()) if cache.is_dir() else []:
        if not run.is_dir() or not RUN_FOLDER.search(run.name) or _days(run) < RUN_DAYS:
            continue
        installs = _installs(run)
        items += [Item(p, "clear", _mb(p), "package install; reinstalls") for p in installs]
        rest = max(0, _mb(run) - sum(i.mb for i in items if i.path in installs))
        why = "research run; may hold unmerged work or sealed tests"
        items.append(Item(run, "ask", rest, why))
    return items


def main(argv: list[str] | None = None) -> int:
    """Print the report, or remove the named items."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--home", type=Path, default=Path.home())
    ap.add_argument("--repo", type=Path)
    ap.add_argument("--delete", type=Path, nargs="+", metavar="PATH")
    args = ap.parse_args(argv)
    items = survey(args.home, args.repo or args.home / "Projects" / "padres-analytics")
    if args.delete:
        safe = {i.path for i in items if i.call == "clear"}
        refused = [p for p in args.delete if p not in safe]
        if refused:
            sys.stderr.write("not listed as safe, nothing removed:\n")
            sys.stderr.writelines(f"  {p}\n" for p in refused)
            return 2
        for p in args.delete:
            shutil.rmtree(p) if p.is_dir() else p.unlink()
            sys.stdout.write(f"removed {p}\n")
        return 0
    for call in ("clear", "ask"):
        rows = sorted((i for i in items if i.call == call), key=lambda i: -i.mb)
        sys.stdout.write(
            f"{call}: {len(rows)} items, up to {sum(i.mb for i in rows) / 1024:.1f} GB\n"
        )
        sys.stdout.writelines(f"  {i.mb:>7} MB  {i.path}  ({i.why})\n" for i in rows)
    sys.stdout.write("Sizes are upper limits: cloned files share space on disk.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
