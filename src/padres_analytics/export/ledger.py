"""Ball-by-ball ledger record: every regular-season batted ball for one hitter, by month.

Each ball is stored as Baseball Savant's estimated wOBA (what a ball hit like that is
usually worth) and whether it went for a hit. Counts come from SQL; nothing is computed
beyond sorting. Run ``python -m padres_analytics.export.ledger <dir> <player_id> [db_path]``.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict

from padres_analytics.detect.weak_contact import PEER_BAND, WEAK_XWOBA, peer_comparison
from padres_analytics.export import Card, ExportError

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
    peers_with_more_hits: int
    peers_with_more_weak_balls: int
    peer_band_percent: int
    peer_weak_hits: list[int]
    peer_weak_balls: list[int]
    peer_names: list[str] = []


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
    rated_balls: int
    rated_hits: int
    weak_xwoba: float
    weak_balls: int
    peers: Peers | None
    months: list[Month]
    card: Card | None = None


_PEER_SQL = """
WITH p AS (
    SELECT player_id, ANY_VALUE(name) AS name, COUNT(*) AS bip,
           COUNT(*) FILTER (WHERE events IN ('single', 'double', 'triple', 'home_run')
                            AND estimated_woba < ?) AS weak_hits,
           COUNT(*) FILTER (WHERE estimated_woba < ?) AS weak_balls
    FROM (SELECT DISTINCT player_id, player_name AS name, game_date, game_pk,
                          at_bat_number, pitch_number,
                          estimated_woba, events
          FROM statcast_batted_balls
          WHERE season = ? AND game_type = 'R' AND estimated_woba IS NOT NULL)
    GROUP BY player_id
)
SELECT p.weak_hits, p.weak_balls, p.name FROM p JOIN (SELECT bip FROM p WHERE player_id = ?) f
  ON ABS(p.bip - f.bip) <= ? * f.bip
WHERE p.player_id <> ? ORDER BY p.weak_hits DESC, p.weak_balls DESC, p.player_id
"""


def _plain(name: str) -> str:
    last, _, first = name.partition(", ")
    return f"{first} {last}".strip()


def peer_weak_hits(
    conn: duckdb.DuckDBPyConnection, player_id: int, season: int
) -> list[tuple[int, int, str]]:
    """Each peer's (hits, balls, name) under .250, most hits first, same peers as the detector."""
    rows = conn.execute(
        _PEER_SQL, [WEAK_XWOBA, WEAK_XWOBA, season, player_id, PEER_BAND, player_id]
    )
    return [(int(r[0]), int(r[1]), _plain(str(r[2]))) for r in rows.fetchall()]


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
    weak_balls = sum(b.xwoba < WEAK_XWOBA for m in months for b in m.balls)
    pc = peer_comparison(conn, player_id, season)
    counts = peer_weak_hits(conn, player_id, season) if pc else []
    if pc and (
        len(counts) != pc["peers"]
        or sum(c[0] >= int(pc["weak_hits"]) for c in counts) != pc["peers_with_as_many_hits"]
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
        rated_balls=sum(len(m.balls) for m in months),
        rated_hits=sum(m.hits for m in months),
        weak_xwoba=WEAK_XWOBA,
        weak_balls=weak_balls,
        peers=None
        if pc is None
        else Peers(
            weak_hits=int(pc["weak_hits"]),
            peers=int(pc["peers"]),
            peers_with_as_many_hits=int(pc["peers_with_as_many_hits"]),
            peers_with_more_hits=sum(c[0] > int(pc["weak_hits"]) for c in counts),
            peers_with_more_weak_balls=sum(c[1] > weak_balls for c in counts),
            peer_band_percent=round(PEER_BAND * 100),
            peer_weak_hits=[c[0] for c in counts],
            peer_weak_balls=[c[1] for c in counts],
            peer_names=[c[2] for c in counts],
        ),
        months=months,
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"ledger-{player_id}.json").write_text(
        rec.model_dump_json(indent=1), encoding="utf-8"
    )
    return rec


def export_ledger_card(
    rec: Ledger,
    out_dir: Path,
    *,
    render_fn: Callable[[Ledger, Path], Path] | None = None,
) -> Ledger:
    """Render ``og/ledger-<player_id>.png`` and rewrite the record with its ``card``.

    The alt text passes the digit audit and scope guard first, and the render audits every
    string it draws against the record before it writes a PNG.

    Raises:
        ExportError: A gate failed or the card did not render.
    """
    from padres_analytics.render import og_card
    from padres_analytics.render.ledger_card import alt_text, facts_of, render_ledger_card

    alt = alt_text(rec)
    rel = f"og/ledger-{rec.player_id}.png"
    try:
        og_card.gate_alt(facts_of(rec), alt, f"this season {rec.season}")
        (render_fn or render_ledger_card)(rec, out_dir / rel)
    except (ValueError, RuntimeError) as exc:
        raise ExportError(f"ledger card refused: {exc}") from exc
    rec = rec.model_copy(update={"card": Card(file=rel, alt=alt)})
    (out_dir / f"ledger-{rec.player_id}.json").write_text(
        rec.model_dump_json(indent=1), encoding="utf-8"
    )
    return rec


if __name__ == "__main__":
    from padres_analytics.storage.db import connect

    if len(sys.argv) not in (4, 5):
        sys.exit("usage: python -m padres_analytics.export.ledger <dir> <player_id> <season> [db]")
    with connect(Path(sys.argv[4]) if len(sys.argv) == 5 else None, read_only=True) as c:
        r = export_ledger(c, int(sys.argv[2]), int(sys.argv[3]), Path(sys.argv[1]))
        r = export_ledger_card(r, Path(sys.argv[1]))
    print(f"{r.name}: {sum(len(m.balls) for m in r.months)} balls, {r.unrated} unrated")
