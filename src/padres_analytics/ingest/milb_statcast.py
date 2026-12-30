"""Minor-league pitch-level Statcast, one day at a time, into its own DuckDB file.

Savant tracks only some parks, so a day returns every tracked minor-league pitch and the
level comes from the Stats API schedule stored beside it. Pitches are kept as text, exactly as
filed, so no type guess can change a value; cast on read. A day is marked loaded only when it
returned rows, which makes a rerun resume and ask again about empty days.

Run: ``python -m padres_analytics.ingest.milb_statcast --db PATH --seasons 2026 2025``.
"""

from __future__ import annotations

import argparse
import csv
import io
import logging
import tempfile
import time
from collections.abc import Callable
from datetime import date
from pathlib import Path

import duckdb
import httpx

from padres_analytics.ingest.runs import ShortReplyError, refuse_short

logger = logging.getLogger(__name__)

SEARCH = "https://baseballsavant.mlb.com/statcast-search-minors/csv"
SCHEDULE = "https://statsapi.mlb.com/api/v1/schedule"
SPORTS = (11, 12, 13, 14, 16)
ROW_CAP = 25_000  # Savant cuts a reply here without saying so
DELAY_SECONDS = 3.0
MAX_FAILURES = 5  # days in a row
REQUIRED = ("game_pk", "game_date", "at_bat_number", "pitch_number")

Fetch = Callable[[date], str]


def fetch_day(day: date, *, waits: tuple[float, ...] = (10.0, 60.0)) -> str:
    """One day of tracked minor-league regular-season pitches, retried.

    Raises:
        httpx.HTTPError: If every attempt fails.
    """
    params = {
        "all": "true", "type": "details", "minors": "true", "hfGT": "R|",
        "hfSea": f"{day.year}|", "player_type": "pitcher",
        "game_date_gt": day.isoformat(), "game_date_lt": day.isoformat(),
    }  # fmt: skip
    for wait in waits:
        try:
            reply = httpx.get(SEARCH, params=params, timeout=180.0)
            reply.raise_for_status()
            return reply.content.decode("utf-8-sig")
        except httpx.HTTPError as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status in (403, 429):
                raise RuntimeError(f"{day}: rate limited ({status}), stopping") from exc
            logger.warning("%s failed (%s); retrying in %ss", day, exc, wait)
            time.sleep(wait)
    reply = httpx.get(SEARCH, params=params, timeout=180.0)
    reply.raise_for_status()
    return reply.content.decode("utf-8-sig")


def count_rows(text: str, day: date) -> int:
    """Rows in one day's CSV, after checking that the reply is whole.

    Raises:
        ValueError: If the reply is not the CSV, is cut off, hits the row cap or holds
            another day.
    """
    reader = csv.DictReader(io.StringIO(text))
    if missing := set(REQUIRED) - set(reader.fieldnames or ()):
        raise ValueError(f"{day}: reply lacks columns {sorted(missing)}")
    n = 0
    for row in reader:
        if None in row or None in row.values():
            raise ValueError(f"{day}: reply is cut off inside a row")
        if row["game_date"] != day.isoformat():
            raise ValueError(f"{day}: reply holds {row['game_date']}")
        n += 1
    if n >= ROW_CAP:
        raise ValueError(f"{day}: {n} rows reaches the cap, so the day is incomplete")
    return n


def load_day(conn: duckdb.DuckDBPyConnection, day: date, text: str) -> int:
    """Replace one day's pitches and mark it loaded; return the rows written."""
    n = count_rows(text, day)
    if not n:
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "day.csv"
        path.write_text(text, encoding="utf-8")
        source = f"read_csv('{path}', all_varchar=true, header=true, delim=',', quote='\"')"
        conn.execute(f"CREATE TABLE IF NOT EXISTS pitches AS FROM {source} LIMIT 0")
        refuse_short(conn, "pitches", "game_date = ?", [day.isoformat()], n)
        conn.execute("BEGIN")
        try:
            conn.execute("DELETE FROM pitches WHERE game_date = ?", [day.isoformat()])
            conn.execute(f"INSERT INTO pitches BY NAME FROM {source}")
            stored = conn.execute(
                "SELECT count(*) FROM pitches WHERE game_date = ?", [day.isoformat()]
            ).fetchone()
            if not stored or stored[0] != n:
                raise ValueError(f"{day}: stored {stored} of {n} rows")
            conn.execute("INSERT OR REPLACE INTO days VALUES (?, ?, now())", [day, n])
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    return n


def create_tables(conn: duckdb.DuckDBPyConnection) -> None:
    """The bookkeeping tables; ``pitches`` takes its columns from the first day."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS days "
        "(game_date DATE PRIMARY KEY, rows INTEGER, loaded_at TIMESTAMP)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS games (game_pk BIGINT PRIMARY KEY, "
        "game_date DATE, sport_id INTEGER, level VARCHAR, league VARCHAR)"
    )


def load_schedule(conn: duckdb.DuckDBPyConnection, season: int) -> None:
    """Store the season's finished regular-season minor-league games."""
    rows = []
    for sport in SPORTS:
        reply = httpx.get(
            SCHEDULE,
            params={
                "sportId": sport,
                "startDate": f"{season}-03-01",
                "endDate": f"{season}-10-15",
                "gameType": "R",
                "hydrate": "team",
            },
            timeout=180.0,
        )
        reply.raise_for_status()
        for day in reply.json()["dates"]:
            for g in day["games"]:
                if g["status"].get("codedGameState") != "F":
                    continue
                team = g["teams"]["home"]["team"]
                rows.append(
                    [g["gamePk"], g["officialDate"], sport,
                     team.get("sport", {}).get("name"),
                     team.get("league", {}).get("name")]
                )  # fmt: skip
        time.sleep(1)
    if not rows:
        raise ValueError(f"{season}: the schedule returned no finished games")
    conn.executemany("INSERT OR REPLACE INTO games VALUES (?, ?, ?, ?, ?)", rows)


def load_season(
    conn: duckdb.DuckDBPyConnection,
    season: int,
    *,
    fetch: Fetch = fetch_day,
    delay_seconds: float = DELAY_SECONDS,
    refresh_from: date | None = None,
) -> dict[date, str]:
    """Load every scheduled day of a season that is not stored yet.

    Args:
        conn: Connection to the loader's own file.
        season: Season year; its schedule must be stored.
        fetch: ``day -> CSV text``; injectable for offline tests.
        delay_seconds: Pause between requests.
        refresh_from: Ask again for stored days from here on. Savant files some games late.

    Returns:
        The days that failed and why.

    Raises:
        RuntimeError: After :data:`MAX_FAILURES` failed days in a row.
    """
    days = [
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT game_date FROM games WHERE year(game_date) = ? "
            "AND game_date NOT IN (SELECT game_date FROM days WHERE game_date < ?) ORDER BY 1",
            [season, refresh_from or date.max],
        ).fetchall()
    ]
    failures = 0
    failed: dict[date, str] = {}
    for i, day in enumerate(days, 1):
        try:
            n = load_day(conn, day, fetch(day))
            failures = 0
            logger.info("%s (%d/%d): %d pitches", day, i, len(days), n)
        except (httpx.HTTPError, ValueError, ShortReplyError, duckdb.Error) as exc:
            failures += 1
            failed[day] = str(exc)
            logger.error("%s failed: %s", day, exc)
            if failures >= MAX_FAILURES:
                raise RuntimeError(f"{failures} days failed in a row") from exc
        time.sleep(delay_seconds)
    return failed


def check_season(conn: duckdb.DuckDBPyConnection, season: int) -> None:
    """Log games loaded against the schedule by level and league, and the missing ones."""
    conn.execute("CREATE TEMP TABLE IF NOT EXISTS got (game_pk BIGINT)")
    conn.execute("DELETE FROM got")
    if conn.execute("SELECT 1 FROM duckdb_tables() WHERE table_name = 'pitches'").fetchone():
        conn.execute("INSERT INTO got SELECT DISTINCT CAST(game_pk AS BIGINT) FROM pitches")
    summary = conn.execute(
        "SELECT g.sport_id, g.level, g.league, count(*), count(got.game_pk), "
        "list(g.game_pk ORDER BY g.game_date) FILTER (WHERE got.game_pk IS NULL) "
        "FROM games g LEFT JOIN got USING (game_pk) WHERE year(g.game_date) = ? "
        "GROUP BY 1, 2, 3 ORDER BY 1, 3",
        [season],
    ).fetchall()
    for _, level, league, scheduled, loaded, missing in summary:
        logger.info("CHECK %d %s | %s: %d of %d games", season, level, league, loaded, scheduled)
        # A league with no game at all is untracked, not a gap to list.
        if loaded and missing:
            logger.info("MISSING %d %s | %s: %s", season, level, league, missing)


def main() -> None:
    """Load and check each season in the order given."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--seasons", type=int, nargs="+", required=True)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if args.db.name in ("padres.db", "trades.db"):
        parser.error("this loader writes its own file")
    with duckdb.connect(str(args.db)) as conn:
        create_tables(conn)
        for season in args.seasons:
            load_schedule(conn, season)
            load_season(conn, season)
            check_season(conn, season)
    logger.info("DONE")


if __name__ == "__main__":
    main()
