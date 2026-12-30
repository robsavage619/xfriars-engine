"""One-run games: how this season's record sits against the club's own history, wound included.

A one-run game is the cheapest kind of luck to talk about and the Padres have a famous
scar here (the 2023 club went 9-23 in them). The comparison is the franchise's own
seasons since 1990, from stored game logs, so the claim is "since 1990" and names the
seasons the logs do not hold. Every count comes from SQL.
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
from padres_analytics.detect.sql import ordinal

logger = logging.getLogger(__name__)

_SD_ID = 135
_MIN_GAMES = 150  # a complete season

_HISTORY_SQL = """
SELECT season,
       SUM(CASE WHEN (home_retro = 'SDN' AND h_score > v_score)
                  OR (visitor_retro = 'SDN' AND v_score > h_score) THEN 1 ELSE 0 END),
       SUM(CASE WHEN (home_retro = 'SDN' AND h_score < v_score)
                  OR (visitor_retro = 'SDN' AND v_score < h_score) THEN 1 ELSE 0 END)
FROM games
WHERE game_type = 'regular_season' AND (home_retro = 'SDN' OR visitor_retro = 'SDN')
  AND ABS(h_score - v_score) = 1 AND season >= 1990
  AND season IN (SELECT season FROM games WHERE game_type = 'regular_season'
                 AND (home_retro = 'SDN' OR visitor_retro = 'SDN')
                 GROUP BY season HAVING COUNT(*) >= ?)
GROUP BY season
"""

_NOW_SQL = """
SELECT season,
       COALESCE(SUM(CASE WHEN ABS(home_score - away_score) = 1 AND (
           (home_team_id = ? AND home_score > away_score)
           OR (away_team_id = ? AND away_score > home_score)) THEN 1 ELSE 0 END), 0),
       COALESCE(SUM(CASE WHEN ABS(home_score - away_score) = 1 AND (
           (home_team_id = ? AND home_score < away_score)
           OR (away_team_id = ? AND away_score < home_score)) THEN 1 ELSE 0 END), 0),
       COUNT(*)
FROM game_schedule
WHERE game_type = 'R' AND status = 'F' AND home_score IS NOT NULL
  AND (home_team_id = ? OR away_team_id = ?)
GROUP BY season ORDER BY season DESC LIMIT 1
"""


def _supported(conn: duckdb.DuckDBPyConnection, as_of: date) -> bool:
    """Club game logs and this season's stored finals must both be present."""
    from padres_analytics.storage.coverage import ONE_RUN_HISTORY, TEAM_RESULTS, audit, can_support

    try:
        reports = audit(conn, as_of)
        for cap in (ONE_RUN_HISTORY, TEAM_RESULTS):
            ok, reason = can_support(reports, cap)
            if not ok:
                explain("unsupported", f"one_run_history: blocked by coverage: {reason}")
                return False
    except Exception as exc:  # coverage machinery absent (fixtures) — don't block
        logger.debug("one_run_history: coverage check unavailable: %s", exc)
    return True


class OneRunHistoryDetector:
    """This season's one-run record against every complete Padres season since 1990."""

    name = "one_run_history"

    def run(self, conn: duckdb.DuckDBPyConnection, as_of: date) -> list[StatCandidate]:
        """Emit the record, its rank by win percentage, and the club's worst season.

        Args:
            conn: Read-mode padres.db connection with hist attached.
            as_of: Reference date.

        Returns:
            One candidate; empty when coverage fails or either side has no games.
        """
        scope = scope_for("standings", 1990)
        if not _supported(conn, as_of):
            return []
        try:
            now = conn.execute(_NOW_SQL, [_SD_ID] * 6).fetchone()
            hist = conn.execute(_HISTORY_SQL, [_MIN_GAMES]).fetchall()
        except duckdb.Error as exc:
            logger.warning("one_run_history: data unavailable (%s)", exc)
            return []
        if not now or now[3] < _MIN_GAMES or not hist:
            return []
        season, w, loss = int(now[0]), int(now[1]), int(now[2])
        if w + loss == 0:
            return []
        rows = {int(s): (int(a), int(b)) for s, a, b in hist if a + b > 0 and int(s) != season}
        pct = lambda ab: ab[0] / (ab[0] + ab[1])  # noqa: E731
        ranked = sorted(rows.items(), key=lambda kv: -pct(kv[1]))
        better = sum(1 for _, ab in ranked if pct(ab) > pct((w, loss)))
        rank, n = better + 1, len(rows) + 1
        worst_season, (ww, wl) = min(rows.items(), key=lambda kv: pct(kv[1]))
        missing = sorted(set(range(1990, season)) - set(rows))
        skipped = ", ".join(str(y) for y in missing)
        headline = (
            f"The Padres are {w}-{loss} in one-run games in {season}, "
            f"{ordinal(rank)} of {n} seasons since 1990 by winning percentage; "
            f"the worst was {worst_season} at {ww}-{wl}"
        )
        dataset = ChartDataset(
            title="ONE-RUN GAMES, THE CLUB'S OWN HISTORY",
            subtitle=(
                f"Padres regular-season games decided by one run. {season} against every "
                f"complete season since 1990 the game logs hold (not counted: {skipped}, "
                f"shortened or missing)"
            ),
            as_of=as_of,
            columns=[
                Column(key="season", label="Season", role="dimension"),
                Column(key="pct", label="Win pct", role="measure", format=".3f"),
            ],
            rows=[[str(s), round(pct(ab), 3)] for s, ab in sorted(rows.items())]
            + [[str(season), round(pct((w, loss)), 3)]],
            highlight=[Mark(row_index=len(rows), label=str(season))],
            framing=headline,
            source="Club game logs and MLB Stats API final scores",
            headline=headline,
            claim_scope=scope,
            population_label=f"{n} seasons",
            n=n,
            facts={
                "season": season,
                "wins": w,
                "losses": loss,
                "rank": rank,
                "seasons_compared": n,
                "worst_season": worst_season,
                "worst_wins": ww,
                "worst_losses": wl,
                "seasons_not_counted": skipped,
                "_no_rank": True,
            },
        )
        subject = f"SDP|one_run_history|{season}"
        facts = dataset.model_dump(mode="json")
        return [
            StatCandidate(
                candidate_id=make_candidate_id(self.name, subject, facts),
                detector=self.name,
                subject=subject,
                as_of=as_of,
                category="season",
                payload_kind="dataset",
                facts_json=facts,
                provenance_json=[{"source_table": "game_logs", "as_of": str(as_of)}],
                coverage_window=f"1990-{season}",
                claim_scope=scope,
                novelty_score=0.0,
                rarity_evidence=RarityEvidence(kind="rank", qualifying=rank, population=n),
            )
        ]


register(OneRunHistoryDetector())
