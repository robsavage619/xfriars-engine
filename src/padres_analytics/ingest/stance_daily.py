"""Savant batting stance by hitter and day: foot spacing, stance angle, box position.

Storage only; no detector reads it. The averages cover the hitter's tracked swings that day, so
a doubleheader is one row. ``stance_angle`` keeps Savant's sign: negative is open.
"""

from __future__ import annotations

import csv
import io
import logging
import time
from collections.abc import Callable
from datetime import date, timedelta
from typing import TYPE_CHECKING

import httpx

from padres_analytics.ingest.runs import (
    ShortReplyError,
    games_played,
    record_run,
    refuse_short,
)

if TYPE_CHECKING:
    import duckdb

logger = logging.getLogger(__name__)

URL = "https://baseballsavant.mlb.com/visuals/batting-stance"
SOURCE = "baseball-savant/batting-stance-daily"
FIRST_SEASON = 2023
DELAY_SECONDS = 2.0
# A full slate with doubleheaders is about 350 hitters; a season list is 600 or more, which is
# what Savant would send if it ever ignored the dates.
MAX_HITTERS = 500
MEASURES = {
    "batter_y_position": "avg_batter_y_position",
    "batter_x_position": "avg_batter_x_position",
    "foot_sep": "avg_foot_sep",
    "stance_angle": "avg_stance_angle",
    "intercept_y_vs_batter": "avg_intercept_y_vs_batter",
    "intercept_y_vs_plate": "avg_intercept_y_vs_plate",
}

Fetch = Callable[[date], str]


def fetch_day(day: date) -> str:
    """One day of Savant's batting-stance CSV, every hitter with a tracked swing."""
    reply = httpx.get(
        URL,
        params={
            "type": "batter", "gameType": "Regular", "seasonStart": day.year,
            "seasonEnd": day.year, "minSwings": 1, "minGroupSwings": 1,
            "dateStart": day.isoformat(), "dateEnd": day.isoformat(), "csv": "true",
        },
        timeout=60.0,
    )  # fmt: skip
    reply.raise_for_status()
    return reply.content.decode("utf-8-sig")


def parse_day(text: str, day: date) -> list[list[object]]:
    """Rows for ``batting_stance_daily``, in column order.

    Raises:
        ValueError: The reply is not the expected CSV, repeats a hitter, or is too long for a day.
    """
    reader = csv.DictReader(io.StringIO(text.removeprefix("\ufeff")))
    missing = {"id", "name", "bat_side", *MEASURES.values()} - set(reader.fieldnames or ())
    if missing:
        raise ValueError(f"{day}: reply lacks columns {sorted(missing)}")
    rows: list[list[object]] = [
        [day, int(r["id"]), r["bat_side"], day.year, r["name"]]
        + [float(r[c]) if r[c] else None for c in MEASURES.values()]
        for r in reader
    ]
    if len(rows) > MAX_HITTERS:
        raise ValueError(f"{day}: {len(rows)} hitters is more than one day can hold")
    if len({(r[1], r[2]) for r in rows}) != len(rows):
        raise ValueError(f"{day}: reply repeats a hitter")
    return rows


def _store(conn: duckdb.DuckDBPyConnection, day: date, rows: list[list[object]]) -> None:
    refuse_short(conn, "batting_stance_daily", "game_date = ?", [day], len(rows))
    if not rows:
        return
    cols = ["game_date", "player_id", "bat_side", "season", "player_name", *MEASURES]
    conn.execute("BEGIN")
    try:
        conn.execute("DELETE FROM batting_stance_daily WHERE game_date = ?", [day])
        conn.executemany(
            f"INSERT INTO batting_stance_daily ({', '.join(cols)}) "
            f"VALUES ({', '.join('?' * len(cols))})",
            rows,
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


def ingest_stance_days(
    conn: duckdb.DuckDBPyConnection,
    start: date | None,
    end: date,
    *,
    fetch: Fetch = fetch_day,
    delay_seconds: float = DELAY_SECONDS,
) -> dict[str, int]:
    """Load each day from ``start`` to ``end``, replacing days already stored.

    Args:
        conn: Write-mode padres.db connection.
        start: First day; ``None`` continues from the last stored day, reloading it.
        end: Last day, included.
        fetch: ``day -> CSV text``; injectable for offline tests.
        delay_seconds: Pause between requests.

    Returns:
        Rows written, days asked for and days without hitters.

    Raises:
        ValueError: The range is empty, or starts before Savant's coverage.
        RuntimeError: A day failed, or a day with finished games came back empty. Good days stay.
    """
    first = start
    if first is None:
        last = conn.execute("SELECT max(game_date) FROM batting_stance_daily").fetchone()
        first = last[0] if last else None
    if first is None:
        raise ValueError("batting_stance_daily is empty: pass a start date for the first run")
    if first > end or first.year < FIRST_SEASON:
        raise ValueError(f"bad range {first}..{end}; Savant's stance data starts in {FIRST_SEASON}")
    days = [first + timedelta(n) for n in range((end - first).days + 1)]
    written = 0
    empty: list[date] = []
    failed: list[date] = []
    with record_run(conn, SOURCE, note=f"{first}..{end}") as run:
        for i, day in enumerate(days):
            if i:
                time.sleep(delay_seconds)
            try:
                rows = parse_day(fetch(day), day)
                _store(conn, day, rows)
            except (httpx.HTTPError, ValueError, ShortReplyError) as exc:
                logger.error("batting stance %s failed: %s", day, exc)
                failed.append(day)
                continue
            written += len(rows)
            if not rows:
                empty.append(day)
        missed = [d for d in empty if games_played(conn, d, d)]
        if failed or missed:
            raise RuntimeError(
                f"{written} rows kept; failed: {[str(d) for d in failed]}; "
                f"empty on a game day: {[str(d) for d in missed]}"
            )
        run["rows_written"] = written
        run["source_version"] = "baseball-savant batting-stance csv"
        run["coverage_start"], run["coverage_through"] = first, end
        run["counts"] = {"days": len(days), "empty": len(empty)}
        run["checks"] = {
            "no_empty_game_day": {"ok": True, "detail": f"{len(empty)} days without hitters"}
        }
    return {"rows": written, "days": len(days), "empty": len(empty)}
