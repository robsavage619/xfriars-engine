"""Season-by-season line for one hitter: results against expected, as Savant stores them.

Every figure is a stored column of ``statcast_batting_expected`` (batting average, expected
batting average, wOBA, expected wOBA, PA) or ``statcast_batter_percentile_ranks`` (whiff
percentile); nothing is computed beyond a down-each-year check and a list of seasons with
no whiff figure. Run
``python -m padres_analytics.export.seasons <dir> <player_id> [db_path]``.
"""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict

from padres_analytics.export import ExportError

if TYPE_CHECKING:
    import duckdb

FIRST_YEAR = 2015


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SeasonLine(_Strict):
    """One season's stored results and expectation."""

    year: int
    pa: int
    ba: float
    est_ba: float
    woba: float
    est_woba: float
    whiff_percentile: int | None


class Move(_Strict):
    """The latest stored transaction naming him, as MLB's feed words it."""

    date: date
    text: str


class SeasonTimeline(_Strict):
    """The allow-list for the season timeline record."""

    kind: Literal["season_timeline"] = "season_timeline"
    player_id: int
    name: str
    through: date | None
    sources: list[str]
    coverage_window: str
    latest_move: Move | None
    est_ba_fell_last_three: bool
    no_whiff_years: list[int]
    seasons: list[SeasonLine]


def _fell_each_year(last_three: list[SeasonLine]) -> bool:
    """True when expected batting average is lower every season across three straight years."""
    ys = [s.year for s in last_three]
    xs = [s.est_ba for s in last_three]
    return len(xs) == 3 and ys[2] - ys[0] == 2 and xs[0] > xs[1] > xs[2]


def export_seasons(
    conn: duckdb.DuckDBPyConnection, player_id: int, out_dir: Path
) -> SeasonTimeline:
    """Write ``seasons-<player_id>.json`` with every Statcast-era season on file.

    Raises:
        ExportError: If he has no stored expected-stats rows, or a row has a missing figure.
    """
    rows = conn.execute(
        "SELECT e.player_name, e.year, e.pa, e.ba, e.est_ba, e.woba, e.est_woba,"
        " r.whiff_percent, e.ingested_at FROM statcast_batting_expected e"
        " LEFT JOIN statcast_batter_percentile_ranks r"
        " ON r.player_id = e.player_id AND r.year = e.year"
        " WHERE e.player_id = ? AND e.year >= ? ORDER BY e.year",
        [player_id, FIRST_YEAR],
    ).fetchall()
    if not rows:
        raise ExportError(f"no expected-stats rows for {player_id}")
    seasons: list[SeasonLine] = []
    for _, year, pa, ba, xba, woba, xwoba, whiff, _ in rows:
        if None in (pa, ba, xba, woba, xwoba):
            raise ExportError(f"{player_id} {year}: a stored figure is missing")
        if whiff is not None and float(whiff) != int(whiff):
            raise ExportError(f"{player_id} {year}: whiff percentile {whiff} is not whole")
        seasons.append(
            SeasonLine(
                year=int(year),
                pa=int(pa),
                ba=float(ba),
                est_ba=float(xba),
                woba=float(woba),
                est_woba=float(xwoba),
                whiff_percentile=None if whiff is None else int(whiff),
            )
        )
    mv = conn.execute(
        "SELECT transaction_date, description FROM mlb_transactions"
        " WHERE list_contains(player_ids, ?) ORDER BY transaction_date DESC LIMIT 1",
        [player_id],
    ).fetchone()
    stamps = [r[8] for r in rows if r[8] is not None]
    last, _, first = str(rows[0][0]).partition(", ")
    rec = SeasonTimeline(
        player_id=player_id,
        name=f"{first} {last}".strip(),
        through=max(stamps).date() if stamps else None,
        sources=["Baseball Savant expected statistics and percentile ranks"],
        coverage_window="Statcast, 2015 onward",
        latest_move=None if mv is None else Move(date=mv[0], text=str(mv[1])),
        est_ba_fell_last_three=_fell_each_year(seasons[-3:]),
        no_whiff_years=[s.year for s in seasons if s.whiff_percentile is None],
        seasons=seasons,
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"seasons-{player_id}.json").write_text(rec.model_dump_json(indent=1), "utf-8")
    return rec


if __name__ == "__main__":
    from padres_analytics.storage.db import connect

    if len(sys.argv) not in (3, 4):
        sys.exit("usage: python -m padres_analytics.export.seasons <dir> <player_id> [db]")
    with connect(Path(sys.argv[3]) if len(sys.argv) == 4 else None, read_only=True) as c:
        r = export_seasons(c, int(sys.argv[2]), Path(sys.argv[1]))
    print(f"{r.name}: {len(r.seasons)} seasons")
