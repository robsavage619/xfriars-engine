"""The loads ``pad sync`` leaves out, in one nightly run after it.

Each step opens the database for itself, so other jobs get their turn between steps, and one
failed step does not stop the rest. Every step is safe to run again. Between seasons the run
loads nothing and only
checks the stored season totals.

Run: ``python -m padres_analytics.ingest.nightly --minors PATH``. Fill an old hole with
``--feed pitcher-body --start 2021-04-15 --end 2021-10-03``.
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import duckdb

from padres_analytics.ingest import (
    milb_daily,
    milb_statcast,
    pitch_staff,
    savant_daily,
    totals,
)
from padres_analytics.ingest.lineups import ingest_lineups
from padres_analytics.ingest.mlb_api import MlbStatsClient, ingest_leaders, ingest_milb
from padres_analytics.ingest.win_probability import ingest_win_probability
from padres_analytics.storage.db import connect

if TYPE_CHECKING:
    from collections.abc import Iterator

logger = logging.getLogger(__name__)

OPENS, CLOSES = (3, 15), (11, 10)  # month and day; outside them there is nothing to load
LATE_DAYS = 4  # Savant and the scorers still change the last few days
MAX_BAD_DAYS = 5  # in a row
MIN_SAMPLE = 60  # pitchers; early in a season too few have the innings
MINORS_OPEN_BY = (4, 10)
SUNDAY = 6


class StepFailedError(RuntimeError):
    """A step ran and its result is not good enough."""


def season_days(conn: duckdb.DuckDBPyConnection, season: int) -> tuple[date, date] | None:
    """First and last finished regular-season day in the stored schedule."""
    row = conn.execute(
        "SELECT min(game_date), max(game_date) FROM game_schedule "
        "WHERE season = ? AND game_type = 'R' AND home_score IS NOT NULL",
        [season],
    ).fetchone()
    return (row[0], row[1]) if row and row[0] else None


def load_feed(
    conn: duckdb.DuckDBPyConnection,
    feed: savant_daily.Feed,
    start: date,
    end: date,
    today: date,
    *,
    fetch: savant_daily.Fetch = savant_daily.fetch_day,
    delay_seconds: float = savant_daily.DELAY_SECONDS,
) -> str:
    """Load a day-by-day Savant page and step over a day that will not load.

    The loader itself stops at a bad day, which is right for a person watching and would leave a
    nightly run stuck there all season. A hole is asked for again on every run. It fails the step
    once, on the run when it turns ``LATE_DAYS`` old, so it is reported and then not repeated.

    Raises:
        StepFailedError: Too many bad days in a row, or a hole that has just become late.
    """
    rows = in_a_row = 0
    holes: list[date] = []
    while start <= end:
        try:
            rows += savant_daily.ingest_days(
                conn, feed, start, end, fetch=fetch, delay_seconds=delay_seconds
            )["rows"]
            break
        except savant_daily.DayFailedError as exc:
            in_a_row = in_a_row + 1 if exc.day == start and holes else 1
            rows += exc.rows
            holes.append(exc.day)
            start = exc.day + timedelta(1)
            if in_a_row >= MAX_BAD_DAYS:
                raise StepFailedError(f"{in_a_row} bad days in a row, last: {exc}") from exc
    text = f"{rows} rows" + (f"; no data for {', '.join(map(str, holes))}" if holes else "")
    if any((today - day).days == LATE_DAYS for day in holes):
        raise StepFailedError(text)
    return text


def _answered(result: tuple[int, list[int]]) -> str:
    rows, missed = result
    if missed:
        raise StepFailedError(f"{rows} rows; no answer for games {missed}")
    return f"{rows} rows"


def _rows(n: int) -> str:
    if not n:
        raise StepFailedError("no rows")
    return f"{n} rows"


def _pitch_sample(conn: duckdb.DuckDBPyConnection, season: int) -> str:
    from padres_analytics.detect.pitch_percentiles import compute_pitch_percentiles

    ids = pitch_staff.league_sample_ids(conn, season)
    if len(ids) < MIN_SAMPLE:
        return f"too early: {len(ids)} pitchers have the innings"
    got = pitch_staff.ingest_league_sample(conn, season, ids)
    if empty := [name for name, n in got.items() if not n]:
        raise StepFailedError(f"no pitches for {', '.join(empty)}")
    return f"{len(got)} pitchers, {compute_pitch_percentiles(conn, season)} percentile rows"


def _minor_lines(conn: duckdb.DuckDBPyConnection, today: date) -> str:
    """Two weeks again: the scorers correct lines after the daily job's three days."""
    with MlbStatsClient(politeness_delay=0.5) as client:
        out = milb_daily.load_range(conn, today - timedelta(14), today - timedelta(1), client)
    if out["failed"]:
        raise StepFailedError(f"failed: {out['failed']}")
    return f"{out['new']} new, {out['changed']} changed"


def _minor_pitches(path: Path, today: date) -> str:
    with duckdb.connect(str(path)) as conn:
        milb_statcast.create_tables(conn)
        try:
            milb_statcast.load_schedule(conn, today.year)
        except ValueError:
            if today < date(today.year, *MINORS_OPEN_BY):
                return "no games yet"
            raise
        # Yesterday can still be filling up on Savant; the next runs ask for it again.
        failed = milb_statcast.load_season(
            conn, today.year, refresh_from=today - timedelta(LATE_DAYS)
        )
        milb_statcast.check_season(conn, today.year)
        row = conn.execute("SELECT max(game_date), sum(rows) FROM days").fetchone()
    if failed:
        raise StepFailedError(f"failed days: {failed}")
    return f"through {row[0]}, {row[1]} pitches held" if row else "nothing held"


def _totals() -> str:
    bad = totals.run_check()
    for line in bad:
        logger.error(line)
    if bad:
        raise StepFailedError(f"{len(bad)} club-seasons do not add up, first: {bad[0]}")
    return "every club adds up"


def steps(today: date, minors: Path) -> Iterator[tuple[str, Callable[[], str]]]:
    """The night's steps in order. The major league ones need the sync's schedule."""
    season = today.year
    with connect(read_only=True) as conn:
        played = season_days(conn, season)

    def on_live(work: Callable[[duckdb.DuckDBPyConnection], str]) -> Callable[[], str]:
        def step() -> str:
            with connect() as conn:
                return work(conn)

        return step

    if played:
        first, last = played
        last = min(last, today - timedelta(1))
        yield "leaders", on_live(lambda c: _rows(ingest_leaders(c, season)))
        # ponytail: refetches the season's boxscores, 6 min by September; skip stored games if
        # that ever crowds the 05:30 job.
        yield "lineups", on_live(lambda c: _answered(ingest_lineups(c, season)))
        for name, feed in savant_daily.FEEDS.items():
            yield name, on_live(lambda c, f=feed: load_feed(c, f, first, last, today))
        if today.month >= 10:
            yield "win-probability", on_live(lambda c: _answered(ingest_win_probability(c, season)))
        if today.weekday() == SUNDAY:
            yield "pitch-sample", on_live(lambda c: _pitch_sample(c, season))
    if today >= date(season, *MINORS_OPEN_BY):
        yield "affiliate-hitting", on_live(lambda c: _rows(ingest_milb(c, season)))
        if today.weekday() == SUNDAY:
            yield "minor-lines", on_live(lambda c: _minor_lines(c, today))
    yield "minor-pitches", lambda: _minor_pitches(minors, today)
    yield "totals", _totals


def run(todo: Iterator[tuple[str, Callable[[], str]]]) -> list[str]:
    """Run every step and return the names of the ones that failed."""
    failed = []
    for name, step in todo:
        try:
            logger.info("STEP %s ok: %s", name, step())
        except Exception as exc:
            logger.exception("STEP %s FAILED: %s", name, exc)
            failed.append(name)
    return failed


def main(argv: list[str] | None = None) -> int:
    """Exit 0 when every step is good, 1 when one failed."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--minors", type=Path, help="the minor-league pitch file")
    parser.add_argument("--today", type=date.fromisoformat, default=date.today())
    parser.add_argument("--only", nargs="+", help="run just these steps")
    parser.add_argument("--feed", choices=sorted(savant_daily.FEEDS))
    parser.add_argument("--start", type=date.fromisoformat)
    parser.add_argument("--end", type=date.fromisoformat)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    if args.feed:
        if not (args.start and args.end):
            parser.error("--feed needs --start and --end")
        feed = savant_daily.FEEDS[args.feed]

        def fill() -> str:
            with connect() as conn:
                return load_feed(conn, feed, args.start, args.end, args.today)

        failed = run(iter([(args.feed, fill)]))
    else:
        if not args.minors:
            parser.error("--minors is required")
        if OPENS <= (args.today.month, args.today.day) <= CLOSES:
            night = steps(args.today, args.minors)
        else:
            logger.info("offseason, nothing to load")
            night = iter([("totals", _totals)])  # the Sunday sync still rewrites seasons
        todo = (s for s in night if not args.only or s[0] in args.only)
        failed = run(todo)
    logger.info("DONE%s", f" with failures: {', '.join(failed)}" if failed else "")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
