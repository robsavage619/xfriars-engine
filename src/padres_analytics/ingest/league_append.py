"""Daily append of league-wide Statcast pitches to ``statcast_all_pitches``.

One day at a time: fetch every pitch for the day, then replace that day's rows in a
transaction. A day that comes back empty is reported and left alone (an off day and a failed
fetch look the same from here), so a run never deletes data it could not replace. Statcast
revises recent games, which is why the default window re-fetches the last few days. Running it
twice, or every night, leaves the same rows. Docs: docs/DATA_MODEL.md, Migration 2.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from padres_analytics.ingest.runs import games_played, record_run

if TYPE_CHECKING:
    import duckdb

logger = logging.getLogger(__name__)

TABLE = "statcast_all_pitches"
KEY = ("game_pk", "at_bat_number", "pitch_number")
OVERLAP_DAYS = 3  # recent games get corrected after the fact

Fetch = Callable[[date], Any]


@dataclass
class AppendResult:
    """What one append run did, day by day."""

    days: dict[str, int] = field(default_factory=dict)
    empty: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)

    @property
    def rows(self) -> int:
        """Rows written across all days."""
        return sum(self.days.values())


def _fetch_day(day: date, *, waits: tuple[float, ...] = (5.0, 30.0)) -> Any:
    """One day from Savant, retried: a busy Savant answers with a page pandas can't parse."""
    # pybaseball.statcast() moves any day before March 15 to March 15 (utils.statcast_date_range)
    # and returns nothing, so early spring games never arrived. Its own per-request call skips
    # that rule and is otherwise what statcast() runs.
    # ponytail: private pybaseball API; pin or vendor the request if an upgrade renames it.
    from pybaseball.statcast import _small_request

    for wait in (*waits, None):
        try:
            df = _small_request(day, day)
            return df if df is None or df.empty else df.convert_dtypes(convert_string=False)
        except Exception as exc:
            if wait is None:
                raise
            logger.warning("league append: %s attempt failed (%s); retrying in %ss", day, exc, wait)
            time.sleep(wait)


def default_start(conn: duckdb.DuckDBPyConnection) -> date | None:
    """The last stored game date minus the overlap, or None when the table is empty."""
    row = conn.execute(f"SELECT max(CAST(game_date AS DATE)) FROM {TABLE}").fetchone()
    last = row[0] if row else None
    return None if last is None else last - timedelta(days=OVERLAP_DAYS)


def _columns(conn: duckdb.DuckDBPyConnection) -> list[str]:
    return [str(r[1]) for r in conn.execute(f"PRAGMA table_info('{TABLE}')").fetchall()]


def append_league_pitches(
    conn: duckdb.DuckDBPyConnection,
    start: date,
    end: date,
    fetch: Fetch | None = None,
) -> AppendResult:
    """Replace each day in ``start..end`` with that day's league pitches.

    Args:
        conn: Write-mode padres.db connection.
        start: First day, inclusive.
        end: Last day, inclusive.
        fetch: Returns a DataFrame of one day's pitches; defaults to :func:`_fetch_day`.

    Returns:
        Rows written per day, the days that came back empty (left untouched), and the days
        that failed, with the reason.
    """
    fetch = fetch or _fetch_day
    columns = _columns(conn)
    result = AppendResult()
    day = start
    while day <= end:
        stamp = day.isoformat()
        try:
            df = fetch(day)
            if df is None or len(df) == 0:
                result.empty.append(stamp)
            else:
                result.days[stamp] = _replace_day(conn, day, df, columns)
        except Exception as exc:
            # One bad day must not hide the others; the caller sees it in `failed`.
            logger.error("league append: %s failed: %s", stamp, exc)
            result.failed[stamp] = str(exc)
        day += timedelta(days=1)
    return result


def _replace_day(conn: duckdb.DuckDBPyConnection, day: date, df: Any, columns: list[str]) -> int:
    df = df.copy()
    df["game_date"] = df["game_date"].astype(str).str[:10]
    if "game_year" in df.columns and "season" not in df.columns:
        df["season"] = df["game_year"]
    df = df[[c for c in columns if c in df.columns]]
    df = df[df["game_date"] == day.isoformat()].drop_duplicates(subset=list(KEY), keep="first")
    if df.empty:
        raise ValueError(f"fetch for {day} held no rows dated {day}")
    conn.register("_league_day", df)
    try:
        conn.execute("BEGIN")
        conn.execute(f"DELETE FROM {TABLE} WHERE CAST(game_date AS DATE) = ?", [day])
        conn.execute(f"INSERT INTO {TABLE} BY NAME SELECT * FROM _league_day")
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.unregister("_league_day")
    return len(df)


def run_append(
    conn: duckdb.DuckDBPyConnection,
    start: date | None,
    end: date,
    fetch: Fetch | None = None,
) -> AppendResult:
    """Append with an ``ingest_runs`` row; the default start follows the stored data.

    Raises:
        ValueError: No start was given and the table is empty, so there is no safe default.
    """
    first = start or default_start(conn)
    if first is None:
        raise ValueError(f"{TABLE} is empty: pass --start for the first run")
    with record_run(conn, "baseball-savant/league-pitches-append", note=f"{first}..{end}") as run:
        result = append_league_pitches(conn, first, end, fetch)
        run["rows_written"] = result.rows
        run["source_version"] = "baseball-savant statcast search csv"
        run["counts"] = {"days": len(result.days), "empty": len(result.empty),
                         "failed": len(result.failed)}  # fmt: skip
        if result.days:
            run["coverage_start"] = date.fromisoformat(min(result.days))
            run["coverage_through"] = date.fromisoformat(max(result.days))
            from padres_analytics.study.plate_appearances import append_checks

            run["checks"] = append_checks(conn, run["coverage_start"], run["coverage_through"])  # type: ignore[arg-type]
        played = {
            d: n for d in result.empty if (n := games_played(conn, *[date.fromisoformat(d)] * 2))
        }
        run["checks"] = {
            **run.get("checks", {}),  # type: ignore[dict-item]
            "no_empty_game_day": {
                "ok": not played,
                "detail": ", ".join(f"{d}: 0 pitches over {n} games" for d, n in played.items())
                or f"{len(result.empty)} days without games",
            },
        }
        if result.failed:
            raise RuntimeError(f"{len(result.failed)} day(s) failed: {sorted(result.failed)}")
    return result
