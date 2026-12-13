"""Who the per-player Statcast views include, the one-time seed, and the cutover.

The four ingests (roster events, pitching staff, single-player commands, the league fill) call
:func:`record_tracked` whenever they fetch a player-season, so they stay the one place that
decides who is in. The views in ``storage.history`` join the league table to that membership.
See docs/DATA_MODEL.md, Migration 2.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from padres_analytics.storage.history import create_views, run_checks
from padres_analytics.storage.schemas import CUTOVER_TABLES

if TYPE_CHECKING:
    import duckdb

logger = logging.getLogger(__name__)

# target table -> (its ID column, its name column)
_COLUMNS: dict[str, tuple[str, str]] = {
    "statcast_pitches": ("pitcher_id", "pitcher_name"),
    "statcast_batter_pitches": ("batter_id", "batter_name"),
    "statcast_batted_balls": ("player_id", "player_name"),
}


class CutoverRefusedError(RuntimeError):
    """A cutover gate (C9 or C10) did not pass, so no table was touched."""


def is_table(conn: duckdb.DuckDBPyConnection, name: str) -> bool:
    """True when ``name`` is a base table (a retired per-player table is a view)."""
    row = conn.execute(
        "SELECT 1 FROM information_schema.tables WHERE table_schema = 'main' "
        "AND table_name = ? AND table_type = 'BASE TABLE'",
        [name],
    ).fetchone()
    return row is not None


def record_tracked(
    conn: duckdb.DuckDBPyConnection,
    target: str,
    player_id: int,
    season: int,
    source: str,
    display_name: str | None,
) -> None:
    """Put a player-season in ``target``'s view population, naming the ingest that did it.

    The stored name is the last writer's, matching today's delete-and-reinsert behavior.
    """
    if target not in _COLUMNS:
        raise ValueError(f"unknown target table {target!r}")
    conn.execute(
        """
        INSERT INTO statcast_tracked_players
            (player_id, season, target_table, sources, display_name)
        VALUES (?, ?, ?, [?], ?)
        ON CONFLICT (player_id, season, target_table) DO UPDATE SET
            sources = list_sort(list_distinct(list_concat(sources, [excluded.sources[1]]))),
            display_name = excluded.display_name
        """,
        [player_id, season, target, source, display_name],
    )


def untrack(conn: duckdb.DuckDBPyConnection, target: str, player_id: int, season: int) -> None:
    """Drop a player-season whose fetch came back empty, as the ingest drops its stored rows."""
    conn.execute(
        "DELETE FROM statcast_tracked_players "
        "WHERE player_id = ? AND season = ? AND target_table = ?",
        [player_id, season, target],
    )


def seed_tracked(conn: duckdb.DuckDBPyConnection) -> dict[str, int]:
    """One-time fill from each current table's own distinct ``(id, season, name)`` rows.

    Idempotent: a player-season already recorded keeps its row. Each table is seeded on its
    own, with no precedence across tables, so every view prints the name its table holds.

    Returns:
        Rows added per target table.
    """
    added: dict[str, int] = {}
    for target, (who, name) in _COLUMNS.items():
        if not is_table(conn, target):
            raise CutoverRefusedError(f"{target} is not a table; the seed runs before cutover")
        before = _count(conn, target)
        conn.execute(
            f"""
            INSERT INTO statcast_tracked_players
            SELECT {who}, season, '{target}', ['seed'], min({name})
            FROM {target} GROUP BY {who}, season
            ON CONFLICT DO NOTHING
            """
        )
        added[target] = _count(conn, target) - before
    return added


def _count(conn: duckdb.DuckDBPyConnection, target: str) -> int:
    row = conn.execute(
        "SELECT count(*) FROM statcast_tracked_players WHERE target_table = ?", [target]
    ).fetchone()
    return int(row[0]) if row else 0


def cutover(conn: duckdb.DuckDBPyConnection) -> list[str]:
    """Replace the per-player tables with same-population views, behind C9 and C10.

    Each table is renamed to ``<name>_retired`` (a rollback, dropped later by hand) and the
    original name becomes a view over the league table. Nothing happens unless C9 and C10 both
    pass; C10 needs ``hist`` attached, and a check that could not run refuses the cutover.

    Raises:
        CutoverRefusedError: A gate failed or could not run, or a table was already retired.
    """
    create_views(conn, temporary=False)
    for result in run_checks(conn, ("C9", "C10")):
        if result.status != "pass":
            raise CutoverRefusedError(
                f"{result.name} {result.status} ({result.failing} rows): {result.detail}"
            )
    done: list[str] = []
    conn.execute("BEGIN")
    try:
        for table in CUTOVER_TABLES:
            if not is_table(conn, table):
                raise CutoverRefusedError(f"{table} is not a table; cutover already ran")
            for (index,) in conn.execute(
                "SELECT index_name FROM duckdb_indexes() WHERE table_name = ?", [table]
            ).fetchall():
                conn.execute(f'DROP INDEX "{index}"')  # DuckDB won't rename a table it indexes
            conn.execute(f"ALTER TABLE {table} RENAME TO {table}_retired")
            conn.execute(f"CREATE VIEW {table} AS SELECT * FROM {table}_tracked")
            done.append(table)
    except Exception:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    logger.info("cutover: %s are views now; the retired tables are kept", ", ".join(done))
    return done
