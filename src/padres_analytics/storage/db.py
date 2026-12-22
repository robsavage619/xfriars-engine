"""DuckDB connection helpers."""

from __future__ import annotations

import logging
import os
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

import duckdb

from padres_analytics.config import DUCKDB_PATH

if TYPE_CHECKING:
    from collections.abc import Iterator

logger = logging.getLogger(__name__)


LOCK_RETRY_SECONDS = 15


def _lock_wait() -> float:
    """Seconds to wait for another process to release the file: none at a terminal."""
    env = os.environ.get("PADRES_DB_LOCK_WAIT")
    if env is not None:
        return float(env)
    return 0.0 if sys.stdin.isatty() else 900.0


class SchemaVersionError(RuntimeError):
    """Raised when a write targets a store whose schema is not the one this code writes."""


class TradesDbNotFoundError(FileNotFoundError):
    """Raised when the savage-trade-evaluator trades.db cannot be located."""


@contextmanager
def connect(
    path: Path | None = None,
    read_only: bool = False,
    *,
    migrate: bool = False,
) -> Iterator[duckdb.DuckDBPyConnection]:
    """Open a padres.db connection scoped to a ``with`` block.

    Args:
        path: Database path. Defaults to config.DUCKDB_PATH.
        read_only: Open in read-only mode.
        migrate: Allow a store older than this code, because the caller runs
            ``initialize`` before it writes. Everyone else is refused.

    Without a terminal (a scheduled job) a lock held by another process is retried for up to
    ``PADRES_DB_LOCK_WAIT`` seconds (default 900) instead of failing at once.

    Yields:
        An open DuckDB connection, closed on context exit.

    Raises:
        SchemaVersionError: On a write to a store whose schema is not the code's.
    """
    target = path or DUCKDB_PATH
    if not read_only:
        target.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + _lock_wait()
    while True:
        try:
            conn = duckdb.connect(str(target), read_only=read_only)
            break
        except duckdb.IOException as exc:
            if "lock" not in str(exc).lower() or time.monotonic() >= deadline:
                raise
            logger.warning("database locked, retrying in %ds: %s", LOCK_RETRY_SECONDS, exc)
            time.sleep(LOCK_RETRY_SECONDS)
    try:
        if not read_only and not migrate:
            require_current_schema(conn, target)
        yield conn
    finally:
        conn.close()


def require_current_schema(conn: duckdb.DuckDBPyConnection, target: Path) -> None:
    """Refuse a store whose schema is not this code's; it could fail or corrupt mid-write."""
    from padres_analytics.storage.schemas import SCHEMA_VERSION

    try:
        row = conn.execute("SELECT max(version) FROM schema_version").fetchone()
    except duckdb.CatalogException:
        row = None
    if row is None or row[0] is None:
        if conn.execute("SELECT count(*) FROM duckdb_tables() WHERE NOT temporary").fetchone() == (
            0,
        ):
            return  # brand new and empty: nothing to protect
        raise SchemaVersionError(f"{target} has tables but no schema version. Run 'pad init'.")
    if row[0] > SCHEMA_VERSION:
        raise SchemaVersionError(
            f"{target} is at schema {row[0]}, newer than this code's {SCHEMA_VERSION}. "
            "Update the code before writing."
        )
    if row[0] < SCHEMA_VERSION:
        raise SchemaVersionError(
            f"{target} is at schema {row[0]} and this code writes schema {SCHEMA_VERSION}. "
            "Back it up, then run 'pad init' to migrate it."
        )


def attach_trades(conn: duckdb.DuckDBPyConnection) -> None:
    """Attach savage-trade-evaluator's trades.db as ``hist`` (read-only).

    Path resolution order:
    1. PADRES_TRADES_DB_PATH environment variable
    2. Default sibling-project path

    Args:
        conn: An open DuckDB connection to attach trades.db onto.

    Raises:
        TradesDbNotFoundError: If trades.db cannot be located.
    """
    env_path = os.environ.get("PADRES_TRADES_DB_PATH")
    if env_path:
        trades_path = Path(env_path)
    else:
        # Default: sibling project at the same directory level
        trades_path = (
            Path(__file__).resolve().parents[4]
            / "savage-trade-evaluator"
            / "data"
            / "duckdb"
            / "trades.db"
        )

    if not trades_path.exists():
        raise TradesDbNotFoundError(
            f"trades.db not found at {trades_path}. "
            "Set PADRES_TRADES_DB_PATH to the correct absolute path."
        )

    conn.execute(f"ATTACH '{trades_path}' AS hist (READ_ONLY)")
    logger.debug("Attached trades.db as hist from %s", trades_path)
