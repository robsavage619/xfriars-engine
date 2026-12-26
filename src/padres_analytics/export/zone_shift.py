"""The strike-zone record: how much of a chase-rate rise is the zone being redrawn.

The split depends on which season is redrawn, so the record holds both orders and the story
prints the range between them. What is left over is not "the hitters": it also holds where
pitchers threw, how pitch height was recorded, and chance.
"""

from __future__ import annotations

import math
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import Field

from padres_analytics.export import ExportError, _Strict
from padres_analytics.study.strike_zone import BALL, HALF_WIDTH, MIN_LOCATED

if TYPE_CHECKING:
    import duckdb

MIN_OUTSIDE = 200
MIN_HITTERS = 30
REGULAR = 1800  # pitches seen in the season, to compare these hitters with other regulars


class Zone(_Strict):
    """Average height of the zone, in feet above the plate."""

    top: float
    bottom: float


class Moved(_Strict):
    """Last season's pitches that change sides when the zone is redrawn."""

    pitches: int = Field(ge=0)
    swings: int = Field(ge=0)
    rate: float | None


class Step(_Strict):
    """Points of chase rate, with a 95% range over hitters."""

    points: float
    lo: float
    hi: float


class Split(_Strict):
    """The change divided between the zone and everything else, redrawing one season."""

    zone: Step
    left_over: Step


class Peers(_Strict):
    """This season's chase rate of regulars in this record and of the other regulars."""

    min_pitches: int
    here: float
    here_n: int
    others: float
    others_n: int


class ZoneShift(_Strict):
    """Everything the story may print."""

    kind: Literal["zone_shift"] = "zone_shift"
    record_id: str
    season: int
    prior: int
    through: date
    hitters: int
    min_outside: int
    zone_before: Zone
    zone_after: Zone
    top_drop_inches: float
    ball_inches: float
    filed_before: float
    redrawn_before: float
    after: float
    change: Step
    redraw_prior: Split
    redraw_season: Split
    top_strip: Moved
    all_to_balls: Moved
    all_to_strikes: Moved
    low_to_strikes: Moved
    peers: Peers
    source: str
    coverage: str


def _step(values: list[float]) -> Step:
    n = len(values)
    mean = sum(values) / n
    se = math.sqrt(sum((v - mean) ** 2 for v in values) / (n - 1) / n)
    return Step(points=round(mean, 1), lo=round(mean - 1.96 * se, 1), hi=round(mean + 1.96 * se, 1))


def _moved(rows: list[tuple], pitches: int, swings: int) -> Moved:
    n, s = sum(int(r[pitches]) for r in rows), sum(int(r[swings]) for r in rows)
    return Moved(pitches=n, swings=s, rate=round(100 * s / n, 1) if n else None)


def build_zone_shift(conn: duckdb.DuckDBPyConnection, season: int) -> ZoneShift:
    """Measure the zone's share of the change in chase rate from the season before.

    Raises:
        ExportError: When too few hitters have both seasons, or the top line did not fall.
    """
    from padres_analytics.detect.aggregates import _SWING
    from padres_analytics.detect.sql import regular_season_sql, resolve_table

    src = resolve_table(conn, "statcast_all_pitches")
    out = (
        f"abs(plate_x) > {HALF_WIDTH} OR plate_z > {{0}}_top + {BALL}"
        f" OR plate_z < {{0}}_bot - {BALL}"
    )
    to_balls, to_strikes = (
        "NOT now AND new_out AND NOT filed_out",
        "NOT now AND filed_out AND NOT new_out",
    )
    pitches = f"""p AS (SELECT batter::INT AS batter_id, game_date::DATE AS game_date,
              season = $season AS now, plate_x, plate_z,
              sz_top, sz_bot, ({_SWING})::INT AS swing,
              plate_x IS NOT NULL AND plate_z IS NOT NULL AND sz_top IS NOT NULL
                AND sz_bot IS NOT NULL AS located
            FROM {src} WHERE season IN ($season - 1, $season)
              AND {regular_season_sql(conn, src)})"""
    rows = conn.execute(
        f"""WITH {pitches},
        his AS (SELECT batter_id, avg(sz_top) FILTER (now) AS new_top,
              avg(sz_bot) FILTER (now) AS new_bot, avg(sz_top) FILTER (NOT now) AS old_top,
              avg(sz_bot) FILTER (NOT now) AS old_bot
            FROM p GROUP BY 1 HAVING coalesce(least(avg(located::INT) FILTER (now),
              avg(located::INT) FILTER (NOT now)), 0) >= {MIN_LOCATED}),
        c AS (SELECT p.*, new_top, new_bot, old_top, old_bot, ({out.format("sz")}) AS filed_out,
              ({out.format("new")}) AS new_out, ({out.format("old")}) AS old_out
            FROM p JOIN his USING (batter_id) WHERE located)
        SELECT batter_id,
          100 * avg(swing) FILTER (NOT now AND filed_out),
          100 * avg(swing) FILTER (NOT now AND new_out),
          100 * avg(swing) FILTER (now AND new_out),
          100 * avg(swing) FILTER (NOT now AND old_out),
          100 * avg(swing) FILTER (now AND old_out),
          any_value(old_top), any_value(old_bot), any_value(new_top), any_value(new_bot),
          count(*) FILTER ({to_balls}),
          coalesce(sum(swing) FILTER ({to_balls}), 0),
          count(*) FILTER ({to_balls} AND plate_z > new_top + {BALL}),
          coalesce(sum(swing) FILTER ({to_balls} AND plate_z > new_top + {BALL}), 0),
          count(*) FILTER ({to_strikes}),
          coalesce(sum(swing) FILTER ({to_strikes}), 0),
          count(*) FILTER (now), max(game_date) FILTER (now),
          count(*) FILTER ({to_strikes} AND plate_z < sz_bot - {BALL}),
          coalesce(sum(swing) FILTER ({to_strikes} AND plate_z < sz_bot - {BALL}), 0)
        FROM c GROUP BY 1
        HAVING count(*) FILTER (NOT now AND filed_out) >= $least
          AND count(*) FILTER (NOT now AND new_out) >= $least
          AND count(*) FILTER (now AND new_out) >= $least
        ORDER BY 1""",
        {"season": season, "least": MIN_OUTSIDE},
    ).fetchall()
    n = len(rows)
    if n < MIN_HITTERS:
        raise ExportError(f"only {n} hitters have both seasons; {MIN_HITTERS} are needed")
    if not sum(int(r[12]) for r in rows):
        raise ExportError("no pitch fell between the two top lines, so there is nothing to tell")
    inside = {int(r[0]) for r in rows}
    regulars = conn.execute(
        f"""WITH {pitches} SELECT batter_id, 100 * avg(swing) FILTER ({out.format("sz")}) FROM p
        WHERE now AND located GROUP BY 1 HAVING count(*) >= {REGULAR}""",
        {"season": season},
    ).fetchall()
    here = [float(v) for b, v in regulars if int(b) in inside]
    others = [float(v) for b, v in regulars if int(b) not in inside]
    if not here or not others:
        raise ExportError("these hitters cannot be compared with the season's other regulars")

    def mean(i: int) -> float:
        return sum(float(r[i]) for r in rows) / n

    change = [r[3] - r[1] for r in rows]
    rest_prior = [r[3] - r[2] for r in rows]
    rest_season = [r[5] - r[4] for r in rows]
    return ZoneShift(
        record_id=f"zone-shift-{season}",
        season=season,
        prior=season - 1,
        through=max(r[17] for r in rows),
        hitters=n,
        min_outside=MIN_OUTSIDE,
        zone_before=Zone(top=round(mean(6), 2), bottom=round(mean(7), 2)),
        zone_after=Zone(top=round(mean(8), 2), bottom=round(mean(9), 2)),
        top_drop_inches=round(12 * (mean(6) - mean(8)), 1),
        ball_inches=round(24 * BALL, 1),
        filed_before=round(mean(1), 1),
        redrawn_before=round(mean(2), 1),
        after=round(mean(3), 1),
        change=_step(change),
        redraw_prior=Split(
            zone=_step([c - v for c, v in zip(change, rest_prior, strict=True)]),
            left_over=_step(rest_prior),
        ),
        redraw_season=Split(
            zone=_step([c - v for c, v in zip(change, rest_season, strict=True)]),
            left_over=_step(rest_season),
        ),
        top_strip=_moved(rows, 12, 13),
        all_to_balls=_moved(rows, 10, 11),
        all_to_strikes=_moved(rows, 14, 15),
        low_to_strikes=_moved(rows, 18, 19),
        peers=Peers(
            min_pitches=REGULAR,
            here=round(sum(here) / len(here), 1),
            here_n=len(here),
            others=round(sum(others) / len(others), 1),
            others_n=len(others),
        ),
        source="Baseball Savant (Statcast)",
        coverage=(
            "MLB hitters with enough pitches outside the zone in both seasons. "
            "It is not every hitter in the league."
        ),
    )


def export_zone_shift(conn: duckdb.DuckDBPyConnection, season: int, out_dir: Path) -> Path:
    """Write ``<out_dir>/zone-shift-<season>.json``."""
    record = build_zone_shift(conn, season)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{record.record_id}.json"
    path.write_text(record.model_dump_json(indent=2) + "\n", encoding="utf-8")
    return path
