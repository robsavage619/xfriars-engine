"""Has a hitter's approach or contact changed, read from several measures at once?

Private evidence, never a lead. It finds a change in HOW he hits sooner than on-base can, but
on 2026 seasons a change found this way did not tell which way his on-base went next, so
``claim`` says only what was measured and the on-base readout is kept apart from the score.

Each pitch is compared with the league at the same count, pitch group and zone. What each
measure is conditioned on: chase, pitches outside the zone; whiff, pitches he swung at; exit
velocity and contact, balls he put in play with a reading. A hitter who stops chasing also
changes which swings the other three are read from.

The score weighs each measure by how far it moves for a typical on-base gain, over its noise,
and by its correlation with the others, so a measure counted twice adds nothing. It misses a
gain that comes from contact alone. Bat speed was tried and left out: it wanders for weeks.

Constants come from the 238 hitters of 15 clubs in 2026 and were scored on the other 14.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import duckdb
import numpy as np

from padres_analytics.detect.season_change import MIN_PITCH_COVERAGE

CHANNELS = ("chase", "whiff", "exit_velocity", "contact")
UNITS = {
    "chase": "swings per pitch outside the zone",
    "whiff": "misses per swing",
    "exit_velocity": "mph per ball in play with a reading",
    "contact": "expected wOBA per ball in play",
    "on_base": "times on base per AB+BB+HBP",
}
# Variance of one chance, from 10-game blocks, so a slow drift counts as noise.
VARIANCE = np.array([0.2357, 0.1871, 206.9492, 0.1497])
CORRELATION = np.array(
    [
        [1.0, 0.0287, -0.0301, -0.0668],
        [0.0287, 1.0, 0.0114, 0.0164],
        [-0.0301, 0.0114, 1.0, 0.4054],
        [-0.0668, 0.0164, 0.4054, 1.0],
    ]
)
# How far each measure sits from the league for a hitter .100 higher in on-base.
TYPICAL_MOVE = np.array([-0.094, -0.0669, 2.9897, 0.0594])
# Cleared by 4% of clubs a season with games shuffled in blocks of 3, and 7% in blocks of 10.
BAR = 3.9
MIN_PA = 100  # each side of the split
MIN_CHANCES = 20  # of a measure, each side, before it counts
MIN_CELL = 50  # league pitches needed in a count, pitch group and zone

_CHANCES = """
WITH p AS (
  SELECT b.batter_id, b.game_pk, b.game_date, b.at_bat_number, b.type, b.description,
    coalesce(b.zone, 0) AS zone,
    CASE WHEN b.pitch_type IN ('FF', 'SI', 'FA') THEN 0
      WHEN b.pitch_type IN ('FC', 'SL', 'ST', 'SV', 'CU', 'KC', 'CS') THEN 1 ELSE 2 END AS kind,
    least(coalesce(sum((b.type = 'B')::INT) OVER w, 0), 3) AS balls,
    least(coalesce(sum((b.type = 'S')::INT) OVER w, 0), 2) AS strikes,
    b.description IN ('hit_into_play', 'foul', 'swinging_strike', 'swinging_strike_blocked',
      'foul_tip') AS swing,
    h.launch_speed, h.estimated_woba
  FROM statcast_batter_pitches b
  LEFT JOIN statcast_batted_balls h ON h.player_id = b.batter_id AND h.game_pk = b.game_pk
    AND h.at_bat_number = b.at_bat_number AND h.pitch_number = b.pitch_number
  WHERE b.season = $season AND b.game_type = 'R' AND b.game_date <= $as_of
  WINDOW w AS (PARTITION BY b.game_pk, b.at_bat_number ORDER BY b.pitch_number
    ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING)),
chances AS (
  SELECT p.*, 'chase' AS channel, swing::INT::DOUBLE AS y FROM p WHERE zone > 10
  UNION ALL
  SELECT p.*, 'whiff', (description NOT IN ('hit_into_play', 'foul'))::INT FROM p WHERE swing
  UNION ALL
  SELECT p.*, 'exit_velocity', launch_speed FROM p WHERE type = 'X'
  UNION ALL
  SELECT p.*, 'contact', estimated_woba FROM p WHERE type = 'X'),
league AS (SELECT channel, avg(y) AS mean FROM chances GROUP BY channel),
cell AS (
  SELECT channel, balls, strikes, kind, zone, avg(y) AS mean FROM chances
  GROUP BY ALL HAVING count(y) >= $min_cell)
"""


def _games(
    conn: duckdb.DuckDBPyConnection, player_id: int, season: int, as_of: date
) -> tuple[list[date], np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Game dates, plate appearances, and per channel the sum, readings and chances by game."""
    rows = conn.execute(
        _CHANCES
        + """
        , his AS (
          SELECT c.game_pk, c.channel, count(c.y) AS n, count(*) AS chances,
            coalesce(sum(c.y - coalesce(cell.mean, league.mean) + league.mean), 0) AS total
          FROM chances c JOIN league USING (channel)
          LEFT JOIN cell USING (channel, balls, strikes, kind, zone)
          WHERE c.batter_id = $player_id GROUP BY ALL),
        g AS (
          SELECT game_pk, min(game_date) AS day, count(DISTINCT at_bat_number) AS pa
          FROM p WHERE batter_id = $player_id GROUP BY game_pk)
        SELECT g.game_pk, g.day, g.pa, his.channel, his.total, his.n, his.chances
        FROM g LEFT JOIN his USING (game_pk) ORDER BY g.day, g.game_pk
        """,
        {"season": season, "as_of": as_of, "player_id": player_id, "min_cell": MIN_CELL},
    ).fetchall()
    order = {pk: i for i, pk in enumerate(dict.fromkeys(r[0] for r in rows))}
    total, n, chances = (np.zeros((len(order), len(CHANNELS))) for _ in range(3))
    pa, days = np.zeros(len(order)), [as_of] * len(order)
    for pk, day, count, channel, value, seen, possible in rows:
        i = order[pk]
        pa[i], days[i] = count, day
        if channel is not None:
            j = CHANNELS.index(channel)
            total[i, j], n[i, j], chances[i, j] = value, seen, possible
    return days, pa, total, n, chances


def linked_score(
    change: np.ndarray,
    error: np.ndarray,
    move: np.ndarray = TYPICAL_MOVE,
    correlation: np.ndarray = CORRELATION,
) -> np.ndarray:
    """One standardized change from several measures, positive when he moved as better hitters do.

    Args:
        change: Recent minus earlier, one row per split and one column per measure.
        error: Its standard error; infinite where a measure has too few chances.
        move: Expected change of each measure for a typical gain.
        correlation: Between measures, inside a hitter. May be singular: a copy adds nothing.
    """
    expected = move / error
    weights = expected @ np.linalg.pinv(correlation, rcond=1e-9, hermitian=True)
    size = np.sqrt(np.maximum((weights * expected).sum(1), 1e-12))
    return (weights * (change / error)).sum(1) / size


def linked_change(
    conn: duckdb.DuckDBPyConnection, player_id: int, season: int, as_of: date
) -> dict[str, Any]:
    """Strongest change in his approach and contact through ``as_of``, with its evidence.

    Returns:
        ``score`` (signed, positive is the way better hitters differ), ``cleared`` against
        ``BAR``, ``since`` (first day of the recent stretch), one evidence object per measure,
        the on-base ``readout`` over the same stretches, the ``claim`` allowed, and
        ``missing_reason`` when no score could be made.
    """
    days, pa, total, n, chances = _games(conn, player_id, season, as_of)
    seen = np.cumsum(pa)
    splits = (
        np.flatnonzero((seen >= MIN_PA) & (seen[-1] - seen >= MIN_PA)) if len(pa) else np.array([])
    )
    out: dict[str, Any] = {
        "source": "statcast_batter_pitches, statcast_batted_balls",
        "as_of": str(as_of),
        "score": None,
        "cleared": False,
        "since": None,
        "channels": [],
        "readout": None,
        "claim": None,
        "missing_reason": None,
    }
    if not len(splits):
        have = int(seen[-1]) if len(pa) else 0
        out["missing_reason"] = f"{have} plate appearances, {2 * MIN_PA} needed for two stretches"
        return out
    n0 = np.cumsum(n, axis=0)[splits]
    n1 = n.sum(0) - n0
    s0 = np.cumsum(total, axis=0)[splits]
    enough = (n0 >= MIN_CHANCES) & (n1 >= MIN_CHANCES)
    with np.errstate(divide="ignore", invalid="ignore"):
        before, after = s0 / n0, (total.sum(0) - s0) / n1
        change = np.where(enough, after - before, 0.0)
        error = np.where(enough, np.sqrt(VARIANCE * (1 / n0 + 1 / n1)), np.inf)
    score = linked_score(change, error)
    i = int(np.abs(score).argmax())
    k = int(splits[i]) + 1
    coverage = n.sum(0) / np.maximum(chances.sum(0), 1)
    out["score"], out["since"] = round(float(score[i]), 6), str(days[k])
    out["cleared"] = bool(abs(score[i]) >= BAR)
    out["channels"] = [
        {
            "source": name,
            "as_of": str(as_of),
            "n": [int(n0[i, j]), int(n1[i, j])],
            "unit": UNITS[name],
            "estimate": round(float(change[i, j]), 6) if enough[i, j] else None,
            "se": round(float(error[i, j]), 6) if enough[i, j] else None,
            "coverage": float(coverage[j]),
            "missing_reason": None
            if enough[i, j]
            else f"under {MIN_CHANCES} readings on one side of the split",
        }
        for j, name in enumerate(CHANNELS)
    ]
    out["readout"] = _on_base(conn, player_id, season, as_of, days[k])
    logged = sum(out["readout"]["n"])
    if pa.sum() < MIN_PITCH_COVERAGE * logged:
        out["cleared"] = False  # missing games would read as a change
        out["missing_reason"] = f"pitches for {int(pa.sum())} of {logged} plate appearances"
    if out["cleared"]:
        way = "toward" if score[i] > 0 else "away from"
        out["claim"] = f"his approach or contact moved {way} how better hitters hit"
    return out


def _on_base(
    conn: duckdb.DuckDBPyConnection, player_id: int, season: int, as_of: date, since: date
) -> dict[str, Any]:
    """On-base before and since the split. Not part of the score, so it can disagree with it."""
    evidence: dict[str, Any] = {
        "source": "player_game_batting",
        "as_of": str(as_of),
        "n": [0, 0],
        "unit": UNITS["on_base"],
        "estimate": None,
        "se": None,
        "coverage": 1.0,
        "missing_reason": None,
    }
    rows = conn.execute(
        """
        SELECT game_date >= ?, sum(hits + bb + hbp), sum(ab + bb + hbp) FROM player_game_batting
        WHERE player_id = ? AND season = ? AND game_date <= ? AND ab + bb + hbp > 0
        GROUP BY 1 ORDER BY 1
        """,
        [since, player_id, season, as_of],
    ).fetchall()
    if len(rows) < 2:
        return evidence | {"coverage": 0.0, "missing_reason": "no game log on both sides"}
    (_, x0, n0), (_, x1, n1) = rows
    rate = (x0 + x1) / (n0 + n1)
    return evidence | {
        "n": [int(n0), int(n1)],
        "estimate": float(x1 / n1 - x0 / n0),
        "se": float((rate * (1 - rate) * (1 / n0 + 1 / n1)) ** 0.5),
    }
