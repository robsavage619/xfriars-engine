"""Read-only coverage facts for one table: span, days, seasons, duplicates, nulls.

Reports what is in the table, never what should be. A populated current table does
not establish historical coverage, so seasons are listed rather than summarized.
"""

from __future__ import annotations

import re
from typing import Any

import duckdb

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _ident(name: str) -> str:
    if not _IDENT.match(name):
        raise ValueError(f"not a plain identifier: {name!r}")
    return name


def inventory(
    conn: duckdb.DuckDBPyConnection,
    table: str,
    date_col: str,
    key_cols: list[str],
    club_col: str | None = None,
) -> dict[str, Any]:
    """Row count, date span, distinct days, seasons present, duplicate keys, null dates.

    Raises:
        ValueError: If a name is not a plain identifier.
        duckdb.Error: If the table or a column does not exist.
    """
    t, dc = _ident(table), _ident(date_col)
    keys = ", ".join(_ident(k) for k in key_cols)
    rows, first, last, days, nulls = conn.execute(
        f"SELECT count(*), min({dc}), max({dc}), count(DISTINCT {dc}), "
        f"count(*) FILTER (WHERE {dc} IS NULL) FROM {t}"
    ).fetchone() or (0, None, None, 0, 0)
    seasons = [
        r[0]
        for r in conn.execute(
            f"SELECT DISTINCT year({dc}) FROM {t} WHERE {dc} IS NOT NULL ORDER BY 1"
        ).fetchall()
    ]
    dup = conn.execute(
        f"SELECT coalesce(sum(n - 1), 0) FROM (SELECT count(*) n FROM {t} GROUP BY {keys} "
        "HAVING count(*) > 1)"
    ).fetchone()
    out: dict[str, Any] = {
        "table": t,
        "rows": rows,
        "earliest": str(first) if first is not None else None,
        "latest": str(last) if last is not None else None,
        "distinct_days": days,
        "seasons": seasons,
        "duplicate_key_rows": int(dup[0]) if dup else 0,
        "null_dates": nulls,
    }
    if club_col:
        c = _ident(club_col)
        out["clubs"] = conn.execute(f"SELECT count(DISTINCT {c}) FROM {t}").fetchone()[0]  # type: ignore[index]
    return out
