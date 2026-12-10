"""Bounce-back case record: the figures behind one hitter's long-form page.

Season results against expected, swing-and-miss against a two-season cohort, four-seam
misses by pitch height and by month, and what past hitters with the same expected-wOBA
fall did next. Every figure is a SQL output or a stored column. Run
``python -m padres_analytics.export.case <dir> <player_id> <season> [db_path]``.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict

from padres_analytics.export import Card, ExportError
from padres_analytics.export.ledger import MONTHS

if TYPE_CHECKING:
    import duckdb

MIN_SWINGS = 250
MIN_FOUR_SEAMERS = 150
MIN_PA = 400
FALL = 0.03
BACK_WITHIN = 0.015
GAP = 0.02
BANDS = ((3.0, "3 feet and up"), (2.0, "2 to 3 feet"), (None, "under 2 feet"))
_SWING = (
    "'swinging_strike','swinging_strike_blocked','foul','foul_tip','hit_into_play',"
    "'foul_bunt','missed_bunt','swinging_pitchout','bunt_foul_tip'"
)
_WHIFF = "'swinging_strike','swinging_strike_blocked','missed_bunt','swinging_pitchout'"
_PIT = (
    f"(SELECT *, description IN ({_SWING}) AS sw, description IN ({_WHIFF}) AS wh"
    " FROM statcast_batter_pitches WHERE game_type = 'R' AND plate_z IS NOT NULL)"
)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Season(_Strict):
    """One season's stored wOBA and expected wOBA; ``under`` is expected minus actual."""

    year: int
    pa: int
    woba: float
    est_woba: float
    under: float


class Change(_Strict):
    """A whiff-per-swing change against hitters with pitch data in both seasons."""

    before: float
    after: float
    cohort: int
    cohort_mean_change: float
    rose_more: int


class Count(_Strict):
    """Whiffs on swings, with the rate SQL rounded."""

    swings: int
    whiffs: int
    rate: float


class Band(_Strict):
    """Four-seam swings in one pitch-height band, the season before and the season of."""

    label: str
    before: Count
    after: Count


class MonthRate(_Strict):
    """One month of four-seam swings."""

    label: str
    swings: int
    rate: float


class Fallers(_Strict):
    """Hitters whose expected wOBA fell as far over two seasons, followed one more year."""

    hitters: int
    rose: int
    did_not_rise: int
    back: int
    rose_but_short: int
    mean_change: float


class GapCohort(_Strict):
    """Hitters whose wOBA sat as far under expected, and their next-season wOBA change."""

    hitters: int
    mean_woba_change: float


class BounceCase(_Strict):
    """The allow-list for the bounce-back case record."""

    kind: Literal["bounce_case"] = "bounce_case"
    player_id: int
    name: str
    season: int
    through: date
    sources: list[str]
    coverage_window: str
    seasons: list[Season]
    whiff: Change
    four_seam: Change
    bands: list[Band]
    months: list[MonthRate]
    fallers: Fallers
    gap_cohort: GapCohort
    card: Card | None = None


def _change(
    conn: duckdb.DuckDBPyConnection, player_id: int, season: int, where: str, having: str
) -> Change:
    row = conn.execute(
        f"WITH s AS (SELECT batter_id, season, SUM(wh::INT) / SUM(sw::INT) AS w FROM {_PIT}"
        f" WHERE {where} GROUP BY 1, 2 HAVING {having}),"
        " j AS (SELECT a.batter_id, a.w AS w0, b.w AS w1 FROM s a JOIN s b"
        " ON a.batter_id = b.batter_id AND a.season = ? AND b.season = ?),"
        " me AS (SELECT * FROM j WHERE batter_id = ?)"
        " SELECT ROUND((SELECT w0 FROM me), 3), ROUND((SELECT w1 FROM me), 3), COUNT(*),"
        " ROUND(AVG(w1 - w0), 4), SUM((w1 - w0 > (SELECT w1 - w0 FROM me))::INT) FROM j",
        [season - 1, season, player_id],
    ).fetchone()
    if row is None or row[0] is None:
        raise ExportError(f"{player_id}: not in the two-season cohort ({where})")
    return Change(
        before=row[0], after=row[1], cohort=row[2], cohort_mean_change=row[3], rose_more=row[4]
    )


def export_case(
    conn: duckdb.DuckDBPyConnection, player_id: int, season: int, out_dir: Path
) -> BounceCase:
    """Write ``case-<player_id>.json`` for one hitter and the season that went wrong.

    Raises:
        ExportError: If he lacks expected stats, or pitch data in either season.
    """
    lines = conn.execute(
        "SELECT player_name, year, pa, woba, est_woba, ROUND(est_woba - woba, 3)"
        " FROM statcast_batting_expected WHERE player_id = ? AND year <= ? ORDER BY year",
        [player_id, season],
    ).fetchall()
    if not lines or lines[-1][1] != season:
        raise ExportError(f"no expected-stats row for {player_id} in {season}")
    mine = f"{_PIT} WHERE batter_id = ? AND pitch_type = 'FF'"
    band_rows = conn.execute(
        "SELECT CASE WHEN plate_z >= 3 THEN 0 WHEN plate_z >= 2 THEN 1 ELSE 2 END AS band,"
        " season, SUM(sw::INT), SUM(wh::INT), ROUND(SUM(wh::INT) / SUM(sw::INT), 3)"
        f" FROM {mine} AND season IN (?, ?) GROUP BY 1, 2",
        [player_id, season - 1, season],
    ).fetchall()
    cells = {(b, s): Count(swings=n, whiffs=w, rate=r) for b, s, n, w, r in band_rows}
    if len(cells) != 2 * len(BANDS):
        raise ExportError(f"{player_id}: a height band has no four-seam swings")
    month_rows = conn.execute(
        "SELECT GREATEST(MONTH(game_date), 4) AS m, MIN(MONTH(game_date)), SUM(sw::INT),"
        f" ROUND(SUM(wh::INT) / SUM(sw::INT), 3), MAX(game_date) FROM {mine} AND season = ?"
        " GROUP BY 1 ORDER BY 1",
        [player_id, season],
    ).fetchall()
    f = conn.execute(
        "WITH e AS (SELECT player_id, year, est_woba AS x FROM statcast_batting_expected"
        " WHERE pa >= ?),"
        " j AS (SELECT a.x AS x0, p.x AS xm2, b.x AS x1 FROM e a"
        " JOIN e p ON p.player_id = a.player_id AND p.year = a.year - 2"
        " JOIN e b ON b.player_id = a.player_id AND b.year = a.year + 1"
        " WHERE 2020 NOT IN (a.year - 2, a.year - 1, a.year, a.year + 1) AND xm2 - a.x >= ?)"
        " SELECT COUNT(*), SUM((x1 > x0)::INT), SUM((x1 <= x0)::INT),"
        " SUM((x1 >= xm2 - ?)::INT), SUM((x1 > x0 AND x1 < xm2 - ?)::INT),"
        " ROUND(AVG(x1 - x0), 4) FROM j",
        [MIN_PA, FALL, BACK_WITHIN, BACK_WITHIN],
    ).fetchone()
    g = conn.execute(
        "WITH e AS (SELECT player_id, year, woba, est_woba FROM statcast_batting_expected"
        " WHERE pa >= ?)"
        " SELECT COUNT(*), ROUND(AVG(b.woba - a.woba), 4) FROM e a JOIN e b"
        " ON a.player_id = b.player_id AND b.year = a.year + 1"
        " WHERE a.year NOT IN (2019, 2020) AND a.est_woba - a.woba >= ?",
        [MIN_PA, GAP],
    ).fetchone()
    if not month_rows or f is None or g is None or not f[0] or not g[0]:
        raise ExportError(f"{player_id}: a cohort or his {season} four-seam months are empty")
    last, _, first = str(lines[0][0]).partition(", ")
    rec = BounceCase(
        player_id=player_id,
        name=f"{first} {last}".strip(),
        season=season,
        through=max(r[4] for r in month_rows),
        sources=["Baseball Savant expected statistics", "Statcast pitch-level data"],
        coverage_window=f"Statcast, 2015 onward; pitch-level data {season - 1} and {season}",
        seasons=[Season(year=y, pa=pa, woba=w, est_woba=x, under=u) for _, y, pa, w, x, u in lines],
        whiff=_change(conn, player_id, season, "TRUE", f"SUM(sw::INT) >= {MIN_SWINGS}"),
        four_seam=_change(
            conn, player_id, season, "pitch_type = 'FF'", f"COUNT(*) >= {MIN_FOUR_SEAMERS}"
        ),
        bands=[
            Band(label=label, before=cells[i, season - 1], after=cells[i, season])
            for i, (_, label) in enumerate(BANDS)
        ],
        months=[
            MonthRate(
                label="March and April" if m == 4 and first_m == 3 else MONTHS[m], swings=n, rate=r
            )
            for m, first_m, n, r, _ in month_rows
        ],
        fallers=Fallers(
            hitters=f[0],
            rose=f[1],
            did_not_rise=f[2],
            back=f[3],
            rose_but_short=f[4],
            mean_change=f[5],
        ),
        gap_cohort=GapCohort(hitters=g[0], mean_woba_change=g[1]),
    )
    if rec.fallers.rose != rec.fallers.back + rec.fallers.rose_but_short:
        raise ExportError(f"{player_id}: faller counts do not add up")
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"case-{player_id}.json").write_text(rec.model_dump_json(indent=1), encoding="utf-8")
    return rec


def export_case_card(
    rec: BounceCase,
    out_dir: Path,
    *,
    render_fn: Callable[[BounceCase, Path], Path] | None = None,
) -> BounceCase:
    """Render ``og/case-<player_id>.png`` and rewrite the record with its ``card``.

    The alt text passes the digit audit and scope guard first, and the render audits every
    string it draws against the record before it writes a PNG.

    Raises:
        ExportError: A gate failed or the card did not render.
    """
    from padres_analytics.render import og_card
    from padres_analytics.render.case_card import alt_text, facts_of, render_case_card

    alt = alt_text(rec)
    rel = f"og/case-{rec.player_id}.png"
    try:
        og_card.gate_alt(facts_of(rec), alt, f"this season {rec.season}")
        (render_fn or render_case_card)(rec, out_dir / rel)
    except (ValueError, RuntimeError) as exc:
        raise ExportError(f"case card refused: {exc}") from exc
    rec = rec.model_copy(update={"card": Card(file=rel, alt=alt)})
    (out_dir / f"case-{rec.player_id}.json").write_text(
        rec.model_dump_json(indent=1), encoding="utf-8"
    )
    return rec


if __name__ == "__main__":
    from padres_analytics.storage.db import connect

    if len(sys.argv) not in (4, 5):
        sys.exit("usage: python -m padres_analytics.export.case <dir> <player_id> <season> [db]")
    with connect(Path(sys.argv[4]) if len(sys.argv) == 5 else None, read_only=True) as c:
        r = export_case(c, int(sys.argv[2]), int(sys.argv[3]), Path(sys.argv[1]))
        r = export_case_card(r, Path(sys.argv[1]))
    print(f"{r.name}: {len(r.seasons)} seasons, {r.fallers.hitters} fallers, whiff {r.whiff}")
