"""Every MLB hitter with 300+ PA on one axis: expected wOBA as Savant stores it.

Each figure is a stored ``statcast_batting_expected`` column; the only operations are the
PA filter, a sort, a count (the rank) and one PA-weighted mean over the same cohort, the
league expected wOBA a guide marks. Padres are the stored 40-man roster minus anyone
out (injured list, minors), and
players the caller names as incoming come from a stored trade. Run
``python -m padres_analytics.export.league <dir> <season> [incoming_id ...]``.
"""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict

from padres_analytics.detect.sql import available_roster_ids
from padres_analytics.export import ExportError

if TYPE_CHECKING:
    import duckdb

MIN_PA = 300
PADRES_TEAM_ID = 135


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Hitter(_Strict):
    """One hitter's stored expected wOBA and rank (ties share the better rank)."""

    player_id: int
    name: str
    est_woba: float
    rank: int
    club: Literal["padres", "incoming"] | None


class LeagueField(_Strict):
    """The allow-list for the league-field record."""

    kind: Literal["league_field"] = "league_field"
    season: int
    min_pa: int
    league_est_woba_pa_weighted: float
    league_est_woba_min_pa: int
    league_est_woba_hitters: int
    padres_in_field: int
    padres_above_league: int
    through: date | None
    sources: list[str]
    coverage_window: str
    hitters: list[Hitter]


def league_est_woba(conn: duckdb.DuckDBPyConnection, season: int) -> tuple[float, int] | None:
    """PA-weighted expected wOBA over the season's hitters with ``MIN_PA``+ PA, and their count."""
    row = conn.execute(
        "SELECT SUM(est_woba * pa) / SUM(pa), COUNT(*) FROM statcast_batting_expected"
        " WHERE year = ? AND pa >= ? AND est_woba IS NOT NULL",
        [season, MIN_PA],
    ).fetchone()
    if row is None or not row[1]:
        return None
    return round(float(row[0]), 3), int(row[1])


def export_league(
    conn: duckdb.DuckDBPyConnection, season: int, out_dir: Path, incoming: tuple[int, ...] = ()
) -> LeagueField:
    """Write ``league-<season>.json``, hitters sorted best expected wOBA first.

    Raises:
        ExportError: If no hitter clears the PA floor, or a stored figure is missing.
    """
    rows = conn.execute(
        "SELECT player_id, player_name, est_woba, ingested_at FROM statcast_batting_expected"
        " WHERE year = ? AND pa >= ? ORDER BY est_woba DESC, player_id",
        [season, MIN_PA],
    ).fetchall()
    if not rows:
        raise ExportError(f"no hitters with {MIN_PA}+ PA in {season}")
    padres = {
        int(p)
        for (p,) in conn.execute(
            "SELECT player_id FROM team_rosters WHERE team_id = ? AND season = ?",
            [PADRES_TEAM_ID, season],
        ).fetchall()
    } & set(available_roster_ids(conn, season))
    hitters: list[Hitter] = []
    rank = 0
    for i, (pid, nm, xw, _) in enumerate(rows, start=1):
        if xw is None:
            raise ExportError(f"{pid} {season}: expected wOBA is missing")
        if i == 1 or float(xw) != hitters[-1].est_woba:
            rank = i
        last, _, first = str(nm).partition(", ")
        club = "padres" if pid in padres else "incoming" if pid in incoming else None
        hitters.append(
            Hitter(
                player_id=int(pid),
                name=f"{first} {last}".strip(),
                est_woba=float(xw),
                rank=rank,
                club=club,
            )
        )
    stamps = [r[3] for r in rows if r[3] is not None]
    if (lw := league_est_woba(conn, season)) is None:
        raise ExportError(f"no league expected wOBA for {season}")
    weighted, cohort = lw
    pads = [h for h in hitters if h.club == "padres"]
    rec = LeagueField(
        season=season,
        min_pa=MIN_PA,
        league_est_woba_pa_weighted=weighted,
        league_est_woba_min_pa=MIN_PA,
        league_est_woba_hitters=cohort,
        padres_in_field=len(pads),
        padres_above_league=sum(h.est_woba > weighted for h in pads),
        through=max(stamps).date() if stamps else None,
        sources=["Baseball Savant expected statistics", "MLB Stats API rosters"],
        coverage_window="Statcast, 2015 onward",
        hitters=hitters,
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"league-{season}.json").write_text(rec.model_dump_json(indent=1), "utf-8")
    return rec


if __name__ == "__main__":
    from padres_analytics.storage.db import connect

    if len(sys.argv) < 3:
        sys.exit("usage: python -m padres_analytics.export.league <dir> <season> [incoming ...]")
    with connect(None, read_only=True) as c:
        r = export_league(c, int(sys.argv[2]), Path(sys.argv[1]), tuple(map(int, sys.argv[3:])))
    print(f"{len(r.hitters)} hitters, {sum(h.club == 'padres' for h in r.hitters)} Padres")
