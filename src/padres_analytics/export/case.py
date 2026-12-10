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
SPLIT_SWINGS = 25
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


class Bin(_Strict):
    """Hitters whose next-season wOBA change fell in ``[lo, lo + BIN)``."""

    lo: float
    n: int


class BaLine(_Strict):
    """One season's stored batting average and expected batting average."""

    year: int
    ba: float
    est_ba: float


class OverCohort(_Strict):
    """Hitters whose wOBA sat as far over expected, and what the next season did."""

    hitters: int
    mean_change: float
    mean_xwoba_change: float
    fell: int
    fell_by_gap: int
    repeated: int
    bigger_gap: int
    bins: list[Bin]


class ContactWoba(_Strict):
    """Mean model-rated wOBA on balls in play, his two seasons and the league's season of."""

    before: float
    after: float
    league: float
    league_hitters: int


class SeasonLine(_Strict):
    """The season's slash line from the stored season totals; refused when he has two rows."""

    pa: int
    hr: int
    avg: float
    obp: float
    slg: float


class Rules(_Strict):
    """The cutoffs behind the cohorts, exported so the page prints them from the record."""

    gap: float
    min_pa: int
    min_swings: int
    split_swings: int
    high_feet: int
    first_year: int
    short_year: int


class RealCase(_Strict):
    """The allow-list for the was-it-real case record, for a hitter who beat his expected wOBA."""

    kind: Literal["real_case"] = "real_case"
    player_id: int
    name: str
    season: int
    through: date
    sources: list[str]
    coverage_window: str
    seasons: list[Season]
    contact: list[BaLine]
    rules: Rules
    line: SeasonLine
    whiff: Change
    fastball_whiff: Change
    high_whiff: Change
    contact_woba: ContactWoba
    over: OverCohort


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
        " WHERE 2020 NOT IN (a.year - 2, a.year - 1, a.year, a.year + 1)"
        " AND ROUND(xm2 - a.x, 3) >= ?)"
        " SELECT COUNT(*), SUM((x1 > x0)::INT), SUM((x1 <= x0)::INT),"
        " SUM((ROUND(x1 - xm2, 3) >= ?)::INT), SUM((x1 > x0 AND ROUND(x1 - xm2, 3) < ?)::INT),"
        " ROUND(AVG(x1 - x0), 4) FROM j",
        [MIN_PA, FALL, -BACK_WITHIN, -BACK_WITHIN],
    ).fetchone()
    g = conn.execute(
        "WITH e AS (SELECT player_id, year, woba, est_woba FROM statcast_batting_expected"
        " WHERE pa >= ?)"
        " SELECT COUNT(*), ROUND(AVG(b.woba - a.woba), 4) FROM e a JOIN e b"
        " ON a.player_id = b.player_id AND b.year = a.year + 1"
        " WHERE a.year NOT IN (2019, 2020) AND ROUND(a.est_woba - a.woba, 3) >= ?",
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


def export_real_case(
    conn: duckdb.DuckDBPyConnection, player_id: int, season: int, out_dir: Path
) -> RealCase:
    """Write ``real-<player_id>.json`` for a hitter whose ``season`` wOBA beat his expected wOBA.

    Raises:
        ExportError: If he did not run at least ``GAP`` over expected, or lacks pitch data.
    """
    lines = conn.execute(
        "SELECT player_name, year, pa, woba, est_woba, ROUND(est_woba - woba, 3), ba, est_ba"
        " FROM statcast_batting_expected WHERE player_id = ? AND year <= ? ORDER BY year",
        [player_id, season],
    ).fetchall()
    if not lines or lines[-1][1] != season:
        raise ExportError(f"no expected-stats row for {player_id} in {season}")
    gap = round(-lines[-1][5], 3)
    if gap < GAP:
        raise ExportError(f"{player_id}: {season} wOBA is not {GAP} over expected")
    j = (
        "WITH e AS (SELECT player_id, year, woba, est_woba FROM statcast_batting_expected"
        " WHERE pa >= ?),"
        " j AS (SELECT a.woba - a.est_woba AS g0, b.woba - a.woba AS dw,"
        " b.est_woba - a.est_woba AS dx, b.woba - b.est_woba AS g1 FROM e a JOIN e b"
        " ON a.player_id = b.player_id AND b.year = a.year + 1"
        " WHERE a.year NOT IN (2019, 2020) AND ROUND(a.woba - a.est_woba, 3) >= ?)"
    )
    c = conn.execute(
        j + " SELECT COUNT(*), ROUND(AVG(dw), 4), ROUND(AVG(dx), 4), SUM((ROUND(dw, 3) < 0)::INT),"
        " SUM((ROUND(dw, 3) <= -?)::INT), SUM((ROUND(g1, 3) >= ?)::INT),"
        " SUM((ROUND(g0, 3) > ?)::INT) FROM j",
        [MIN_PA, GAP, GAP, GAP, gap],
    ).fetchone()
    bins = conn.execute(
        j + " SELECT CAST(FLOOR(ROUND(dw * 1000, 0) / 20) AS INT) AS k, COUNT(*) FROM j"
        " GROUP BY 1 ORDER BY 1",
        [MIN_PA, GAP],
    ).fetchall()
    if c is None or not c[0]:
        raise ExportError(f"{player_id}: the over-expected cohort is empty")
    month_end = conn.execute(
        f"SELECT MAX(game_date) FROM {_PIT} WHERE batter_id = ? AND season = ?",
        [player_id, season],
    ).fetchone()
    if month_end is None or month_end[0] is None:
        raise ExportError(f"{player_id}: no pitch data in {season}")
    ln = conn.execute(
        "SELECT pa, hr, CAST(avg AS DOUBLE), CAST(obp AS DOUBLE), CAST(slg AS DOUBLE)"
        " FROM player_season_batting WHERE player_id = ? AND season = ?",
        [player_id, season],
    ).fetchall()
    if len(ln) != 1:
        raise ExportError(f"{player_id}: {len(ln)} season-total rows in {season}, expected one")
    cw = conn.execute(
        "SELECT ROUND(AVG(estimated_woba) FILTER (WHERE batter_id = ? AND season = ?), 3),"
        " ROUND(AVG(estimated_woba) FILTER (WHERE batter_id = ? AND season = ?), 3),"
        " ROUND(AVG(estimated_woba) FILTER (WHERE season = ?), 3),"
        " COUNT(DISTINCT batter_id) FILTER (WHERE season = ?)"
        " FROM statcast_batter_pitches WHERE game_type = 'R' AND description = 'hit_into_play'"
        " AND estimated_woba IS NOT NULL",
        [player_id, season - 1, player_id, season, season, season],
    ).fetchone()
    if cw is None or cw[0] is None or cw[1] is None:
        raise ExportError(f"{player_id}: no rated balls in play in both seasons")
    last, _, first = str(lines[0][0]).partition(", ")
    rec = RealCase(
        player_id=player_id,
        name=f"{first} {last}".strip(),
        season=season,
        through=month_end[0],
        sources=["Baseball Savant expected statistics", "Statcast pitch-level data"],
        coverage_window=f"Statcast, 2015 onward; pitch-level data {season - 1} and {season}",
        seasons=[
            Season(year=y, pa=pa, woba=w, est_woba=x, under=u) for _, y, pa, w, x, u, *_ in lines
        ],
        contact=[BaLine(year=r[1], ba=r[6], est_ba=r[7]) for r in lines],
        rules=Rules(
            gap=GAP,
            min_pa=MIN_PA,
            min_swings=MIN_SWINGS,
            split_swings=SPLIT_SWINGS,
            high_feet=3,
            first_year=2015,
            short_year=2020,
        ),
        line=SeasonLine(pa=ln[0][0], hr=ln[0][1], avg=ln[0][2], obp=ln[0][3], slg=ln[0][4]),
        whiff=_change(conn, player_id, season, "TRUE", f"SUM(sw::INT) >= {MIN_SWINGS}"),
        fastball_whiff=_change(
            conn, player_id, season, "pitch_type IN ('FF', 'SI')", f"SUM(sw::INT) >= {SPLIT_SWINGS}"
        ),
        high_whiff=_change(
            conn, player_id, season, "plate_z >= 3", f"SUM(sw::INT) >= {SPLIT_SWINGS}"
        ),
        contact_woba=ContactWoba(before=cw[0], after=cw[1], league=cw[2], league_hitters=cw[3]),
        over=OverCohort(
            hitters=c[0],
            mean_change=c[1],
            mean_xwoba_change=c[2],
            fell=c[3],
            fell_by_gap=c[4],
            repeated=c[5],
            bigger_gap=c[6],
            bins=[Bin(lo=round(k * 0.02, 2), n=n) for k, n in bins],
        ),
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"real-{player_id}.json").write_text(rec.model_dump_json(indent=1), encoding="utf-8")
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
