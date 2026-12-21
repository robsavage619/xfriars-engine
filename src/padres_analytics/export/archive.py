"""Season pinstripes, one signed Baseball Reference WAR figure per Padre."""

from __future__ import annotations

import logging
import sys
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import FiniteFloat

from padres_analytics.config import PADRES_TEAM_ID
from padres_analytics.export import ExportError, _Strict

log = logging.getLogger(__name__)

if TYPE_CHECKING:
    import duckdb


class Stripe(_Strict):
    """One player's combined batting and pitching value, with ties sharing rank."""

    name: str
    war: FiniteFloat
    rank: int
    runs_off: FiniteFloat | None
    runs_def: FiniteFloat | None
    avg: FiniteFloat | None
    awards: list[str]
    war_bat: FiniteFloat | None
    war_pitch: FiniteFloat | None


class Standing(_Strict):
    """The club's division finish, from Lahman team rows."""

    team: str
    wins: int
    losses: int
    division_rank: int
    leader: str
    games_behind: FiniteFloat


class SeasonCard(_Strict):
    """The public data behind one season's illustrated roster."""

    season: int
    players: int
    team_total_war: FiniteFloat
    source: str
    exported: str
    standing: Standing
    roster: list[Stripe]


def _standing(conn: duckdb.DuckDBPyConnection, season: int) -> Standing:
    """Read the Padres' division race from lahman_teams; games behind is computed here."""
    rows = conn.execute(
        """
        SELECT t.name, t.W, t.L, t.Rank, t.franchID
        FROM lahman_teams t
        JOIN lahman_teams p ON p.yearID = t.yearID AND p.lgID = t.lgID AND p.divID = t.divID
        WHERE t.yearID = ? AND p.franchID = 'SDP'
        ORDER BY t.Rank
        """,
        [season],
    ).fetchall()
    padres = [r for r in rows if r[4] == "SDP"]
    if len(padres) != 1 or not rows or rows[0][3] != 1:
        raise ExportError(f"Missing or ambiguous Lahman division rows for {season}")
    name, wins, losses, rank, _ = padres[0]
    leader, lead_w, lead_l, *_ = rows[0]
    return Standing(
        team=name,
        wins=wins,
        losses=losses,
        division_rank=rank,
        leader=leader,
        games_behind=((lead_w - wins) + (losses - lead_l)) / 2,
    )


def export_archive(conn: duckdb.DuckDBPyConnection, season: int, out_dir: Path) -> SeasonCard:
    """Export Padres bWAR after combining roles and stints by Baseball Reference ID."""
    rows = conn.execute(
        """
        WITH roster AS (
            SELECT bref_id, min(name_common) AS player, round(sum(war), 1) AS value,
                   sum(war) AS raw_war, count(*) - count(war) AS missing,
                   min(mlb_id) AS mlb_id, round(sum(runs_above_avg_off), 1) AS runs_off,
                   round(sum(runs_above_avg_def), 1) AS runs_def,
                   round(sum(war) FILTER (WHERE role = 'B'), 2) AS war_bat,
                   round(sum(war) FILTER (WHERE role = 'P'), 2) AS war_pitch
            FROM hist.bwar_player_seasons
            WHERE year_id = ? AND team_id = 'SDP'
            GROUP BY bref_id
        ), honors AS (
            SELECT p.bbrefID AS bref_id, list(DISTINCT a.awardID ORDER BY a.awardID) AS names
            FROM lahman_awards_players a JOIN lahman_people p USING (playerID)
            WHERE a.yearID = ?
            GROUP BY p.bbrefID
        )
        SELECT player, value, rank() OVER (ORDER BY value DESC),
               round(sum(raw_war) OVER (), 1), missing, bref_id, runs_off, runs_def,
               try_cast(b.avg AS DOUBLE), coalesce(h.names, []), war_bat, war_pitch
        FROM roster
        LEFT JOIN honors h USING (bref_id)
        LEFT JOIN main.player_season_batting b
          ON b.player_id = roster.mlb_id AND b.season = ? AND b.team_id = ?
        ORDER BY value DESC, player, bref_id
        """,
        [season, season, season, PADRES_TEAM_ID],
    ).fetchall()
    awarded = conn.execute(
        "SELECT count(*) FROM lahman_awards_players WHERE yearID = ?", [season]
    ).fetchall()[0][0]
    if not awarded:
        raise ExportError(f"No Lahman awards for {season}")
    unmatched = conn.execute(
        """
        SELECT DISTINCT a.playerID FROM lahman_awards_players a
        LEFT JOIN lahman_people p USING (playerID)
        WHERE a.yearID = ? AND coalesce(trim(p.bbrefID), '') = ''
        ORDER BY a.playerID
        """,
        [season],
    ).fetchall()
    if unmatched:
        log.warning(
            "%d %s award players have no bbrefID and cannot join to bWAR: %s",
            len(unmatched),
            season,
            ", ".join(r[0] for r in unmatched),
        )
    if not rows or any(missing or not key or not name for name, _, _, _, missing, key, *_ in rows):
        raise ExportError(f"Missing roster, player identity or bWAR for {season}")
    card = SeasonCard(
        season=season,
        players=len(rows),
        team_total_war=rows[0][3],
        source="Baseball Reference WAR; batting average, MLB Stats API; record and awards, Lahman",
        exported=date.today().isoformat(),
        standing=_standing(conn, season),
        roster=[
            Stripe(
                name=name,
                war=war,
                rank=rank,
                runs_off=off,
                runs_def=dfn,
                avg=avg,
                awards=awards,
                war_bat=bat,
                war_pitch=pitch,
            )
            for name, war, rank, _, _, _, off, dfn, avg, awards, bat, pitch in rows
        ],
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
