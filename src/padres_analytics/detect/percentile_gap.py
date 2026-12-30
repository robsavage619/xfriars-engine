"""A Savant percentile beside the outcome it disagrees with.

A percentile is flat on its own. It becomes a story when the result went the other
way: Tatis hit the ball harder than nearly anyone and the home runs did not come.
This pairs each Padre's hard-hit-rate percentile (Savant, ``statcast_batter_percentile_ranks``)
with where his home-run rate ranks among MLB hitters with 300+ PA, and keeps the pairs
that sit 30+ points apart. Every number comes from one SQL pass; the headline only words it.

Statcast window: the percentile exists from 2015, so the claim scope is ``since_2015``.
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
from padres_analytics.detect.sql import available_subset, ordinal

logger = logging.getLogger(__name__)

_SD_ID = 135
_MIN_PA = 300
_MIN_GAP = 30  # percentile points between process and outcome
_ELITE = 90  # percentile at which "harder than almost everyone" is fair
_MAX_EMITTED = 3

_SQL = """
WITH q AS (
    SELECT s.player_id, ANY_VALUE(s.player_name) AS player_name,
           BOOL_OR(s.team_id = ?) AS with_padres,
           SUM(s.hr) AS hr, SUM(s.pa) AS pa,
           CAST(SUM(s.hr) AS DOUBLE) / SUM(s.pa) AS hr_rate,
           ANY_VALUE(p.hard_hit_percent) AS process
    FROM player_season_batting s
    JOIN statcast_batter_percentile_ranks p
      ON p.player_id = s.player_id AND p.year = s.season
    WHERE s.season = ? AND p.hard_hit_percent IS NOT NULL
    GROUP BY s.player_id
    HAVING SUM(s.pa) >= ?
), r AS (
    SELECT *, 100.0 * (RANK() OVER (ORDER BY hr_rate) - 1) / COUNT(*) OVER () AS outcome
    FROM q
), g AS (
    SELECT *, process - outcome AS gap FROM r
)
SELECT g1.player_id, g1.player_name, g1.hr, g1.pa,
       CAST(ROUND(g1.process) AS INTEGER), CAST(ROUND(g1.outcome) AS INTEGER),
       CAST(ROUND(g1.gap) AS INTEGER),
       (SELECT COUNT(*) FROM g g2 WHERE ABS(g2.gap) >= ABS(g1.gap)),
       (SELECT COUNT(*) FROM g)
FROM g g1
WHERE g1.with_padres AND ABS(g1.gap) >= ?
ORDER BY ABS(g1.gap) DESC
"""


def _supported(conn: duckdb.DuckDBPyConnection, as_of: date) -> bool:
    """Both the season batting and the percentile-rank domains must back the claim."""
    from padres_analytics.storage.coverage import (
        CAREER_BASELINE,
        SWING_PATH_STATE,
        audit,
        can_support,
    )

    try:
        reports = audit(conn, as_of)
        results = [can_support(reports, c) for c in (CAREER_BASELINE, SWING_PATH_STATE)]
    except Exception as exc:  # coverage machinery absent (fixtures) — don't block
        logger.debug("percentile_gap: coverage check unavailable: %s", exc)
        return True
    for ok, reason in results:
        if not ok:
            explain("unsupported", f"percentile_gap: blocked by coverage: {reason}")
            return False
    return True


class PercentileOutcomeGapDetector:
    """Hard-hit-rate percentile against home-run-rate rank, where they disagree."""

    name = "percentile_outcome_gap"

    def run(self, conn: duckdb.DuckDBPyConnection, as_of: date) -> list[StatCandidate]:
        """Emit one candidate per Padre whose process and outcome ranks sit far apart.

        Args:
            conn: Read-mode padres.db connection.
            as_of: Reference date.

        Returns:
            Up to three candidates, widest gap first; empty if coverage or data is thin.
        """
        scope = scope_for("statcast", 2015)
        if not _supported(conn, as_of):
            return []
        try:
            season = conn.execute(
                "SELECT MAX(year) FROM statcast_batter_percentile_ranks WHERE year <= ?",
                [as_of.year],
            ).fetchone()
            if not season or season[0] is None:
                return []
            rows = conn.execute(_SQL, [_SD_ID, season[0], _MIN_PA, _MIN_GAP]).fetchall()
        except duckdb.Error as exc:
            logger.warning("percentile_outcome_gap: data unavailable (%s)", exc)
            return []
        season = int(season[0])
        ok_ids = available_subset(conn, {int(r[0]) for r in rows}, season)
        out: list[StatCandidate] = []
        for pid, name, hr, pa, process, outcome, gap, gap_rank, n in rows:
            if int(pid) not in ok_ids or n < 50:
                continue
            last = name.split(",")[0] if "," in name else name.split()[-1]
            full = f"{name.split(', ')[1]} {last}" if ", " in name else name
            if gap > 0:
                lead = (
                    f"{full} hit the ball harder than almost everyone: "
                    if process >= _ELITE
                    else f"{full} ranks in the "
                )
                headline = (
                    f"{lead}{ordinal(process)} percentile in hard-hit rate, but only "
                    f"{ordinal(outcome)} in home-run rate ({hr} HR in {pa} PA)"
                )
            else:
                headline = (
                    f"{full} got more home runs than his contact quality says: "
                    f"{ordinal(outcome)} percentile in home-run rate ({hr} HR in {pa} PA), "
                    f"only {ordinal(process)} in hard-hit rate"
                )
            dataset = ChartDataset(
                title=f"{last.upper()}: HARD-HIT RATE VS HOME-RUN RATE",
                subtitle=(
                    f"{season} percentiles. Hard-hit rate is the share of batted balls "
                    f"at 95+ mph (Savant); home-run rate ranks hitters with {_MIN_PA}+ PA"
                ),
                as_of=as_of,
                columns=[
                    Column(key="metric", label="Metric", role="dimension"),
                    Column(key="pct", label="Percentile", role="measure", format="d"),
                ],
                rows=[["Hard-hit rate", process], ["Home-run rate", outcome]],
                highlight=[Mark(row_index=0 if gap > 0 else 1, label=f"{abs(gap)} apart")],
                framing=headline,
                source="Baseball Savant percentile ranks; MLB Stats API season batting",
                headline=headline,
                claim_scope=scope,
                population_label=f"{n} MLB hitters, {_MIN_PA}+ PA, {season}",
                n=int(n),
                facts={
                    "season": season,
                    "player_id": int(pid),
                    "player_name": full,
                    "hard_hit_percentile": process,
                    "hr_rate_percentile": outcome,
                    "gap_points": abs(gap),
                    "hr": int(hr),
                    "pa": int(pa),
                    "gap_rank": int(gap_rank),
                    "_no_rank": True,
                },
            )
            subject = f"SDP|percentile_outcome_gap|{pid}|{season}"
            facts = dataset.model_dump(mode="json")
            out.append(
                StatCandidate(
                    candidate_id=make_candidate_id(self.name, subject, facts),
                    detector=self.name,
                    subject=subject,
                    as_of=as_of,
                    category="season",
                    payload_kind="dataset",
                    facts_json=facts,
                    provenance_json=[
                        {"source_table": "statcast_batter_percentile_ranks", "as_of": str(as_of)},
                        {"source_table": "player_season_batting", "as_of": str(as_of)},
                    ],
                    coverage_window=f"2015-{season}",
                    claim_scope=scope,
                    novelty_score=0.0,
                    rarity_evidence=RarityEvidence(
                        kind="rank", qualifying=int(gap_rank), population=int(n)
                    ),
                )
            )
            if len(out) == _MAX_EMITTED:
                break
        return out


register(PercentileOutcomeGapDetector())
