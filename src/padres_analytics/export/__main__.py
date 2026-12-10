"""Export CLI: ``check <dir>`` gates the build; ``cutting-room <dir>`` rewrites that page."""

from __future__ import annotations

import sys
from pathlib import Path

from padres_analytics.export import ExportError, check_dir

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) == 3 else ""
    if cmd not in ("check", "cutting-room"):
        sys.exit("usage: python -m padres_analytics.export check|cutting-room <dir>")
    try:
        if cmd == "check":
            print(f"{check_dir(Path(sys.argv[2]))} records pass the allow-list")
        else:
            from padres_analytics.export.cutting_room import export_cutting_room
            from padres_analytics.storage.db import connect

            with connect(read_only=True) as conn:
                print(f"wrote {export_cutting_room(conn, Path(sys.argv[2]))}")
    except ExportError as exc:
        sys.exit(f"export {cmd} failed: {exc}")
