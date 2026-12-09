"""Trade / deadline-history engine — real Padres transaction history.

Runs on the real historical trade data (hist.trade_player_unified), not the
simulated 2026 universe. Surfaces deadline-timely context: how active the
Padres have been at recent deadlines and who they brought in.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import date, timedelta
from typing import TYPE_CHECKING

from padres_analytics.detect.base import register
from padres_analytics.detect.candidates import (
    ChartDataset,
    Column,
    Mark,
    RarityEvidence,
    StatCandidate,
    make_candidate_id,
)

if TYPE_CHECKING:
    import duckdb

logger = logging.getLogger(__name__)

_SD_BREF = "SDP"
_YEARS_SHOWN = 8
_WINDOW_DAYS = 30  # acquisitions in the 30 days up to and including the deadline

# Non-waiver trade deadline by season. Calendar July misses the years it fell in
# August (2016, 2020, 2022, 2023, 2026), so each season is windowed on its own date.
# Sources: MLB.com and MLBTradeRumors for 2016, 2024-26; 2020-23 match the busiest
# trade day of each season in hist.trade_movements. 2017-19 were Jul 31 (2019 ended waivers).
_DEADLINES: dict[int, date] = {
    **{y: date(y, 7, 31) for y in (*range(2010, 2016), 2017, 2018, 2019, 2025)},
    2016: date(2016, 8, 1),
    2020: date(2020, 8, 31),
    2021: date(2021, 7, 30),
    2022: date(2022, 8, 2),
    2023: date(2023, 8, 1),
    2024: date(2024, 7, 30),
    2026: date(2026, 8, 3),
}


def _deadline_adds(conn: duckdb.DuckDBPyConnection, as_of: date) -> dict[int, list[str]]:
    """Players the Padres acquired in the window before each completed deadline.

    Args:
        conn: Connection with ``hist`` attached.
        as_of: Reference date; a season counts only once its deadline has passed.

    Returns:
        Player names by season, in acquisition order, for the latest completed deadlines
        (seasons with no acquisition map to an empty list).
    """
    rows = conn.execute(
        """
        SELECT trade_season, date, player_name FROM hist.trade_player_unified
        WHERE to_team_bref = ? AND trade_season >= ? ORDER BY date, player_name
        """,
        [_SD_BREF, min(_DEADLINES)],
    ).fetchall()
    seasons = sorted((y for y, dl in _DEADLINES.items() if dl <= as_of), reverse=True)
    seasons = seasons[:_YEARS_SHOWN]
    adds: dict[int, list[str]] = defaultdict(list)
    for season, when, name in rows:
        deadline = _DEADLINES.get(season)
        if (
            deadline
            and season in seasons
            and deadline - timedelta(days=_WINDOW_DAYS) <= when <= deadline
        ):
            adds[season].append(name)
    return {y: adds[y] for y in seasons}


class DeadlineHistoryDetector:
    """Padres acquisition activity in the run-up to each trade deadline."""

    name = "deadline_history"

    def run(self, conn: duckdb.DuckDBPyConnection, as_of: date) -> list[StatCandidate]:
        """Emit a by-year deadline-additions bar with the latest haul named.

        Args:
            conn: Read-mode padres.db connection with hist attached.
            as_of: Reference date.

        Returns:
            A single-element list, or empty if trade history is unavailable.
        """
        try:
            adds = _deadline_adds(conn, as_of)
        except Exception as exc:
            logger.warning("deadline_history: trade data unavailable (%s)", exc)
            return []
        if sum(1 for names in adds.values() if names) < 3:
            return []

        # Most recent completed deadline with a haul + the players brought in (for the headline).
        latest_year = next(y for y in adds if adds[y])
        names = adds[latest_year]
        latest_n = len(names)
        named = ", ".join(names[:3]) + ("…" if len(names) > 3 else "")
        pending = as_of.year not in adds and as_of.year in _DEADLINES
        outlook = (
            f" — A.J. Preller's track record ahead of the {as_of.year} deadline" if pending else ""
        )
        headline = (
            f"The Padres added {latest_n} players at the {latest_year} deadline ({named}){outlook}"
        )
        counts = [(y, len(adds[y])) for y in adds]

        # Oldest-first for a left-to-right time read; highlight the latest year.
        ordered = list(reversed(counts))
        rows: list[list[str | int | float | None]] = [
            [str(yr), int(n), "; ".join(adds[yr]), f"{_DEADLINES[yr]:%b} {_DEADLINES[yr].day}"]
            for yr, n in ordered
        ]
        highlight = [Mark(row_index=len(ordered) - 1, label=str(latest_year))]

        dataset = ChartDataset(
            title=f"{latest_n} DEADLINE ADDITION{'' if latest_n == 1 else 'S'} IN {latest_year}",
            subtitle="Players acquired by trade on deadline day or in the 30 days before it",
            as_of=as_of,
            columns=[
                Column(key="year", label="Year", role="dimension"),
                Column(key="adds", label="Players", role="measure", format="d"),
                Column(key="players", label="Acquired", role="label"),
                Column(key="deadline", label="Deadline", role="label"),
            ],
            rows=rows,
            highlight=highlight,
            framing=headline,
            source="MLB Stats API transactions",
            headline=headline,
            claim_scope="since_2010",
            population_label="Padres pre-deadline acquisitions",
            card_hint="nameplates",
            facts={
                "latest_year": int(latest_year),
                "latest_additions": int(latest_n),
                "_no_rank": True,  # years are chronological, not a ranking
            },
        )
        # Context, not rarity: a bar per deadline year is Preller's track record,
        # and nothing here measures how unusual any one year's haul is.
        evidence = RarityEvidence(kind="none")
        subject = f"SDP|deadline_history|{as_of.year}"
        cid = make_candidate_id(self.name, subject, dataset.model_dump(mode="json"))
        return [
            StatCandidate(
                candidate_id=cid,
                detector=self.name,
                subject=subject,
                as_of=as_of,
                category="franchise",
                payload_kind="dataset",
                facts_json=dataset.model_dump(mode="json"),
                provenance_json=[{"source_table": "trade_player_unified", "as_of": str(as_of)}],
                coverage_window=f"2010-{as_of.year}",
                claim_scope="since_2010",
                novelty_score=0.0,  # overwritten by emit() from rarity_evidence
                rarity_evidence=evidence,
            )
        ]


register(DeadlineHistoryDetector())
