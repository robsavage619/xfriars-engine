"""Savant pages that answer for a single day: batting stance, and the pitcher's body at release.

Storage only; no detector reads them. Each row is a player's average for the day, so a
doubleheader is one row. ``stance_angle`` keeps Savant's sign: negative is open. The pitcher
columns marked relative are measured from the body's center, so where the pitcher stood is
``release_pos_x`` minus ``release_ball_x_rel``.

Past stance days carry hindsight. Savant averages a hitter's competitive swings, and its speed
cutoff for those comes from the whole season, so a day fetched later can differ from the day as
first published. Only rows whose ``ingested_at`` is close to ``game_date`` are what was known then.
"""

from __future__ import annotations

import csv
import io
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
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

BASE = "https://baseballsavant.mlb.com"
DELAY_SECONDS = 2.0


@dataclass(frozen=True)
class Feed:
    """One day-filtered page. ``columns`` maps the CSV's names to the table's.

    ``max_rows`` sits between a full slate and a season list, which is what Savant would send
    if it ever ignored the dates.
    """

    table: str
    path: str
    params: tuple[tuple[str, str], ...]
    keys: dict[str, str]
    columns: dict[str, str]
    first_season: int
    max_rows: int


STANCE = Feed(
    table="batting_stance_daily",
    path="/visuals/batting-stance",
    params=(
        ("type", "batter"), ("gameType", "Regular"), ("seasonStart", "{year}"),
        ("seasonEnd", "{year}"), ("minSwings", "1"), ("minGroupSwings", "1"),
    ),
    keys={"id": "player_id", "bat_side": "bat_side", "name": "player_name"},
    columns={
        "avg_batter_y_position": "batter_y_position",
        "avg_batter_x_position": "batter_x_position",
        "avg_foot_sep": "foot_sep",
        "avg_stance_angle": "stance_angle",
        "avg_intercept_y_vs_batter": "intercept_y_vs_batter",
        "avg_intercept_y_vs_plate": "intercept_y_vs_plate",
    },
    first_season=2023,
    max_rows=500,
)  # fmt: skip
PITCHER_BODY = Feed(
    table="pitcher_body_daily",
    path="/leaderboard/pitcher-arm-angles",
    params=(("season", "{year}"), ("min", "1")),
    keys={"pitcher": "player_id", "pitch_hand": "pitch_hand", "pitcher_name": "player_name"},
    columns={
        "n_pitches": "pitches",
        "ball_angle": "arm_angle",
        "relative_release_ball_x": "release_ball_x_rel",
        "release_ball_z": "release_ball_z",
        "relative_shoulder_x": "shoulder_x_rel",
        "shoulder_z": "shoulder_z",
    },
    first_season=2020,
    max_rows=350,
)
FEEDS = {"stance": STANCE, "pitcher-body": PITCHER_BODY}

Fetch = Callable[[Feed, date], str]


def fetch_day(feed: Feed, day: date) -> str:
    """One day of a feed's CSV."""
    params = {k: v.format(year=day.year) for k, v in feed.params}
    params |= {"dateStart": day.isoformat(), "dateEnd": day.isoformat(), "csv": "true"}
    reply = httpx.get(BASE + feed.path, params=params, timeout=60.0)
    reply.raise_for_status()
    return reply.content.decode("utf-8-sig")


def parse_day(feed: Feed, text: str, day: date) -> list[list[object]]:
    """Rows for the feed's table: date, season, keys, then measures.

    Raises:
        ValueError: The reply is not the expected CSV, repeats a player, or is too long for a day.
    """
    reader = csv.DictReader(io.StringIO(text.removeprefix("\ufeff")))
    missing = {*feed.keys, *feed.columns} - set(reader.fieldnames or ())
    if missing:
        raise ValueError(f"{day}: reply lacks columns {sorted(missing)}")
    rows: list[list[object]] = [
        [day, day.year]
        + [int(r[c]) if name == "player_id" else r[c] for c, name in feed.keys.items()]
        + [float(r[c]) if r[c] else None for c in feed.columns]
        for r in reader
    ]
    if len(rows) > feed.max_rows:
        raise ValueError(f"{day}: {len(rows)} players is more than one day can hold")
    if len({(r[2], r[3]) for r in rows}) != len(rows):
        raise ValueError(f"{day}: reply repeats a player")
    return rows


def _store(
    conn: duckdb.DuckDBPyConnection, feed: Feed, day: date, rows: list[list[object]]
) -> None:
    refuse_short(conn, feed.table, "game_date = ?", [day], len(rows))
    if not rows:
        return
    cols = ["game_date", "season", *feed.keys.values(), *feed.columns.values()]
    conn.execute("BEGIN")
    try:
        conn.execute(f"DELETE FROM {feed.table} WHERE game_date = ?", [day])
        conn.executemany(
            f"INSERT INTO {feed.table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
            rows,
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


def ingest_days(
    conn: duckdb.DuckDBPyConnection,
    feed: Feed,
    start: date | None,
    end: date,
    *,
    fetch: Fetch = fetch_day,
    delay_seconds: float = DELAY_SECONDS,
) -> dict[str, int]:
    """Load each day from ``start`` to ``end``, replacing days already stored.

    Args:
        conn: Write-mode padres.db connection.
        feed: One of :data:`FEEDS`.
        start: First day; ``None`` continues from the last stored day, reloading it.
        end: Last day, included.
        fetch: ``(feed, day) -> CSV text``; injectable for offline tests.
        delay_seconds: Pause between requests.

    Returns:
        Rows written, days asked for and days without players.

    Raises:
        ValueError: The range is empty, or starts before Savant's coverage.
        RuntimeError: A day failed, or a day with finished games came back empty. Good days stay.
    """
    first = start
    if first is None:
        last = conn.execute(f"SELECT max(game_date) FROM {feed.table}").fetchone()
        first = last[0] if last else None
    if first is None:
        raise ValueError(f"{feed.table} is empty: pass a start date for the first run")
    if first > end or first.year < feed.first_season:
        raise ValueError(f"bad range {first}..{end}; {feed.table} starts in {feed.first_season}")
    days = [first + timedelta(n) for n in range((end - first).days + 1)]
    written = 0
    empty: list[date] = []
    failed: list[date] = []
    with record_run(conn, f"baseball-savant/{feed.table}", note=f"{first}..{end}") as run:
        for i, day in enumerate(days):
            if i:
                time.sleep(delay_seconds)
            try:
                rows = parse_day(feed, fetch(feed, day), day)
                _store(conn, feed, day, rows)
            except (httpx.HTTPError, ValueError, ShortReplyError) as exc:
                logger.error("%s %s failed: %s", feed.table, day, exc)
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
        run["source_version"] = f"baseball-savant {feed.path} csv"
        run["coverage_start"], run["coverage_through"] = first, end
        run["counts"] = {"days": len(days), "empty": len(empty)}
        run["checks"] = {
            "no_empty_game_day": {"ok": True, "detail": f"{len(empty)} days without players"}
        }
    return {"rows": written, "days": len(days), "empty": len(empty)}
