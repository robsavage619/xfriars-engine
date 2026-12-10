"""Immutable facts for a Padres start summary card.

Every number is computed in SQL; the renderer and caption only read this dict.
"""

from __future__ import annotations

import json
import logging
import math
from datetime import date
from typing import TYPE_CHECKING, Any

from padres_analytics.detect.aggregates import _SWING, _WHIFF

if TYPE_CHECKING:
    import duckdb

logger = logging.getLogger(__name__)

MIN_BASELINE_STARTS = 3  # earlier starts needed before a count is called "usual"
HALF_WIDTH = 0.83
PLATE_HALF_WIDTH = 0.71
SHORT_OUTING_PITCHES = 50
_POSTSEASON = ("F", "D", "L", "W")


def _decision(line: dict[str, Any]) -> str | None:
    for key, code in (("wins", "W"), ("losses", "L"), ("saves", "S")):
        if int(line.get(key) or 0) > 0:
            return code
    return None


def _game_region_counts(
    conn: duckdb.DuckDBPyConnection, game_pk: int, pitcher_id: int
) -> dict[str, int] | None:
    """In-zone / chase swing and whiff counts for one outing, same zone as the card.

    The zone is the outing's mean strike-zone height by :data:`HALF_WIDTH`, exactly
    as :func:`build_start_facts` classifies its own swings. None when the outing has
    no zone heights.
    """
    sz_top, sz_bot = conn.execute(
        "SELECT avg(sz_top), avg(sz_bot) FROM statcast_pitches "
        "WHERE game_pk = ? AND pitcher_id = ?",
        [game_pk, pitcher_id],
    ).fetchone()  # type: ignore[misc]
    if sz_top is None or sz_bot is None:
        return None
    counts = {"in_zone_whiffs": 0, "chase_whiffs": 0, "in_zone_swings": 0, "chase_swings": 0}
    for x, z, w in conn.execute(
        f"SELECT plate_x, plate_z, ({_WHIFF}) FROM statcast_pitches "
        f"WHERE game_pk = ? AND pitcher_id = ? AND ({_SWING}) "
        "AND plate_x IS NOT NULL AND plate_z IS NOT NULL",
        [game_pk, pitcher_id],
    ).fetchall():
        inz = abs(round(x, 2)) <= HALF_WIDTH and round(sz_bot, 2) <= round(z, 2) <= round(sz_top, 2)
        counts["in_zone_swings" if inz else "chase_swings"] += 1
        if w:
            counts["in_zone_whiffs" if inz else "chase_whiffs"] += 1
    return counts


def _region_baseline_supported(conn: duckdb.DuckDBPyConnection, as_of: date) -> bool:
    """Coverage gate: pitcher pitch-level data must be present and current for the date."""
    from padres_analytics.storage.coverage import PITCHER_ZONE_BASELINE, audit, can_support

    try:
        ok, reason = can_support(audit(conn, as_of), PITCHER_ZONE_BASELINE)
    except Exception as exc:  # coverage machinery absent (fixtures) — don't block
        logger.debug("start card: coverage check unavailable: %s", exc)
        return True
    if not ok:
        logger.info("start card: zone benchmark blocked by coverage: %s", reason)
    return ok


def _region_baseline(
    conn: duckdb.DuckDBPyConnection,
    pitcher_id: int,
    game_date: date,
    season_pks: list[int],
    counts: dict[str, int],
) -> dict[str, Any] | None:
    """Average earlier-start in-zone and chase whiffs, and this start's gap from them.

    None when the coverage gate refuses or fewer than :data:`MIN_BASELINE_STARTS`
    earlier starts of the season have swings on record.
    """
    if not _region_baseline_supported(conn, game_date):
        return None
    past = [c for pk in season_pks if (c := _game_region_counts(conn, pk, pitcher_id))]
    n = len(past)
    if n < MIN_BASELINE_STARTS:
        return None
    out: dict[str, Any] = {"starts": n}
    for key in ("in_zone_whiffs", "chase_whiffs", "in_zone_swings", "chase_swings"):
        avg = round(sum(c[key] for c in past) / n, 1)
        out[f"{key}_avg"] = avg
        out[f"{key}_delta"] = round(counts[key] - avg, 1)
    return out


def build_start_facts(
    conn: duckdb.DuckDBPyConnection, game_pk: int, pitcher_id: int
) -> dict[str, Any]:
    """Build the facts dict for one Padres pitcher's outing.

    Args:
        conn: padres.db connection (read-only is fine).
        game_pk: MLB game id.
        pitcher_id: MLB pitcher id.

    Returns:
        Facts for the start card (see openspec p6-pitching-and-game-cards).

    Raises:
        ValueError: If the game, line or Statcast pitches are missing, or the
            boxscore pitch count disagrees with the Statcast pitch count.
    """
    row = conn.execute(
        "SELECT team_id, game_date, stats_json FROM player_game_logs "
        "WHERE game_pk = ? AND player_id = ? AND group_type = 'pitching'",
        [game_pk, pitcher_id],
    ).fetchone()
    if row is None:
        raise ValueError(f"no pitching line for pitcher {pitcher_id} in game {game_pk}")
    team_id, game_date, stats = row
    line = json.loads(stats) if isinstance(stats, str) else stats

    sched = conn.execute(
        "SELECT home_team_id, home_team_abbr, away_team_abbr, game_type, away_team_id "
        "FROM game_schedule WHERE game_pk = ?",
        [game_pk],
    ).fetchone()
    if sched is None:
        raise ValueError(f"game {game_pk} not in game_schedule")
    home_id, home_abbr, away_abbr, game_type, away_id = sched
    is_home = home_id == team_id

    n_statcast, name = conn.execute(
        "SELECT count(*), any_value(pitcher_name) FROM statcast_pitches "
        "WHERE game_pk = ? AND pitcher_id = ?",
        [game_pk, pitcher_id],
    ).fetchone()  # type: ignore[misc]
    pitches = int(line["numberOfPitches"])
    if n_statcast != pitches:
        raise ValueError(
            f"pitch count mismatch for pitcher {pitcher_id} in game {game_pk}: "
            f"boxscore {pitches}, statcast {n_statcast}"
        )

    earlier = conn.execute(
        "SELECT g.game_pk FROM player_game_logs g "
        "JOIN game_box b ON b.game_pk = g.game_pk "
        "WHERE g.player_id = ? AND g.group_type = 'pitching' AND g.game_date < ? "
        "AND CAST(json_extract(g.stats_json, '$.gamesStarted') AS INTEGER) = 1",
        [pitcher_id, game_date],
    ).fetchall()
    earlier_pks = [r[0] for r in earlier]
    season_pks = [
        r[0]
        for r in conn.execute(
            "SELECT g.game_pk FROM player_game_logs g JOIN game_box b ON b.game_pk = g.game_pk "
            "WHERE g.player_id = ? AND g.group_type = 'pitching' AND g.game_date < ? "
            "AND year(g.game_date) = year(CAST(? AS DATE)) "
            "AND CAST(json_extract(g.stats_json, '$.gamesStarted') AS INTEGER) = 1 "
            "ORDER BY g.game_date",
            [pitcher_id, game_date, game_date],
        ).fetchall()
    ]

    base: dict[str, tuple[float, int]] = {}
    if earlier_pks:
        marks = ",".join("?" * len(earlier_pks))
        for pt, mph, n in conn.execute(
            "SELECT COALESCE(pitch_type, 'UN'), avg(release_speed), "
            f"count(DISTINCT game_pk) FROM statcast_pitches WHERE pitcher_id = ? "
            f"AND game_pk IN ({marks}) AND release_speed IS NOT NULL GROUP BY 1",
            [pitcher_id, *earlier_pks],
        ).fetchall():
            base[pt] = (round(mph, 1), int(n))

    rows = conn.execute(
        f"SELECT COALESCE(pitch_type, 'UN') AS pt, count(*), avg(release_speed), "
        f"count(*) FILTER (WHERE {_SWING}), count(*) FILTER (WHERE {_WHIFF}) "
        "FROM statcast_pitches WHERE game_pk = ? AND pitcher_id = ? "
        "GROUP BY 1 ORDER BY 2 DESC, 1",
        [game_pk, pitcher_id],
    ).fetchall()
    pitch_rows: list[dict[str, Any]] = []
    for pt, n, mph, swings, whiffs in rows:
        avg = round(mph, 1) if mph is not None else None
        b_mph, b_n = base.get(pt, (None, 0))
        pitch_rows.append(
            {
                "pitch_type": pt,
                "count": int(n),
                "share_pct": round(100 * n / n_statcast, 1),
                "avg_mph": avg,
                "baseline_mph": b_mph,
                "baseline_starts": b_n,
                "delta_mph": round(avg - b_mph, 1)
                if avg is not None and b_mph is not None
                else None,
                "swings": int(swings),
                "whiffs": int(whiffs),
            }
        )

    sz_top, sz_bot = conn.execute(
        "SELECT avg(sz_top), avg(sz_bot) FROM statcast_pitches "
        "WHERE game_pk = ? AND pitcher_id = ?",
        [game_pk, pitcher_id],
    ).fetchone()  # type: ignore[misc]
    if sz_top is None or sz_bot is None:
        raise ValueError(f"no strike-zone heights for pitcher {pitcher_id} in game {game_pk}")
    zone = {
        "sz_top": round(sz_top, 2),
        "sz_bot": round(sz_bot, 2),
        "half_width": HALF_WIDTH,
        "plate_half_width": PLATE_HALF_WIDTH,
    }

    swing_rows = conn.execute(
        f"SELECT plate_x, plate_z, ({_WHIFF}) AS whiff, COALESCE(pitch_type, 'UN') "
        f"FROM statcast_pitches WHERE game_pk = ? AND pitcher_id = ? AND ({_SWING}) "
        "AND plate_x IS NOT NULL AND plate_z IS NOT NULL ORDER BY at_bat_number, pitch_number",
        [game_pk, pitcher_id],
    ).fetchall()
    swings = [
        {"x": round(x, 2), "z": round(z, 2), "whiff": bool(w), "pitch_type": pt}
        for x, z, w, pt in swing_rows
    ]
    counts = {"in_zone_whiffs": 0, "chase_whiffs": 0, "in_zone_swings": 0, "chase_swings": 0}
    for s in swings:
        inz = abs(s["x"]) <= HALF_WIDTH and zone["sz_bot"] <= s["z"] <= zone["sz_top"]
        counts["in_zone_swings" if inz else "chase_swings"] += 1
        if s["whiff"]:
            counts["in_zone_whiffs" if inz else "chase_whiffs"] += 1

    xs = [s["x"] for s in swings] or [0.0]
    zs = [s["z"] for s in swings] or [0.0]
    axis = {
        "x_min": min(-2, math.floor(min(xs))),
        "x_max": max(2, math.ceil(max(xs))),
        "z_min": min(1, math.floor(min(zs))),
        "z_max": max(4, math.ceil(max(zs))),
    }

    deltas = [r for r in pitch_rows if r["delta_mph"] is not None]
    faster = sum(1 for r in deltas if r["delta_mph"] > 0)
    gains = [r for r in deltas if r["delta_mph"] > 0]
    top = max(gains, key=lambda r: r["delta_mph"], default=None)
    big = max(deltas, key=lambda r: abs(r["delta_mph"]), default=None)
    finding = {
        "pitches_compared": len(deltas),
        "faster_than_baseline": faster,
        "all_faster": len(deltas) >= 3 and faster == len(deltas),
        "all_slower": len(deltas) >= 3 and all(r["delta_mph"] < 0 for r in deltas),
        "biggest_change_pitch": big["pitch_type"] if big and big["delta_mph"] else None,
        "biggest_change_mph": big["delta_mph"] if big and big["delta_mph"] else None,
        "fastest_gain_pitch": top["pitch_type"] if top else None,
        "fastest_gain_mph": top["delta_mph"] if top else None,
        "whiffs_on_chases": counts["chase_whiffs"],
        "chases": counts["chase_swings"],
    }

    n_earlier = len(earlier_pks)
    return {
        "game_pk": game_pk,
        "game_date": game_date.isoformat(),
        "pitcher_id": pitcher_id,
        "pitcher_name": name,
        "opponent": away_abbr if is_home else home_abbr,
        "opponent_id": away_id if is_home else home_id,
        "home_away": "home" if is_home else "away",
        "is_postseason": game_type in _POSTSEASON,
        "is_starter": int(line.get("gamesStarted") or 0) == 1,
        "short_outing": pitches < SHORT_OUTING_PITCHES,
        "line": {
            "ip": line["inningsPitched"],
            "h": line["hits"],
            "r": line["runs"],
            "er": line["earnedRuns"],
            "bb": line["baseOnBalls"],
            "k": line["strikeOuts"],
            "pitches": pitches,
            "decision": _decision(line),
        },
        "pitches": pitch_rows,
        "finding": finding,
        "baseline_note": (
            f"Baseline: {n_earlier} earlier starts"
            if n_earlier
            else "First start of the season: no baseline"
        ),
        "swings": swings,
        "zone": zone,
        "region_counts": counts,
        "region_baseline": _region_baseline(conn, pitcher_id, game_date, season_pks, counts),
        "axis": axis,
    }
