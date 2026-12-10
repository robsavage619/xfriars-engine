"""Chase map record: every swing a hitter took at a pitch outside the zone, with its outcome.

Counts come from SQL over ``statcast_batter_pitches`` (regular season, Statcast zones 11 to
14). Height is stored as a fraction of that pitch's own strike zone (0 = bottom, 1 = top) so
dots land correctly for every batter. Run
``python -m padres_analytics.export.zone <dir> <player_id> <season> [db_path]``.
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

MISSED = ("swinging_strike", "swinging_strike_blocked", "missed_bunt")
FOULED = ("foul", "foul_tip", "foul_bunt", "bunt_foul_tip")
HITS = ("single", "double", "triple", "home_run")
IN_PLAY = ("hit_into_play",)
BALLS = ("ball", "blocked_ball", "pitchout")
Outcome = Literal["missed", "fouled", "in_play"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Swing(_Strict):
    """One swing at a pitch outside the zone."""

    x: float
    z: float
    outcome: Outcome
    hit: bool | None = None


class ChaseMap(_Strict):
    """The allow-list for the chase map record."""

    kind: Literal["chase_map"] = "chase_map"
    player_id: int
    name: str
    season: int
    through: date
    sources: list[str]
    coverage_window: str
    outside_pitches: int
    taken: int
    taken_balls: int
    called_strikes: int
    hit_by_pitch: int
    missed: int
    fouled: int
    in_play: int
    in_play_hits: int
    foul_tips: int
    missed_with_tips: int
    fouled_without_tips: int
    swings: list[Swing]


def export_zone(
    conn: duckdb.DuckDBPyConnection, player_id: int, season: int, out_dir: Path
) -> ChaseMap:
    """Write ``chase-map-<player_id>.json``.

    Raises:
        ExportError: If the hitter saw no regular-season pitches outside the zone.
    """
    rows = conn.execute(
        "SELECT p.batter_name, p.game_date, p.description, p.plate_x, p.plate_z, p.sz_top,"
        " p.sz_bot, b.events FROM statcast_batter_pitches p"
        " LEFT JOIN statcast_batted_balls b ON b.player_id = p.batter_id"
        " AND b.game_pk = p.game_pk AND b.at_bat_number = p.at_bat_number"
        " AND b.pitch_number = p.pitch_number"
        " WHERE p.batter_id = ? AND p.season = ? AND p.game_type = 'R' AND p.zone >= 11"
        " ORDER BY p.game_date, p.at_bat_number, p.pitch_number",
        [player_id, season],
    ).fetchall()
    if not rows:
        raise ExportError(f"no regular-season pitches outside the zone for {player_id} in {season}")
    last, _, first = str(rows[0][0]).partition(", ")
    swings: list[Swing] = []
    for _, _, desc, px, pz, top, bot, ev in rows:
        outcome: Outcome | None = (
            "missed"
            if desc in MISSED
            else "fouled"
            if desc in FOULED
            else "in_play"
            if desc in IN_PLAY
            else None
        )
        if outcome is None:
            continue
        if None in (px, pz, top, bot) or top <= bot:
            raise ExportError(f"{player_id} {season}: swing with no usable location")
        if outcome == "in_play" and ev is None:
            raise ExportError(f"{player_id} {season}: ball in play with no batted-ball event")
        swings.append(
            Swing(
                x=round(float(px), 3),
                z=round((float(pz) - bot) / (top - bot), 3),
                outcome=outcome,
                hit=(ev in HITS) if outcome == "in_play" else None,
            )
        )
    descs = [r[2] for r in rows]
    taken_balls = sum(d in BALLS for d in descs)
    called = descs.count("called_strike")
    hbp = descs.count("hit_by_pitch")
    if taken_balls + called + hbp != len(rows) - len(swings):
        raise ExportError(
            f"{player_id} {season}: a taken pitch is neither ball, called strike nor hit by pitch"
        )
    tips = descs.count("foul_tip")
    n = lambda o: sum(s.outcome == o for s in swings)  # noqa: E731
    rec = ChaseMap(
        player_id=player_id,
        name=f"{first} {last}".strip(),
        season=season,
        through=max(r[1] for r in rows),
        sources=["Baseball Savant, Statcast pitches"],
        coverage_window="Statcast, 2015 onward",
        outside_pitches=len(rows),
        taken=len(rows) - len(swings),
        taken_balls=taken_balls,
        called_strikes=called,
        hit_by_pitch=hbp,
        missed=n("missed"),
        fouled=n("fouled"),
        in_play=n("in_play"),
        in_play_hits=sum(bool(s.hit) for s in swings),
        foul_tips=tips,
        missed_with_tips=n("missed") + tips,
        fouled_without_tips=n("fouled") - tips,
        swings=swings,
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"chase-map-{player_id}.json").write_text(rec.model_dump_json(), encoding="utf-8")
    return rec


if __name__ == "__main__":
    from padres_analytics.storage.db import connect

    if len(sys.argv) not in (4, 5):
        sys.exit("usage: python -m padres_analytics.export.zone <dir> <player_id> <season> [db]")
    with connect(Path(sys.argv[4]) if len(sys.argv) == 5 else None, read_only=True) as c:
        r = export_zone(c, int(sys.argv[2]), int(sys.argv[3]), Path(sys.argv[1]))
    print(
        f"{r.name}: {r.outside_pitches} outside, {r.missed} missed, "
        f"{r.fouled} fouled, {r.in_play} in play"
    )
