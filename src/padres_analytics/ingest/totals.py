"""Stored season lines against MLB's own club totals.

A load can report success and still be short: team lists once left out traded players, and
nothing noticed. MLB files a club total apart from the player lists, so a club whose stored
players do not add up to it is missing someone, or holding a stale line.

Run: ``python -m padres_analytics.ingest.totals``. Exit 1 when a club does not add up.
"""

from __future__ import annotations

import logging
import sys
from collections.abc import Callable

import duckdb

from padres_analytics.ingest.mlb_api import MlbStatsClient
from padres_analytics.storage.db import connect

logger = logging.getLogger(__name__)

LEAGUE_FROM = 2015  # every club is stored from here on; before it only some are
CLUBS = 30
# group -> stored table and {stored column: MLB's name for it}
GROUPS = {
    "hitting": ("player_season_batting", {"pa": "plateAppearances", "hr": "homeRuns"}),
    "pitching": ("player_season_pitching", {"tbf": "battersFaced", "hr": "homeRuns"}),
}

Totals = dict[int, tuple[int, ...]]  # team id -> the group's columns
Stored = dict[tuple[str, int], Totals]  # (group, season) -> totals
Fetch = Callable[[str, int], Totals]


def stored_totals(conn: duckdb.DuckDBPyConnection) -> Stored:
    """Sum the stored player lines by club and season."""
    out: Stored = {}
    for group, (table, columns) in GROUPS.items():
        sums = ", ".join(f"coalesce(sum({c}), 0)" for c in columns)
        for season, team, *values in conn.execute(
            f"SELECT season, team_id, {sums} FROM {table} GROUP BY 1, 2"
        ).fetchall():
            out.setdefault((group, season), {})[team] = tuple(int(v) for v in values)
    return out


def mlb_totals(client: MlbStatsClient) -> Fetch:
    """MLB's club totals for a group and season."""

    def fetch(group: str, season: int) -> Totals:
        data = client._get(
            "teams/stats",
            stats="season",
            group=group,
            season=season,
            sportIds=1,
            gameType="R",
        )
        names = GROUPS[group][1].values()
        return {
            s["team"]["id"]: tuple(int(s["stat"][n]) for n in names)
            for block in data.get("stats", [])
            for s in block.get("splits", [])
        }

    return fetch


def check(stored: Stored, fetch: Fetch) -> list[str]:
    """Every club and season that does not add up, one line each."""
    bad: list[str] = []
    for (group, season), clubs in sorted(stored.items()):
        theirs = fetch(group, season)
        whole = season >= LEAGUE_FROM
        if not theirs or (whole and len(theirs) < CLUBS):
            bad.append(f"{group} {season}: MLB answered for {len(theirs)} clubs")
            continue
        names = list(GROUPS[group][1])
        for team in sorted(theirs if whole else clubs):
            ours, want = clubs.get(team), theirs.get(team)
            if ours != want:
                was = "nothing" if ours is None else dict(zip(names, ours, strict=True))
                real = "nothing" if want is None else dict(zip(names, want, strict=True))
                bad.append(f"{group} {season} team {team}: stored {was}, MLB {real}")
    return bad


def run_check() -> list[str]:
    """Check the live store, holding the database only while reading it."""
    with connect(read_only=True) as conn:
        stored = stored_totals(conn)
    if not stored:
        return ["no season lines are stored"]
    with MlbStatsClient(politeness_delay=0.3) as client:
        return check(stored, mlb_totals(client))


def main() -> int:
    """Log every mismatch; exit 1 when there is one."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    bad = run_check()
    for line in bad:
        logger.error(line)
    logger.info("%d club-seasons do not add up", len(bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
