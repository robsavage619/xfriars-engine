"""Build gate: ``python -m padres_analytics.export check <dir>``."""

from __future__ import annotations

import sys
from pathlib import Path

from padres_analytics.export import ExportError, check_dir

if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "check":
        sys.exit("usage: python -m padres_analytics.export check <dir>")
    try:
        print(f"{check_dir(Path(sys.argv[2]))} records pass the allow-list")
    except ExportError as exc:
        sys.exit(f"export check failed: {exc}")
