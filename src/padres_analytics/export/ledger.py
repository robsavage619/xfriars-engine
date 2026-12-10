"""Ball-by-ball ledger record: every regular-season batted ball for one hitter, by month.

Each ball is stored as Baseball Savant's estimated wOBA (what a ball hit like that is
usually worth) and whether it went for a hit. Counts come from SQL; nothing is computed
beyond sorting. Run ``python -m padres_analytics.export.ledger <dir> <player_id> [db_path]``.
"""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict

from padres_analytics.detect.weak_contact import PEER_BAND, WEAK_XWOBA, peer_comparison
from padres_analytics.export import ExportError

if TYPE_CHECKING:
    import duckdb

HITS = ("single", "double", "triple", "home_run")
MONTHS = {
    3: "March",
    4: "April",
    5: "May",
    6: "June",
    7: "July",
    8: "August",
    9: "September",
    10: "October",
}


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Ball(_Strict):
    """One batted ball."""

    xwoba: float
    hit: bool


class Month(_Strict):
    """A month's balls, lowest estimate first, with the hit count."""

    label: str
    balls: list[Ball]
    hits: int


class Peers(_Strict):
    """How a hitter's hits on balls under .250 compare with hitters of a similar workload."""

    weak_hits: int
    peers: int
    peers_with_as_many_hits: int
    peer_weak_hits: list[int]


class Ledger(_Strict):
    """The allow-list for the ball ledger record."""

    kind: Literal["ball_ledger"] = "ball_ledger"
    player_id: int
    name: str
    season: int
    through: date
    sources: list[str]
    coverage_window: str
    unrated: int
    peers: Peers | None
    months: list[Month]


_PEER_SQL = """
WITH p AS (
    SELECT player_id, COUNT(*) AS bip,
           COUNT(*) FILTER (WHERE events IN ('single', 'double', 'triple', 'home_run')
                            AND estimated_woba < ?) AS weak_hits
    FROM (SELECT DISTINCT player_id, game_date, game_pk, at_bat_number, pitch_number,
                          estimated_woba, events
          FROM statcast_batted_balls
          WHERE season = ? AND game_type = 'R' AND estimated_woba IS NOT NULL)
    GROUP BY player_id
)
SELECT p.weak_hits FROM p JOIN (SELECT bip FROM p WHERE player_id = ?) f
  ON ABS(p.bip - f.bip) <= ? * f.bip
WHERE p.player_id <> ? ORDER BY p.weak_hits DESC
"""


def peer_weak_hits(conn: duckdb.DuckDBPyConnection, player_id: int, season: int) -> list[int]:
    """Each peer's hits on balls rated under .250, most first, same peers as the detector."""
    rows = conn.execute(_PEER_SQL, [WEAK_XWOBA, season, player_id, PEER_BAND, player_id])
    return [int(r[0]) for r in rows.fetchall()]


def export_ledger(
    conn: duckdb.DuckDBPyConnection, player_id: int, season: int, out_dir: Path
) -> Ledger:
    """Write ``ledger-<player_id>.json`` for one hitter's regular-season batted balls.

    Raises:
        ExportError: If the hitter has no regular-season batted balls that season.
    """
    rows = conn.execute(
        "SELECT player_name, game_date, events, estimated_woba FROM statcast_batted_balls"
        " WHERE player_id = ? AND season = ? AND game_type = 'R' ORDER BY game_date",
        [player_id, season],
    ).fetchall()
    if not rows:
        raise ExportError(f"no regular-season batted balls for {player_id} in {season}")
    last, _, first = str(rows[0][0]).partition(", ")
    buckets: dict[int, list[Ball]] = {}
    unrated = 0
    for _, d, ev, xw in rows:
        if xw is None:
            unrated += 1
            continue
        buckets.setdefault(max(d.month, 4), []).append(Ball(xwoba=float(xw), hit=ev in HITS))
    months = [
        Month(
            label="March and April" if m == 4 and 3 in {r[1].month for r in rows} else MONTHS[m],
            balls=sorted(b, key=lambda x: (x.xwoba, x.hit)),
            hits=sum(x.hit for x in b),
        )
        for m, b in sorted(buckets.items())
    ]
    pc = peer_comparison(conn, player_id, season)
    counts = peer_weak_hits(conn, player_id, season) if pc else []
    if pc and (
        len(counts) != pc["peers"]
        or sum(c >= int(pc["weak_hits"]) for c in counts) != pc["peers_with_as_many_hits"]
    ):
        raise ExportError(f"{player_id}: peer distribution disagrees with the detector")
    rec = Ledger(
        player_id=player_id,
        name=f"{first} {last}".strip(),
        season=season,
        through=max(r[1] for r in rows),
        sources=["Baseball Savant, Statcast batted balls"],
        coverage_window="Statcast, 2015 onward",
        unrated=unrated,
        peers=None
        if pc is None
        else Peers(
            weak_hits=int(pc["weak_hits"]),
            peers=int(pc["peers"]),
            peers_with_as_many_hits=int(pc["peers_with_as_many_hits"]),
            peer_weak_hits=counts,
        ),
        months=months,
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"ledger-{player_id}.json").write_text(
        rec.model_dump_json(indent=1), encoding="utf-8"
    )
    return rec


if __name__ == "__main__":
    from padres_analytics.storage.db import connect

    if len(sys.argv) not in (4, 5):
        sys.exit("usage: python -m padres_analytics.export.ledger <dir> <player_id> <season> [db]")
    with connect(Path(sys.argv[4]) if len(sys.argv) == 5 else None, read_only=True) as c:
        r = export_ledger(c, int(sys.argv[2]), int(sys.argv[3]), Path(sys.argv[1]))
    print(f"{r.name}: {sum(len(m.balls) for m in r.months)} balls, {r.unrated} unrated")
