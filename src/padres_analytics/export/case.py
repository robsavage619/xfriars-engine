"""Bounce-back case record: the figures behind one hitter's long-form page.

Season results against expected, swing-and-miss against a two-season cohort, four-seam
misses by pitch height and by month, and what past hitters with the same expected-wOBA
fall did next. Every figure is a SQL output or a stored column. Run
``python -m padres_analytics.export.case <dir> <player_id> <season> [db_path]``.
"""

from __future__ import annotations

import statistics
import sys
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict

from padres_analytics.detect.park import compute_park_factors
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
MIN_NEXT_PA = 100
EARLY_LAST = 2018
RECENT_FIRST = 2021
MIN_BALLS = 300
MIN_DROP = 15
PADRES = 135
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
    near_prior: bool


class Fallers(_Strict):
    """Hitters whose expected wOBA fell as far over two seasons, followed one more year."""

    hitters: int
    rose: int
    did_not_rise: int
    back: int
    rose_but_short: int
    mean_change: float


class FallerLenient(_Strict):
    """The faller cohort when the next year needs only ``MIN_NEXT_PA`` plate appearances."""

    hitters: int
    back: int
    mean_change: float


class LikeHim(_Strict):
    """Hitters who were both under expected in a season and had an expected-wOBA fall."""

    hitters: int
    mean_woba_change: float
    lenient_hitters: int
    lenient_mean_woba_change: float


class GapCohort(_Strict):
    """Hitters whose wOBA sat as far under expected, and their next-season wOBA change."""

    hitters: int
    mean_woba_change: float
    mean_xwoba_change: float
    lenient_hitters: int
    lenient_mean_woba_change: float


class BaLine(_Strict):
    """One season's stored batting average and expected batting average."""

    year: int
    ba: float
    est_ba: float


class SeasonLine(_Strict):
    """The season's slash line from the stored season totals; refused when he has two rows."""

    pa: int
    hr: int
    avg: float
    obp: float
    slg: float
    ops: float


class Profile(_Strict):
    """One season's strikeout rate, steals, speed and quality of contact, from stored tables."""

    year: int
    so_rate: float
    sb: int
    sprint: float | None
    sprint_pct: float | None
    squared_up_pct: float | None
    whiff_pct: float | None
    ev: float | None
    brl_percent: float | None


class ContactRank(_Strict):
    """Mean model-rated wOBA on balls in play, against the median of hitters with enough."""

    value: float
    median: float
    hitters: int
    min_balls: int


class Popups(_Strict):
    """Popups as a share of his batted balls, against hitters from the same side of the plate."""

    balls: int
    share: float
    league_share: float
    stand: str


class WhiffDrop(_Strict):
    """Hitters whose whiff percentile fell a long way in one year, and the year after."""

    min_drop: int
    hitters: int
    improved: int
    median_change: float
    median_improved: float


class Club(_Strict):
    """Whiff-per-swing change for one club's returning hitters against everyone else."""

    club_hitters: int
    club_change: float
    other_hitters: int
    other_change: float
    spread: float


class Park(_Strict):
    """Shrunk one-season run factors for his old park and his new one, plus his own split."""

    old_factor: float
    new_factor: float
    home_xwoba: float
    road_xwoba: float


class ZoneTop(_Strict):
    """League mean top edge of the strike zone in feet, the season before and the season of."""

    before: float
    after: float


class BatSpeed(_Strict):
    """His mean tracked bat speed in mph on swings, the season before and the season of."""

    before: float
    after: float


class CaseRules(_Strict):
    """The cutoffs behind the cohorts, exported so the page prints them from the record."""

    gap: float
    fall: float
    back_within: float
    min_pa: int
    min_swings: int
    min_next_pa: int
    min_four_seamers: int
    first_year: int
    short_year: int


class BounceCase(_Strict):
    """The allow-list for the bounce-back case record."""

    kind: Literal["bounce_case"] = "bounce_case"
    player_id: int
    name: str
    season: int
    through: date
    """The last regular-season pitch he saw, of any kind."""
    sources: list[str]
    coverage_window: str
    seasons: list[Season]
    rules: CaseRules
    peak_year: int
    line: SeasonLine
    contact: list[BaLine]
    profiles: list[Profile]
    contact_rank: ContactRank
    popups: Popups
    whiff_drop: WhiffDrop
    club: Club
    park: Park
    zone_top: ZoneTop
    bat_speed: BatSpeed
    tracked_before: int
    league_woba: float
    trade_date: date
    whiff: Change
    four_seam: Change
    bands: list[Band]
    months: list[MonthRate]
    fallers: Fallers
    fallers_lenient: FallerLenient
    like_him: LikeHim
    gap_cohort: GapCohort
    card: Card | None = None


class Bin(_Strict):
    """Hitters whose next-season wOBA change fell in ``[lo, lo + BIN)``."""

    lo: float
    n: int


class Career(_Strict):
    """His plate-appearance-weighted wOBA minus expected wOBA over the seasons before this one."""

    gap: float
    seasons: int
    pa: int
    best_gap: float
    seasons_over: int


class Era(_Strict):
    """The over-expected cohort restricted to one stretch of base years."""

    hitters: int
    fell: int
    mean_change: float
    gap_before: float
    gap_after: float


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
    lenient_hitters: int
    lenient_mean_change: float
    base_hitters: int
    base_fell: int
    base_repeated: int
    gap_before: float
    gap_after: float
    early: Era
    recent: Era


class ContactWoba(_Strict):
    """Mean model-rated wOBA on balls in play, his two seasons and the league's season of."""

    before: float
    after: float
    league: float
    league_hitters: int


class Rules(_Strict):
    """The cutoffs behind the cohorts, exported so the page prints them from the record."""

    gap: float
    min_pa: int
    min_swings: int
    min_next_pa: int
    split_swings: int
    high_feet: int
    first_year: int
    short_year: int
    early_last: int
    recent_first: int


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
    high_zone_whiff: Change
    career: Career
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


def _bounce_extras(
    conn: duckdb.DuckDBPyConnection, pid: int, season: int, lines: list[tuple]
) -> dict[str, Any]:
    """Everything the case page prints that is not a pitch-level count, from stored tables."""
    sw = f"SUM(sw::INT) >= {MIN_SWINGS}"
    mine = conn.execute(
        "SELECT team_id, pa, hr, CAST(avg AS DOUBLE), CAST(obp AS DOUBLE), CAST(slg AS DOUBLE),"
        " CAST(ops AS DOUBLE) FROM player_season_batting WHERE player_id = ? AND season = ?",
        [pid, season],
    ).fetchall()
    if len(mine) != 1:
        raise ExportError(f"{pid}: {len(mine)} season-total rows in {season}, expected one")
    team, pa, hr, avg, obp, slg, ops = mine[0]
    prof = conn.execute(
        "SELECT b.season, SUM(b.so) * 1.0 / SUM(b.pa), SUM(b.sb), ANY_VALUE(s.sprint_speed),"
        " ANY_VALUE(r.sprint_speed), ANY_VALUE(r.squared_up_rate), ANY_VALUE(r.whiff_percent),"
        " ANY_VALUE(e.avg_hit_speed), ANY_VALUE(e.brl_percent) FROM player_season_batting b"
        " LEFT JOIN statcast_sprint_speed s ON s.player_id = b.player_id AND s.year = b.season"
        " LEFT JOIN statcast_batter_percentile_ranks r"
        " ON r.player_id = b.player_id AND r.year = b.season"
        " LEFT JOIN statcast_batter_exitvelo_barrels e"
        " ON e.player_id = b.player_id AND e.year = b.season"
        " WHERE b.player_id = ? AND b.season BETWEEN ? AND ? GROUP BY b.season ORDER BY b.season",
        [pid, season - 3, season],
    ).fetchall()
    rank = conn.execute(
        "WITH t AS (SELECT player_id, AVG(estimated_woba) AS v FROM statcast_batted_balls"
        " WHERE season = ? AND game_type = 'R' AND estimated_woba IS NOT NULL"
        " GROUP BY 1 HAVING COUNT(*) >= ?)"
        " SELECT ROUND((SELECT v FROM t WHERE player_id = ?), 3), ROUND(MEDIAN(v), 3), COUNT(*)"
        " FROM t",
        [season, MIN_BALLS, pid],
    ).fetchone()
    if rank is None or rank[0] is None:
        raise ExportError(f"{pid}: fewer than {MIN_BALLS} rated batted balls in {season}")
    side = conn.execute(
        "SELECT stand, COUNT(*) AS n FROM statcast_batted_balls WHERE player_id = ?"
        " AND season = ? AND game_type = 'R' GROUP BY 1 ORDER BY n DESC, stand LIMIT 1",
        [pid, season],
    ).fetchone()
    if side is None:
        raise ExportError(f"{pid}: no batted balls in {season}")
    pop = conn.execute(
        "SELECT COUNT(*) FILTER (WHERE player_id = ?),"
        " ROUND(AVG((bb_type = 'popup')::INT) FILTER (WHERE player_id = ?), 3),"
        " ROUND(AVG((bb_type = 'popup')::INT), 3) FROM statcast_batted_balls"
        " WHERE season = ? AND game_type = 'R' AND stand = ?",
        [pid, pid, season, side[0]],
    ).fetchone()
    drops = conn.execute(
        "SELECT a.whiff_percent - p.whiff_percent, b.whiff_percent - a.whiff_percent"
        " FROM statcast_batter_percentile_ranks p"
        " JOIN statcast_batter_percentile_ranks a"
        " ON a.player_id = p.player_id AND a.year = p.year + 1"
        " JOIN statcast_batter_percentile_ranks b"
        " ON b.player_id = p.player_id AND b.year = p.year + 2"
        " WHERE p.year >= 2015 AND 2020 NOT IN (p.year, p.year + 1, p.year + 2)"
        " AND p.whiff_percent IS NOT NULL AND a.whiff_percent IS NOT NULL"
        " AND b.whiff_percent IS NOT NULL AND p.whiff_percent - a.whiff_percent >= ?"
        " AND p.player_id <> ?",
        [MIN_DROP, pid],
    ).fetchall()
    gains = [r[1] for r in drops]
    up = [g for g in gains if g > 0]
    if not up:
        raise ExportError("no hitter's whiff percentile improved after a drop; cohort is empty")
    club = conn.execute(
        f"WITH s AS (SELECT batter_id, season, SUM(wh::INT) / SUM(sw::INT) AS w FROM {_PIT}"
        f" GROUP BY 1, 2 HAVING {sw}),"
        " j AS (SELECT a.batter_id, b.w - a.w AS d FROM s a JOIN s b"
        " ON a.batter_id = b.batter_id AND a.season = ? AND b.season = ?),"
        " t AS (SELECT player_id FROM player_season_batting WHERE season = ? AND team_id = ?"
        " INTERSECT SELECT player_id FROM player_season_batting WHERE season = ? AND team_id = ?)"
        " SELECT COUNT(*) FILTER (WHERE batter_id IN (SELECT player_id FROM t)),"
        " ROUND(AVG(d) FILTER (WHERE batter_id IN (SELECT player_id FROM t)), 4),"
        " COUNT(*) FILTER (WHERE batter_id NOT IN (SELECT player_id FROM t)),"
        " ROUND(AVG(d) FILTER (WHERE batter_id NOT IN (SELECT player_id FROM t)), 4),"
        " ROUND(STDDEV_SAMP(d), 4) FROM j",
        [season - 1, season, season - 1, PADRES, season, PADRES],
    ).fetchone()
    factors = compute_park_factors(conn, season)
    if team not in factors or PADRES not in factors:
        raise ExportError(f"{pid}: no park factor for team {team} or {PADRES} in {season}")
    split = dict(
        conn.execute(
            "SELECT CASE WHEN gs.home_team_id = ? THEN 'home' ELSE 'road' END,"
            " ROUND(AVG(b.estimated_woba), 3) FROM statcast_batted_balls b"
            " JOIN game_schedule gs USING (game_pk) WHERE b.player_id = ? AND b.season = ?"
            " AND b.game_type = 'R' GROUP BY 1",
            [team, pid, season],
        ).fetchall()
    )
    zone = dict(
        conn.execute(
            "SELECT season, ROUND(AVG(sz_top), 2) FROM statcast_batter_pitches"
            " WHERE season IN (?, ?) AND game_type = 'R' AND batter_id IN"
            " (SELECT batter_id FROM statcast_batter_pitches WHERE season = ?) GROUP BY 1",
            [season - 1, season, season - 1],
        ).fetchall()
    )
    speed = dict(
        conn.execute(
            "SELECT season, ROUND(AVG(bat_speed), 1) FROM statcast_batter_pitches"
            " WHERE batter_id = ? AND season IN (?, ?) AND game_type = 'R'"
            " AND bat_speed IS NOT NULL GROUP BY 1",
            [pid, season - 1, season],
        ).fetchall()
    )
    tracked = conn.execute(
        f"SELECT COUNT(DISTINCT batter_id) FROM {_PIT} WHERE season = ?", [season - 1]
    ).fetchone()
    if not (
        club
        and club[0]
        and pop
        and pop[1] is not None
        and len(zone) == 2
        and len(split) == 2
        and len(speed) == 2
        and tracked
    ):
        raise ExportError(f"{pid}: a supporting comparison is empty")
    league = conn.execute(
        "SELECT ROUND(SUM(woba * pa) / SUM(pa), 3) FROM statcast_batting_expected WHERE year = ?",
        [season],
    ).fetchone()
    trade = conn.execute(
        "SELECT MAX(transaction_date) FROM mlb_transactions"
        " WHERE type_code = 'TR' AND list_contains(player_ids, ?)",
        [pid],
    ).fetchone()
    if league is None or league[0] is None or trade is None or trade[0] is None:
        raise ExportError(f"{pid}: no league wOBA for {season} or no trade on record")
    eligible = [r for r in lines if r[2] >= MIN_PA]
    peak = max(eligible, key=lambda r: (r[4], -r[1]))[1]
    return {
        "rules": CaseRules(
            gap=GAP,
            fall=FALL,
            back_within=BACK_WITHIN,
            min_pa=MIN_PA,
            min_swings=MIN_SWINGS,
            min_next_pa=MIN_NEXT_PA,
            min_four_seamers=MIN_FOUR_SEAMERS,
            first_year=2015,
            short_year=2020,
        ),
        "league_woba": league[0],
        "trade_date": trade[0],
        "peak_year": peak,
        "line": SeasonLine(pa=pa, hr=hr, avg=avg, obp=obp, slg=slg, ops=ops),
        "contact": [BaLine(year=r[1], ba=r[6], est_ba=r[7]) for r in lines],
        "profiles": [
            Profile(
                year=r[0],
                so_rate=round(r[1], 3),
                sb=r[2],
                sprint=r[3],
                sprint_pct=r[4],
                squared_up_pct=r[5],
                whiff_pct=r[6],
                ev=r[7],
                brl_percent=r[8],
            )
            for r in prof
        ],
        "contact_rank": ContactRank(
            value=rank[0], median=rank[1], hitters=rank[2], min_balls=MIN_BALLS
        ),
        "popups": Popups(balls=pop[0], share=pop[1], league_share=pop[2], stand=side[0]),
        "whiff_drop": WhiffDrop(
            min_drop=MIN_DROP,
            hitters=len(gains),
            improved=len(up),
            median_change=statistics.median(gains),
            median_improved=statistics.median(up),
        ),
        "club": Club(
            club_hitters=club[0],
            club_change=club[1],
            other_hitters=club[2],
            other_change=club[3],
            spread=club[4],
        ),
        "park": Park(
            old_factor=round(factors[team].factor, 3),
            new_factor=round(factors[PADRES].factor, 3),
            home_xwoba=split["home"],
            road_xwoba=split["road"],
        ),
        "zone_top": ZoneTop(before=zone[season - 1], after=zone[season]),
        "bat_speed": BatSpeed(before=speed[season - 1], after=speed[season]),
        "tracked_before": tracked[0],
    }


def export_case(
    conn: duckdb.DuckDBPyConnection, player_id: int, season: int, out_dir: Path
) -> BounceCase:
    """Write ``case-<player_id>.json`` for one hitter and the season that went wrong.

    Raises:
        ExportError: If he lacks expected stats, or pitch data in either season.
    """
    lines = conn.execute(
        "SELECT player_name, year, pa, woba, est_woba, ROUND(est_woba - woba, 3), ba, est_ba"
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
        " SELECT COUNT(*), ROUND(AVG(b.woba - a.woba), 4),"
        " ROUND(AVG(b.est_woba - a.est_woba), 4) FROM e a JOIN e b"
        " ON a.player_id = b.player_id AND b.year = a.year + 1"
        " WHERE a.year NOT IN (2019, 2020) AND ROUND(a.est_woba - a.woba, 3) >= ?",
        [MIN_PA, GAP],
    ).fetchone()
    if not month_rows or f is None or g is None or not f[0] or not g[0]:
        raise ExportError(f"{player_id}: a cohort or his {season} four-seam months are empty")
    gl = _lenient(conn, "a.est_woba - a.woba", "b.woba - a.woba")
    fl_len, like_him = _faller_sets(conn)
    last, _, first = str(lines[0][0]).partition(", ")
    four = _change(conn, player_id, season, "pitch_type = 'FF'", f"COUNT(*) >= {MIN_FOUR_SEAMERS}")
    extra = _bounce_extras(conn, player_id, season, lines)
    end = conn.execute(
        f"SELECT MAX(game_date) FROM {_PIT} WHERE batter_id = ? AND season = ?", [player_id, season]
    ).fetchone()
    if end is None or end[0] is None:
        raise ExportError(f"{player_id}: no pitch data in {season}")
    through = end[0]
    rec = BounceCase(
        player_id=player_id,
        name=f"{first} {last}".strip(),
        season=season,
        through=through,
        sources=["Baseball Savant expected statistics", "Statcast pitch-level data"],
        coverage_window=f"Statcast, 2015 onward; pitch-level data {season - 1} and {season}",
        seasons=[Season(year=r[1], pa=r[2], woba=r[3], est_woba=r[4], under=r[5]) for r in lines],
        whiff=_change(conn, player_id, season, "TRUE", f"SUM(sw::INT) >= {MIN_SWINGS}"),
        four_seam=four,
        bands=[
            Band(label=label, before=cells[i, season - 1], after=cells[i, season])
            for i, (_, label) in enumerate(BANDS)
        ],
        months=[
            MonthRate(
                label="March and April" if m == 4 and first_m == 3 else MONTHS[m],
                swings=n,
                rate=r,
                near_prior=abs(r - four.before) < abs(r - four.after),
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
        fallers_lenient=fl_len,
        like_him=like_him,
        gap_cohort=GapCohort(
            hitters=g[0],
            mean_woba_change=g[1],
            mean_xwoba_change=g[2],
            lenient_hitters=gl[0],
            lenient_mean_woba_change=gl[1],
        ),
        **extra,
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"case-{player_id}.json").write_text(rec.model_dump_json(indent=1), encoding="utf-8")
    return rec


def _lenient(conn: duckdb.DuckDBPyConnection, gap_sql: str, change_sql: str) -> tuple[int, float]:
    """Cohort size and mean wOBA change when the next year needs only ``MIN_NEXT_PA`` PA."""
    row = conn.execute(
        "WITH a AS (SELECT player_id, year, woba, est_woba FROM statcast_batting_expected"
        " WHERE pa >= ?), b AS (SELECT player_id, year, woba FROM statcast_batting_expected"
        " WHERE pa >= ?)"
        f" SELECT COUNT(*), ROUND(AVG({change_sql}), 4) FROM a JOIN b"
        " ON a.player_id = b.player_id AND b.year = a.year + 1"
        f" WHERE a.year NOT IN (2019, 2020) AND ROUND({gap_sql}, 3) >= ?",
        [MIN_PA, MIN_NEXT_PA, GAP],
    ).fetchone()
    if row is None or not row[0]:
        raise ExportError("the lenient cohort is empty")
    return row[0], row[1]


def _faller_sets(
    conn: duckdb.DuckDBPyConnection,
) -> tuple[FallerLenient, LikeHim]:
    """Fallers and the like-him cohort counting any hitter with ``MIN_NEXT_PA`` next year."""

    def run(min_next: int, extra: str, cols: str) -> tuple:
        row = conn.execute(
            "WITH a AS (SELECT player_id, year, woba, est_woba FROM statcast_batting_expected"
            " WHERE pa >= ?), b AS (SELECT player_id, year, woba, est_woba"
            " FROM statcast_batting_expected WHERE pa >= ?)"
            f" SELECT COUNT(*), {cols} FROM a JOIN a p ON p.player_id = a.player_id"
            " AND p.year = a.year - 2 JOIN b ON b.player_id = a.player_id AND b.year = a.year + 1"
            " WHERE 2020 NOT IN (a.year - 2, a.year - 1, a.year, a.year + 1)"
            f" AND ROUND(p.est_woba - a.est_woba, 3) >= ?{extra}",
            [MIN_PA, min_next, FALL],
        ).fetchone()
        if row is None or not row[0]:
            raise ExportError("a lenient faller cohort is empty")
        return row

    fl = run(
        MIN_NEXT_PA,
        "",
        f"SUM((ROUND(b.est_woba - p.est_woba, 3) >= {-BACK_WITHIN})::INT),"
        " ROUND(AVG(b.est_woba - a.est_woba), 4)",
    )
    gap = f" AND ROUND(a.est_woba - a.woba, 3) >= {GAP}"
    lh = run(MIN_PA, gap, "ROUND(AVG(b.woba - a.woba), 4)")
    ll = run(MIN_NEXT_PA, gap, "ROUND(AVG(b.woba - a.woba), 4)")
    return (
        FallerLenient(hitters=fl[0], back=fl[1], mean_change=fl[2]),
        LikeHim(
            hitters=lh[0],
            mean_woba_change=lh[1],
            lenient_hitters=ll[0],
            lenient_mean_woba_change=ll[1],
        ),
    )


def _over_extras(conn: duckdb.DuckDBPyConnection) -> dict[str, Any]:
    """Survivor, base-rate and era figures for the over-expected cohort."""
    n, mean = _lenient(conn, "a.woba - a.est_woba", "b.woba - a.woba")
    base = conn.execute(
        "WITH e AS (SELECT player_id, year, woba, est_woba FROM statcast_batting_expected"
        " WHERE pa >= ?) SELECT COUNT(*), SUM((ROUND(b.woba - a.woba, 3) < 0)::INT),"
        f" SUM((ROUND(b.woba - b.est_woba, 3) >= {GAP})::INT) FROM e a JOIN e b"
        " ON a.player_id = b.player_id AND b.year = a.year + 1"
        " WHERE a.year NOT IN (2019, 2020)",
        [MIN_PA],
    ).fetchone()
    if base is None or not base[0]:
        raise ExportError("no base-rate pairs")
    gaps = conn.execute(
        "WITH e AS (SELECT player_id, year, woba, est_woba FROM statcast_batting_expected"
        " WHERE pa >= ?) SELECT ROUND(AVG(a.woba - a.est_woba), 3),"
        " ROUND(AVG(b.woba - b.est_woba), 3) FROM e a JOIN e b"
        " ON a.player_id = b.player_id AND b.year = a.year + 1"
        " WHERE a.year NOT IN (2019, 2020) AND ROUND(a.woba - a.est_woba, 3) >= ?",
        [MIN_PA, GAP],
    ).fetchone()
    if gaps is None or gaps[0] is None:
        raise ExportError("no over-expected pairs for the gap means")
    eras = []
    for cond in (f"a.year <= {EARLY_LAST}", f"a.year >= {RECENT_FIRST}"):
        r = conn.execute(
            "WITH e AS (SELECT player_id, year, woba, est_woba FROM statcast_batting_expected"
            " WHERE pa >= ?) SELECT COUNT(*),"
            " COALESCE(SUM((ROUND(b.woba - a.woba, 3) < 0)::INT), 0),"
            " COALESCE(ROUND(AVG(b.woba - a.woba), 4), 0.0),"
            " COALESCE(ROUND(AVG(a.woba - a.est_woba), 3), 0.0),"
            " COALESCE(ROUND(AVG(b.woba - b.est_woba), 3), 0.0) FROM e a JOIN e b"
            " ON a.player_id = b.player_id AND b.year = a.year + 1"
            f" WHERE {cond} AND a.year NOT IN (2019, 2020)"
            " AND ROUND(a.woba - a.est_woba, 3) >= ?",
            [MIN_PA, GAP],
        ).fetchone()
        if r is None:
            raise ExportError(f"no over-expected pairs for {cond}")
        eras.append(Era(hitters=r[0], fell=r[1], mean_change=r[2], gap_before=r[3], gap_after=r[4]))
    return {
        "lenient_hitters": n,
        "lenient_mean_change": mean,
        "base_hitters": base[0],
        "base_fell": base[1],
        "base_repeated": base[2],
        "gap_before": gaps[0],
        "gap_after": gaps[1],
        "early": eras[0],
        "recent": eras[1],
    }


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
        "SELECT pa, hr, CAST(avg AS DOUBLE), CAST(obp AS DOUBLE), CAST(slg AS DOUBLE),"
        " CAST(ops AS DOUBLE)"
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
    cr = conn.execute(
        "SELECT ROUND(SUM((woba - est_woba) * pa) / SUM(pa), 3), COUNT(*), SUM(pa),"
        " MAX(ROUND(woba - est_woba, 3)), SUM((woba > est_woba)::INT)"
        " FROM statcast_batting_expected WHERE player_id = ? AND year < ? AND pa IS NOT NULL",
        [player_id, season],
    ).fetchone()
    if cr is None or cr[0] is None:
        raise ExportError(f"{player_id}: no seasons before {season} for the career gap")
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
            min_next_pa=MIN_NEXT_PA,
            split_swings=SPLIT_SWINGS,
            high_feet=3,
            first_year=2015,
            short_year=2020,
            early_last=EARLY_LAST,
            recent_first=RECENT_FIRST,
        ),
        line=SeasonLine(
            pa=ln[0][0], hr=ln[0][1], avg=ln[0][2], obp=ln[0][3], slg=ln[0][4], ops=ln[0][5]
        ),
        whiff=_change(conn, player_id, season, "TRUE", f"SUM(sw::INT) >= {MIN_SWINGS}"),
        fastball_whiff=_change(
            conn, player_id, season, "pitch_type IN ('FF', 'SI')", f"SUM(sw::INT) >= {SPLIT_SWINGS}"
        ),
        high_whiff=_change(
            conn, player_id, season, "plate_z >= 3", f"SUM(sw::INT) >= {SPLIT_SWINGS}"
        ),
        high_zone_whiff=_change(
            conn, player_id, season, "plate_z > sz_top", f"SUM(sw::INT) >= {SPLIT_SWINGS}"
        ),
        career=Career(gap=cr[0], seasons=cr[1], pa=cr[2], best_gap=cr[3], seasons_over=cr[4]),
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
            **_over_extras(conn),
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
