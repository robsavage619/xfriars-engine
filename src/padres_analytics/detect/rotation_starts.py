"""Who started, how deep, and on how much rest, before and after a fixed date.

"Is the rotation finished" was a live question, so this counts starts per pitcher before
and after a cutoff (June 20, fixed in advance, not found by scanning for the biggest
swing), with innings per start and days of rest between a pitcher's starts. Counts only:
no verdict on whether the rotation held up. Pitchers not available now (injured list)
are folded into an "others" count so the totals still add up to the games played. The
gate requires exactly one stored starter for every Padres game.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import date
from itertools import pairwise

import duckdb

from padres_analytics.detect.base import explain, register
from padres_analytics.detect.batting_order import CUTOFF
from padres_analytics.detect.candidates import (
    ChartDataset,
    Column,
    Mark,
    RarityEvidence,
    StatCandidate,
    make_candidate_id,
)
from padres_analytics.detect.left_field import _supported
from padres_analytics.detect.offseason import scope_for
from padres_analytics.detect.sql import available_subset

logger = logging.getLogger(__name__)

_SD_ID = 135
_SHOWN = 5
_SHORT_OUTS = 6  # a start of two innings or fewer: an opener or an early exit

_STARTS_SQL = """
SELECT l.game_pk, l.player_id, l.game_date,
       CAST(json_extract_string(l.stats_json, '$.outs') AS INTEGER)
FROM player_game_logs l
WHERE l.group_type = 'pitching' AND l.team_id = ?
  AND EXTRACT(YEAR FROM l.game_date) = ?
  AND CAST(json_extract_string(l.stats_json, '$.gamesStarted') AS INTEGER) = 1
ORDER BY l.game_date, l.game_pk
"""

_COMPLETE_SQL = """
SELECT COUNT(*) FILTER (WHERE n <> 1), COUNT(*) FROM (
    SELECT g.game_pk, COUNT(l.player_id) FILTER (
        WHERE CAST(json_extract_string(l.stats_json, '$.gamesStarted') AS INTEGER) = 1
    ) AS n
    FROM game_box g
    LEFT JOIN player_game_logs l
           ON l.game_pk = g.game_pk AND l.group_type = 'pitching' AND l.team_id = ?
    WHERE EXTRACT(YEAR FROM g.game_date) = ? AND (g.home_team_id = ? OR g.away_team_id = ?)
    GROUP BY g.game_pk
)
"""

_NAME_SQL = (
    "SELECT player_id, ANY_VALUE(player_name) FROM player_season_pitching "
    "WHERE season = ? GROUP BY player_id"
)


def _complete(conn: duckdb.DuckDBPyConnection, season: int) -> bool:
    """Every stored Padres game must have exactly one starter, or the counts would be off."""
    short, total = conn.execute(_COMPLETE_SQL, [_SD_ID, season, _SD_ID, _SD_ID]).fetchone() or (
        0,
        0,
    )
    if not total or short:
        logger.info("rotation_starts: starters incomplete (%s of %s games off)", short, total)
        return False
    return True


def _last(name: str) -> str:
    parts = [w for w in name.split() if w.rstrip(".").lower() not in ("jr", "sr", "ii", "iii")]
    return parts[-1].lower()


class RotationStartsDetector:
    """Starts, innings per start and rest, before and after the cutoff."""

    name = "rotation_starts"

    def run(self, conn: duckdb.DuckDBPyConnection, as_of: date) -> list[StatCandidate]:
        """Emit one table of starts per starter, before and after the cutoff.

        Args:
            conn: Read-mode padres.db connection.
            as_of: Reference date.

        Returns:
            One candidate; empty when coverage or starter rows are incomplete, or the
            cutoff leaves one half empty.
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
            starts = conn.execute(_STARTS_SQL, [_SD_ID, season]).fetchall()
            names = {int(p): str(n) for p, n in conn.execute(_NAME_SQL, [season]).fetchall()}
            keep = available_subset(conn, {int(r[1]) for r in starts}, season)
        except duckdb.Error as exc:
            logger.warning("rotation_starts: data unavailable (%s)", exc)
            return []

        g_before = sum(1 for r in starts if r[2] < CUTOFF)
        g_after = len(starts) - g_before
        if not g_before or not g_after:
            return []

        real = starts
        short = [r for r in starts if int(r[3] or 0) <= _SHORT_OUTS]
        short_before = sum(1 for r in short if r[2] < CUTOFF)
        short_after = len(short) - short_before
        by: dict[int, list[tuple[date, int]]] = defaultdict(list)
        for _pk, pid, day, outs in real:
            by[int(pid)].append((day, int(outs or 0)))

        def summary(pid: int) -> tuple[int, int, float, float | None, float | None]:
            games = by[pid]
            before = sum(1 for d, _ in games if d < CUTOFF)
            ip = sum(o for _, o in games) / 3 / len(games)
            pairs = [(b[0], (b[0] - a[0]).days - 1) for a, b in pairwise(games)]

            def mean(gaps: list[int]) -> float | None:
                return round(sum(gaps) / len(gaps), 1) if gaps else None

            return (
                before,
                len(games) - before,
                round(ip, 1),
                mean([g for d, g in pairs if d < CUTOFF]),
                mean([g for d, g in pairs if d >= CUTOFF]),
            )

        ranked = sorted((p for p in by if p in keep and p in names), key=lambda p: -len(by[p]))
        shown = ranked[:_SHOWN]
        if len(shown) < 2:
            explain("unsupported", "rotation_starts: fewer than two starters have a season line")
            return []
        shown_set = set(shown)
        o_before = sum(1 for r in real if int(r[1]) not in shown_set and r[2] < CUTOFF)
        o_after = sum(1 for r in real if int(r[1]) not in shown_set and r[2] >= CUTOFF)

        lead_b = max(ranked, key=lambda p: summary(p)[0])
        lead_a = max(ranked, key=lambda p: summary(p)[1])
        day = f"{CUTOFF:%B} {CUTOFF.day}"
        headline = (
            f"{names[lead_b]} made the most Padres starts before {day}, {summary(lead_b)[0]} "
            f"of {g_before}; since, {names[lead_a]}, {summary(lead_a)[1]} of {g_after}"
        )
        facts: dict[str, float | int | str] = {
            "season": season,
            "games_before": g_before,
            "games_after": g_after,
            "cutoff": day,
            "others_before": o_before,
            "others_after": o_after,
            "short_starts_before": short_before,
            "short_starts_after": short_after,
        }
        table: list[list[str | int | float | None]] = []
        for pid in shown:
            b, a, ip, rest_b, rest_a = summary(pid)
            k = _last(names[pid])
            facts[f"{k}_starts_before"] = b
            facts[f"{k}_starts_after"] = a
            facts[f"{k}_ip_per_start"] = ip
            if rest_b is not None:
                facts[f"{k}_rest_before"] = rest_b
            if rest_a is not None:
                facts[f"{k}_rest_after"] = rest_a
            table.append(
                [
                    names[pid],
                    b,
                    a,
                    ip,
                    "n/a" if rest_b is None else rest_b,
                    "n/a" if rest_a is None else rest_a,
                ]
            )
        table.append(["All other starters", o_before, o_after, "n/a", "n/a", "n/a"])

        dataset = ChartDataset(
            title="WHO STARTED",
            subtitle=(
                f"{season} regular season, games started. Before and after {day}, a date "
                f"fixed in advance. A start is the pitcher the boxscore lists as starting; "
                f"{short_before} starts before and {short_after} since lasted {_SHORT_OUTS // 3} "
                f"innings or fewer (openers and early exits) and are included. Innings per "
                f"start cover the whole season. Days of rest are the full "
                f"days between a pitcher's starts, dated by the later start. Pitchers not shown, "
                f"including those on the injured list, are counted under all other starters"
            ),
            as_of=as_of,
            columns=[
                Column(key="player", label="Starter", role="dimension"),
                Column(key="before", label=f"Starts before {day}", role="measure", format="d"),
                Column(key="after", label=f"Starts since {day}", role="measure", format="d"),
                Column(key="ip", label="Innings per start", role="measure", format=".1f"),
                Column(key="rest_b", label=f"Rest before {day}", role="measure", format=".1f"),
                Column(key="rest_a", label=f"Rest since {day}", role="measure", format=".1f"),
            ],
            rows=table,
            highlight=[Mark(row_index=shown.index(lead_a), label=names[lead_a])]
            if lead_a in shown_set
            else [],
            framing=headline,
            source="MLB Stats API boxscores",
            headline=headline,
            claim_scope=scope,
            population_label=f"{g_before + g_after} games",
            n=g_before + g_after,
            facts=facts,
        )
        subject = f"SDP|rotation_starts|{season}"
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


register(RotationStartsDetector())
