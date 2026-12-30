"""Ghost comparison: a current Padre beside the Padres who stood where he stands, at his age.

The angle is "who was he next to?" rather than "how rare is he?". For each Padre who
played last season, this sums franchise-only bWAR through the same age (season minus
birth year) for every player in club history since 1969, ranks him, and names the
Padre just ahead of him. Tatis through 27 against Peavy and Gwynn is a lineage, not a
percentile. bWAR is stored (``hist.bwar_player_seasons``, window 1871+), so "ever" is
bounded by the franchise's own founding, 1969.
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

_FRANCHISE_FOUNDED = 1969
_MIN_WAR = 5.0  # a lineage needs a career worth naming
_MAX_RANK = 3
_SHOWN = 4

_SQL = """
WITH seasons AS (
    SELECT mlb_id, ANY_VALUE(name_common) AS name, year_id, SUM(war) AS war
    FROM hist.bwar_player_seasons
    WHERE team_id = 'SDP' AND war IS NOT NULL AND year_id >= ?
    GROUP BY mlb_id, year_id
), aged AS (
    SELECT s.*, s.year_id - YEAR(p.birth_date) AS age
    FROM seasons s JOIN hist.mlb_people p ON p.mlb_player_id = s.mlb_id
    WHERE p.birth_date IS NOT NULL
), cur AS (
    SELECT mlb_id, MAX(age) AS age FROM aged WHERE year_id = ? GROUP BY mlb_id
), cmp AS (
    SELECT c.mlb_id AS focal, c.age AS age, a.mlb_id AS other, ANY_VALUE(a.name) AS name,
           ROUND(SUM(a.war), 1) AS total
    FROM cur c JOIN aged a ON a.age <= c.age
    GROUP BY c.mlb_id, c.age, a.mlb_id
), ranked AS (
    SELECT *, RANK() OVER (PARTITION BY focal ORDER BY total DESC) AS rk,
           COUNT(*) OVER (PARTITION BY focal) AS n
    FROM cmp
)
SELECT focal, age, other, name, total, rk, n FROM ranked
WHERE focal IN (SELECT focal FROM ranked WHERE other = focal AND rk <= ? AND total >= ?)
  AND rk <= ?
ORDER BY focal, rk, name
"""


_SERIES_SQL = """
WITH seasons AS (
    SELECT mlb_id, year_id, SUM(war) AS war
    FROM hist.bwar_player_seasons
    WHERE team_id = 'SDP' AND war IS NOT NULL AND year_id >= ?
    GROUP BY mlb_id, year_id
), aged AS (
    SELECT s.mlb_id, s.war, s.year_id - YEAR(p.birth_date) AS age
    FROM seasons s JOIN hist.mlb_people p ON p.mlb_player_id = s.mlb_id
    WHERE p.birth_date IS NOT NULL
)
SELECT mlb_id, age, ROUND(SUM(war) OVER (PARTITION BY mlb_id ORDER BY age), 1)
FROM aged WHERE mlb_id IN (SELECT UNNEST(?::INTEGER[]))
QUALIFY age <= ?
ORDER BY mlb_id, age
"""


def _supported(conn: duckdb.DuckDBPyConnection, as_of: date) -> bool:
    """Franchise bWAR must be present and current."""
    from padres_analytics.storage.coverage import FRANCHISE_WAR_BY_AGE, audit, can_support

    try:
        ok, reason = can_support(audit(conn, as_of), FRANCHISE_WAR_BY_AGE)
    except Exception as exc:  # coverage machinery absent (fixtures) — don't block
        logger.debug("ghosts: coverage check unavailable: %s", exc)
        return True
    if not ok:
        explain("unsupported", f"ghosts: blocked by coverage: {reason}")
    return ok


class AgeGhostDetector:
    """A current Padre's franchise bWAR through his age, against the Padres before him."""

    name = "age_ghost"

    def run(self, conn: duckdb.DuckDBPyConnection, as_of: date) -> list[StatCandidate]:
        """Emit one lineage per Padre who ranks in the club's top three at his age.

        Args:
            conn: Read-mode padres.db connection with hist attached.
            as_of: Reference date.

        Returns:
            Candidates ordered by rank; empty when bWAR is unsupported or thin.
        """
        scope_for("bwar", _FRANCHISE_FOUNDED)  # refuses a window the source cannot back
        if not _supported(conn, as_of):
            return []
        try:
            season_row = conn.execute(
                "SELECT MAX(year_id) FROM hist.bwar_player_seasons WHERE team_id = 'SDP'"
            ).fetchone()
            if not season_row or season_row[0] is None:
                return []
            season = int(season_row[0])
            rows = conn.execute(
                _SQL, [_FRANCHISE_FOUNDED, season, _MAX_RANK, _MIN_WAR, _SHOWN]
            ).fetchall()
        except duckdb.Error as exc:
            logger.warning("age_ghost: bWAR unavailable (%s)", exc)
            return []

        by_focal: dict[int, list[tuple]] = {}
        for r in rows:
            by_focal.setdefault(int(r[0]), []).append(r)
        keep = available_subset(conn, set(by_focal), season)
        out: list[StatCandidate] = []
        for focal, board in by_focal.items():
            if focal not in keep:
                continue
            me = next(r for r in board if r[2] == focal)
            age, name, total, rank, n = int(me[1]), me[3], me[4], int(me[5]), int(me[6])
            ahead = [r for r in board if r[5] < rank and r[2] != focal]
            if rank == 1:
                runner = next((r for r in board if r[2] != focal), None)
                headline = (
                    f"Through his age-{age} season, {name} has {total} bWAR as a Padre, "
                    f"more than any Padre at that age"
                    + (f"; {runner[3]} is next at {runner[4]}" if runner else "")
                )
            else:
                names = " and ".join(r[3] for r in ahead[:2])
                headline = (
                    f"Through his age-{age} season, {name} has {total} bWAR as a Padre, "
                    f"the {ordinal(rank)}-most at that age in club history, behind {names}"
                )
            dataset = ChartDataset(
                title=f"{name.upper()} THROUGH AGE {age}",
                subtitle=(
                    f"Baseball Reference WAR as a Padre only, through each player's age-{age} "
                    f"season (season minus birth year), club history since {_FRANCHISE_FOUNDED}"
                ),
                as_of=as_of,
                columns=[
                    Column(key="player", label="Player", role="dimension"),
                    Column(key="war", label="bWAR", role="measure", format=".1f"),
                ],
                rows=[[r[3], float(r[4])] for r in board],
                highlight=[
                    Mark(
                        row_index=next(i for i, r in enumerate(board) if r[2] == focal), label=name
                    )
                ],
                framing=headline,
                source="Baseball Reference WAR (bWAR)",
                headline=headline,
                claim_scope=f"since_{_FRANCHISE_FOUNDED}",
                population_label=f"{n} Padres with a season through age {age}",
                n=n,
                facts={
                    "season": season,
                    "player_id": focal,
                    "player_name": name,
                    "age": age,
                    "franchise_bwar": float(total),
                    "age_rank": rank,
                    "compared_with": n,
                    "_no_rank": True,
                },
            )
            subject = f"SDP|age_ghost|{focal}|{season}"
            facts = dataset.model_dump(mode="json")
            running: dict[int, list[list[float]]] = {}
            for pid, a, cum in conn.execute(
                _SERIES_SQL, [_FRANCHISE_FOUNDED, [int(r[2]) for r in board], age]
            ).fetchall():
                running.setdefault(int(pid), []).append([int(a), float(cum)])
            facts["series"] = [
                {"player": r[3], "player_id": int(r[2]), "points": running.get(int(r[2]), [])}
                for r in board
            ]
            out.append(
                StatCandidate(
                    candidate_id=make_candidate_id(self.name, subject, facts),
                    detector=self.name,
                    subject=subject,
                    as_of=as_of,
                    category="franchise",
                    payload_kind="dataset",
                    facts_json=facts,
                    provenance_json=[{"source_table": "bwar_player_seasons", "as_of": str(as_of)}],
                    coverage_window=f"{_FRANCHISE_FOUNDED}-{season}",
                    claim_scope=f"since_{_FRANCHISE_FOUNDED}",
                    novelty_score=0.0,
                    rarity_evidence=RarityEvidence(kind="rank", qualifying=rank, population=n),
                )
            )
        return sorted(out, key=lambda c: c.facts_json["facts"]["age_rank"])


register(AgeGhostDetector())
