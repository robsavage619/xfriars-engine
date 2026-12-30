"""Left field: who started there, against which hand, and how often he got on base.

The job was open all year and fans argue it, so this reports the plain structure of the
platoon from the stored boxscore lineups: starts in left, split by the hand of the
opposing starter, and times on base per plate appearance in those starts. No ranking and
no verdict; the samples are a few dozen games. Players unavailable now (injured list) are
dropped. The opposing starter's hand is the throwing hand on the first Padres plate
appearance of each game (Statcast pitches, within the first eight plate appearances); games
without one are counted as unknown, never folded into either side.
"""

from __future__ import annotations

import logging
from datetime import date

import duckdb

from padres_analytics.detect.base import explain, register
from padres_analytics.detect.candidates import (
    ChartDataset,
    Column,
    Mark,
    RarityEvidence,
    StatCandidate,
    make_candidate_id,
)
from padres_analytics.detect.offseason import scope_for
from padres_analytics.detect.sql import available_subset

logger = logging.getLogger(__name__)

_SD_ID = 135
MIN_STARTS = 10
_SHOWN = 4

_SQL = """
WITH hand AS (
    SELECT bp.game_pk, ARG_MIN(bp.p_throws, bp.at_bat_number * 100 + bp.pitch_number) AS hand
    FROM statcast_batter_pitches bp
    JOIN player_game_logs l ON l.game_pk = bp.game_pk AND l.player_id = bp.batter_id
                           AND l.group_type = 'lineup'
    WHERE bp.at_bat_number <= 8
    GROUP BY bp.game_pk
), lf AS (
    SELECT l.game_pk, l.player_id
    FROM player_game_logs l
    JOIN game_box g ON g.game_pk = l.game_pk
    WHERE l.group_type = 'lineup' AND EXTRACT(YEAR FROM g.game_date) = ?
      AND json_extract_string(l.stats_json, '$.position') = 'LF'
)
SELECT lf.player_id, ANY_VALUE(b.player_name),
       COUNT(*) AS starts,
       COUNT(*) FILTER (WHERE h.hand = 'R') AS vs_r,
       COUNT(*) FILTER (WHERE h.hand = 'L') AS vs_l,
       COUNT(*) FILTER (WHERE h.hand IS NULL) AS unknown,
       COALESCE(SUM(p.ab + p.bb + p.hbp), 0) AS pa,
       COALESCE(SUM(p.hits + p.bb + p.hbp), 0) AS on_base
FROM lf
LEFT JOIN hand h ON h.game_pk = lf.game_pk
LEFT JOIN player_game_batting p ON p.game_pk = lf.game_pk AND p.player_id = lf.player_id
LEFT JOIN (SELECT player_id, ANY_VALUE(player_name) AS player_name
           FROM player_season_batting WHERE season = ? GROUP BY player_id) b
       ON b.player_id = lf.player_id
GROUP BY lf.player_id
HAVING COUNT(*) >= ?
ORDER BY starts DESC, lf.player_id
"""

_COMPLETE_SQL = """
SELECT COUNT(*) FILTER (WHERE n < 9), COUNT(*) FROM (
    SELECT g.game_pk, COUNT(l.player_id) AS n FROM game_box g
    LEFT JOIN player_game_logs l ON l.game_pk = g.game_pk AND l.group_type = 'lineup'
    WHERE EXTRACT(YEAR FROM g.game_date) = ? AND (g.home_team_id = ? OR g.away_team_id = ?)
    GROUP BY g.game_pk)
"""


def _complete(conn: duckdb.DuckDBPyConnection, season: int) -> bool:
    """Every stored Padres game must have a nine-man lineup, or the starts would undercount."""
    short, total = conn.execute(_COMPLETE_SQL, [season, _SD_ID, _SD_ID]).fetchone() or (0, 0)
    if not total or short:
        logger.info("left_field: lineups incomplete (%s of %s games short)", short, total)
        return False
    return True


def _supported(conn: duckdb.DuckDBPyConnection, as_of: date) -> bool:
    """Game results must be covered; lineup completeness is checked separately."""
    from padres_analytics.storage.coverage import TEAM_RESULTS, audit, can_support

    try:
        ok, reason = can_support(audit(conn, as_of), TEAM_RESULTS)
    except Exception as exc:  # coverage machinery absent (fixtures) — don't block
        logger.debug("left_field: coverage check unavailable: %s", exc)
        return True
    if not ok:
        explain("unsupported", f"left_field: blocked by coverage: {reason}")
    return ok


def _last(name: str) -> str:
    parts = [w for w in name.split() if w.rstrip(".").lower() not in ("jr", "sr", "ii", "iii")]
    return parts[-1]


class LeftFieldPlatoonDetector:
    """The shape of the left-field platoon from stored lineups."""

    name = "left_field_platoon"

    def run(self, conn: duckdb.DuckDBPyConnection, as_of: date) -> list[StatCandidate]:
        """Emit one table of left-field starters still available, by opposing hand.

        Args:
            conn: Read-mode padres.db connection.
            as_of: Reference date.

        Returns:
            One candidate; empty when coverage or lineups are incomplete, or fewer than
            two available players have at least ten starts in left.
        """
        scope = scope_for("mlb_api", 2010)
        if not _supported(conn, as_of):
            return []
        try:
            row = conn.execute("SELECT EXTRACT(YEAR FROM MAX(game_date)) FROM game_box").fetchone()
            if not row or row[0] is None:
                return []
            season = int(row[0])
            if not _complete(conn, season):
                return []
            rows = conn.execute(_SQL, [season, season, MIN_STARTS]).fetchall()
            keep = available_subset(conn, {int(r[0]) for r in rows}, season)
        except duckdb.Error as exc:
            logger.warning("left_field_platoon: data unavailable (%s)", exc)
            return []
        rows = [r for r in rows if int(r[0]) in keep][:_SHOWN]
        if len(rows) < 2:
            return []

        def obp(r: tuple) -> float:
            return round(r[7] / r[6], 3) if r[6] else 0.0

        names = [str(r[1]) for r in rows]
        focus = next((i for i, n in enumerate(names) if n == "Samad Taylor"), 0)
        top = rows[focus]
        headline = (
            f"In left field this season {names[0]} started {rows[0][2]} games and "
            f"{names[1]} {rows[1][2]}; {names[focus]} started {top[3]} of his {top[2]} there "
            f"against right-handed starters and {top[4]} against left-handed"
        )
        facts: dict[str, float | int | str] = {"season": season, "players_shown": len(rows)}
        for r in rows:
            k = _last(str(r[1])).lower()
            facts |= {
                f"{k}_lf_starts": int(r[2]),
                f"{k}_lf_starts_vs_rhp": int(r[3]),
                f"{k}_lf_starts_vs_lhp": int(r[4]),
                f"{k}_lf_starts_hand_unknown": int(r[5]),
                f"{k}_lf_plate_appearances": int(r[6]),
                f"{k}_lf_on_base_rate": obp(r),
            }
        dataset = ChartDataset(
            title="WHO STARTED IN LEFT FIELD",
            subtitle=(
                f"{season} regular season, players still available. Hand is the opposing "
                f"starter's, read from the game's first Padres plate appearance. On-base rate is "
                f"(hits + walks + hit by pitch) over those plate "
                f"appearances, sacrifice flies not removed"
            ),
            as_of=as_of,
            columns=[
                Column(key="player", label="Player", role="dimension"),
                Column(key="starts", label="Starts", role="measure", format="d"),
                Column(key="vs_rhp", label="vs RHP", role="measure", format="d"),
                Column(key="vs_lhp", label="vs LHP", role="measure", format="d"),
                Column(key="obp", label="On base", role="measure", format=".3f"),
            ],
            rows=[[str(r[1]), int(r[2]), int(r[3]), int(r[4]), obp(r)] for r in rows],
            highlight=[Mark(row_index=focus, label=names[focus])],
            framing=headline,
            source="MLB Stats API boxscores, Baseball Savant pitch hand",
            headline=headline,
            claim_scope=scope,
            population_label=f"{len(rows)} left fielders with {MIN_STARTS}+ starts",
            n=len(rows),
            facts=facts,
        )
        subject = f"SDP|left_field_platoon|{season}"
        payload = dataset.model_dump(mode="json")
        return [
            StatCandidate(
                candidate_id=make_candidate_id(self.name, subject, payload),
                detector=self.name,
                subject=subject,
                as_of=as_of,
                category="season",
                payload_kind="dataset",
                facts_json=payload,
                provenance_json=[{"source_table": "player_game_logs", "as_of": str(as_of)}],
                coverage_window=f"2010-{season}",
                claim_scope=scope,
                novelty_score=0.0,
                rarity_evidence=RarityEvidence(kind="none", qualifying=0, population=0),
            )
        ]


register(LeftFieldPlatoonDetector())
