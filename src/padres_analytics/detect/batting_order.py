"""Who hit second, and how that changed at a fixed date.

The second slot was a live question all year, so this counts starts in it, per hitter,
before and after a cutoff date (June 20, fixed in advance, not found by scanning for the
biggest swing). Counts only: no verdict on whether the change helped. Hitters not shown,
including those not available now (injured list), are folded into an "others" count so
the totals still add up to the games played. Lineups are the stored boxscore starters;
the gate requires a nine-man lineup for every Padres game.
"""

from __future__ import annotations

import logging
from datetime import date

import duckdb

from padres_analytics.detect.base import register
from padres_analytics.detect.candidates import (
    ChartDataset,
    Column,
    Mark,
    RarityEvidence,
    StatCandidate,
    make_candidate_id,
)
from padres_analytics.detect.left_field import _complete, _supported
from padres_analytics.detect.offseason import scope_for
from padres_analytics.detect.sql import available_subset

logger = logging.getLogger(__name__)

SLOT = 2
CUTOFF = date(2026, 6, 20)
_SHOWN = 5

_SQL = """
SELECT l.player_id, ANY_VALUE(b.player_name),
       COUNT(*) FILTER (WHERE l.game_date < ?) AS before,
       COUNT(*) FILTER (WHERE l.game_date >= ?) AS after
FROM player_game_logs l
LEFT JOIN (SELECT player_id, ANY_VALUE(player_name) AS player_name
           FROM player_season_batting WHERE season = ? GROUP BY player_id) b
       ON b.player_id = l.player_id
WHERE l.group_type = 'lineup' AND EXTRACT(YEAR FROM l.game_date) = ?
  AND CAST(json_extract_string(l.stats_json, '$.slot') AS INTEGER) = ?
GROUP BY l.player_id
ORDER BY COUNT(*) DESC, l.player_id
"""

_GAMES_SQL = """
SELECT COUNT(DISTINCT game_pk) FILTER (WHERE game_date < ?),
       COUNT(DISTINCT game_pk) FILTER (WHERE game_date >= ?)
FROM player_game_logs
WHERE group_type = 'lineup' AND EXTRACT(YEAR FROM game_date) = ?
"""


def _last(name: str) -> str:
    parts = [w for w in name.split() if w.rstrip(".").lower() not in ("jr", "sr", "ii", "iii")]
    return parts[-1].lower()


class SecondSlotDetector:
    """Starts in the second batting slot before and after the cutoff."""

    name = "batting_order_second"

    def run(self, conn: duckdb.DuckDBPyConnection, as_of: date) -> list[StatCandidate]:
        """Emit one table of second-slot starts, before and after the cutoff.

        Args:
            conn: Read-mode padres.db connection.
            as_of: Reference date.

        Returns:
            One candidate; empty when coverage or lineups are incomplete, or the cutoff
            splits the season into an empty half.
        """
        scope = scope_for("mlb_api", 2010)
        if not _supported(conn, as_of):
            return []
        try:
            row = conn.execute("SELECT EXTRACT(YEAR FROM MAX(game_date)) FROM game_box").fetchone()
            if not row or row[0] is None:
                return []
            season = int(row[0])
            if season != CUTOFF.year or not _complete(conn, season):
                return []
            rows = conn.execute(_SQL, [CUTOFF, CUTOFF, season, season, SLOT]).fetchall()
            games = conn.execute(_GAMES_SQL, [CUTOFF, CUTOFF, season]).fetchone()
            keep = available_subset(conn, {int(r[0]) for r in rows}, season)
        except duckdb.Error as exc:
            logger.warning("batting_order_second: data unavailable (%s)", exc)
            return []
        if not games or not games[0] or not games[1]:
            return []
        g_before, g_after = int(games[0]), int(games[1])
        shown = [r for r in rows if int(r[0]) in keep][:_SHOWN]
        if len(shown) < 2:
            return []
        shown_ids = {int(r[0]) for r in shown}
        o_before = sum(int(r[2]) for r in rows if int(r[0]) not in shown_ids)
        o_after = sum(int(r[3]) for r in rows if int(r[0]) not in shown_ids)

        swing = sorted(shown, key=lambda r: -abs(int(r[2]) / g_before - int(r[3]) / g_after))
        a, b = swing[0], swing[1]
        day = f"{CUTOFF:%B} {CUTOFF.day}"
        headline = (
            f"{a[1]} hit second in {a[2]} of the Padres' first {g_before} games and "
            f"{a[3]} of the {g_after} since {day}; {b[1]} in {b[2]} and {b[3]}"
        )
        facts: dict[str, float | int | str] = {
            "season": season,
            "games_before": g_before,
            "games_after": g_after,
            "cutoff": f"{CUTOFF:%B} {CUTOFF.day}",
            "others_before": o_before,
            "others_after": o_after,
        }
        for r in shown:
            k = _last(str(r[1]))
            facts[f"{k}_second_before"] = int(r[2])
            facts[f"{k}_second_after"] = int(r[3])
        table = [[str(r[1]), int(r[2]), int(r[3])] for r in shown]
        table.append(["All others", o_before, o_after])
        dataset = ChartDataset(
            title="WHO HIT SECOND",
            subtitle=(
                f"{season} regular season, starts in the second batting slot. Before and "
                f"after {day}, a date fixed in advance. Players not shown, including those "
                f"on the injured list, are counted under all others"
            ),
            as_of=as_of,
            columns=[
                Column(key="player", label="Player", role="dimension"),
                Column(key="before", label=f"Before {day}", role="measure", format="d"),
                Column(key="after", label=f"Since {day}", role="measure", format="d"),
            ],
            rows=table,
            highlight=[Mark(row_index=shown.index(a), label=str(a[1]))],
            framing=headline,
            source="MLB Stats API boxscores",
            headline=headline,
            claim_scope=scope,
            population_label=f"{g_before + g_after} games",
            n=g_before + g_after,
            facts=facts,
        )
        subject = f"SDP|batting_order_second|{season}"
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


register(SecondSlotDetector())
