"""Season pinstripes, one signed Baseball Reference WAR figure per Padre."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import FiniteFloat

from padres_analytics.export import ExportError, _Strict

if TYPE_CHECKING:
    import duckdb


class Stripe(_Strict):
    """One player's combined batting and pitching value, with ties sharing rank."""

    name: str
    war: FiniteFloat
    rank: int


class SeasonCard(_Strict):
    """The public data behind one season's illustrated roster."""

    season: int
    players: int
    team_total_war: FiniteFloat
    roster: list[Stripe]


def export_archive(conn: duckdb.DuckDBPyConnection, season: int, out_dir: Path) -> SeasonCard:
    """Export Padres bWAR after combining roles and stints by Baseball Reference ID."""
    rows = conn.execute(
        """
        WITH roster AS (
            SELECT bref_id, min(name_common) AS player, round(sum(war), 1) AS value,
                   sum(war) AS raw_war, count(*) - count(war) AS missing
            FROM hist.bwar_player_seasons
            WHERE year_id = ? AND team_id = 'SDP'
            GROUP BY bref_id
        )
        SELECT player, value, rank() OVER (ORDER BY value DESC),
               round(sum(raw_war) OVER (), 1), missing, bref_id
        FROM roster ORDER BY value DESC, player, bref_id
        """,
        [season],
    ).fetchall()
    if not rows or any(missing or not key or not name for name, _, _, _, missing, key in rows):
        raise ExportError(f"Missing roster, player identity or bWAR for {season}")
    card = SeasonCard(
        season=season,
        players=len(rows),
        team_total_war=rows[0][3],
        roster=[Stripe(name=name, war=war, rank=rank) for name, war, rank, *_ in rows],
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"padres-{season}.json").write_text(card.model_dump_json(indent=1), "utf-8")
    return card


if __name__ == "__main__":
    from padres_analytics.storage.db import attach_trades, connect

    if len(sys.argv) != 3:
        sys.exit("usage: python -m padres_analytics.export.archive <dir> <season>")
    with connect(None, read_only=True) as db:
        attach_trades(db)
        export_archive(db, int(sys.argv[2]), Path(sys.argv[1]))
