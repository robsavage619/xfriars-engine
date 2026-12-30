"""Division-race detector — the rivalry/standings angle casual fans engage with.

Emits one ranked bar card of the NL West with the Padres highlighted, headlined
by their games-back (or lead). Prefers the freshly-ingested ``main.standings``
(``pad ingest standings``) and falls back to the simulated ``hist.standings``.
"""

from __future__ import annotations

import logging
from datetime import date
from typing import TYPE_CHECKING

from padres_analytics.detect.base import explain, register
from padres_analytics.detect.candidates import (
    ChartDataset,
    Column,
    Mark,
    RarityEvidence,
    StatCandidate,
    make_candidate_id,
)
from padres_analytics.detect.sql import ordinal

if TYPE_CHECKING:
    import duckdb

logger = logging.getLogger(__name__)

_SD_ID = 135
# NL West by MLBAM team id → display abbreviation (robust across data sources).
_NL_WEST: dict[int, str] = {119: "LAD", 135: "SD", 109: "AZ", 137: "SF", 115: "COL"}


def _resolve_standings_table(conn: duckdb.DuckDBPyConnection) -> tuple[str, int] | None:
    """Return (qualified_table, season), preferring fresh main over simulated hist.

    Args:
        conn: Connection with hist attached.

    Returns:
        (table, season) for the most recent season with NL West rows, or None.
    """
    ids = ",".join(str(i) for i in _NL_WEST)
    for table in ("standings", "hist.standings"):
        try:
            row = conn.execute(
                f"SELECT MAX(season) FROM {table} WHERE team_id IN ({ids})"
            ).fetchone()
        except Exception:
            continue
        if row and row[0] is not None:
            return table, int(row[0])
    return None


def _games_back(leader: tuple[int, int], team: tuple[int, int]) -> float:
    """Games back of the leader: ((lead_w - w) + (l - lead_l)) / 2."""
    lw, ll = leader
    w, ls = team
    return ((lw - w) + (ls - ll)) / 2.0


class NlWestRaceDetector:
    """Ranked NL West standings card with the Padres highlighted."""

    name = "nl_west_race"

    def run(self, conn: duckdb.DuckDBPyConnection, as_of: date) -> list[StatCandidate]:
        """Emit one NL West race card from the freshest standings available.

        Args:
            conn: Read-mode padres.db connection with hist attached.
            as_of: Reference date.

        Returns:
            A single-element list, or empty if standings or the Padres are absent.
        """
        resolved = _resolve_standings_table(conn)
        if resolved is None:
            logger.debug("nl_west_race: no standings table available")
            return []
        table, year = resolved
        ids = ",".join(str(i) for i in _NL_WEST)

        try:
            rows = conn.execute(
                f"""
                SELECT team_id, wins, losses, win_pct
                FROM {table}
                WHERE season = ? AND team_id IN ({ids})
                ORDER BY win_pct DESC
                """,
                [year],
            ).fetchall()
        except Exception as exc:
            logger.warning("nl_west_race: query failed: %s", exc)
            return []

        if not rows or not any(int(r[0]) == _SD_ID for r in rows):
            return []

        leader = (int(rows[0][1]), int(rows[0][2]))
        data_rows: list[list[str | int | float | None]] = []
        highlight: list[Mark] = []
        sd_w = sd_l = 0
        sd_gb = 0.0
        for i, (tid, w, ls, wpct) in enumerate(rows):
            abbr = _NL_WEST.get(int(tid), str(tid))
            data_rows.append([f"{abbr} {int(w)}-{int(ls)}", round(float(wpct), 3)])
            if int(tid) == _SD_ID:
                highlight.append(Mark(row_index=i, label="Padres"))
                sd_w, sd_l = int(w), int(ls)
                sd_gb = _games_back(leader, (int(w), int(ls)))

        if int(rows[0][0]) == _SD_ID:
            second = rows[1] if len(rows) > 1 else None
            lead_margin = (
                _games_back((sd_w, sd_l), (int(second[1]), int(second[2]))) if second else 0.0
            )
            headline = (
                f"The Padres ({sd_w}-{sd_l}) lead the NL West by {abs(lead_margin):.1f} games"
            )
        else:
            rival = _NL_WEST.get(int(rows[0][0]), "the leader")
            headline = (
                f"The Padres ({sd_w}-{sd_l}) are {sd_gb:.1f} games back of {rival} in the NL West"
            )

        dataset = ChartDataset(
            title="NL WEST RACE",
            subtitle=f"{year} Standings · through {as_of}",
            as_of=as_of,
            columns=[
                Column(key="team", label="Team", role="dimension"),
                Column(
                    key="win_pct", label="Win%", role="measure", format=".3f", domain=(0.0, 1.0)
                ),
            ],
            rows=data_rows,
            highlight=highlight,
            framing=headline,
            source="MLB Standings",
            headline=headline,
            claim_scope=f"{year}",
            population_label="NL West",
            card_hint="bar",
            facts={
                "padres_wins": sd_w,
                "padres_losses": sd_l,
                "games_back": round(sd_gb, 1),
                "leader": _NL_WEST.get(int(rows[0][0]), str(rows[0][0])),
                "season": year,
            },
        )

        # A division position is not a statistical tail — five teams occupy five
        # slots every day. The interest here is race heat, which interest.py reads
        # off games_back in the facts dict.
        evidence = RarityEvidence(kind="none")
        subject = f"SDP|nl_west_race|{year}"
        cid = make_candidate_id(self.name, subject, dataset.model_dump(mode="json"))

        return [
            StatCandidate(
                candidate_id=cid,
                detector=self.name,
                subject=subject,
                as_of=as_of,
                category="standings",
                payload_kind="dataset",
                facts_json=dataset.model_dump(mode="json"),
                provenance_json=[{"source_table": table.replace("hist.", ""), "as_of": str(as_of)}],
                coverage_window=f"{year}-{year}",
                claim_scope=f"{year}",
                novelty_score=0.0,  # overwritten by emit() from rarity_evidence
                rarity_evidence=evidence,
            )
        ]


# Every club's running record on every game date, then its rank by win percentage.
# Equal fractions give equal doubles, so ties share a rank.
_HISTORY_SQL = """
WITH g AS (
    SELECT game_date AS d, home_team_id AS t,
           (home_score > away_score)::INT AS w, (home_score < away_score)::INT AS l
    FROM game_schedule
    WHERE season = ? AND game_type = 'R' AND status = 'F' AND home_score IS NOT NULL
      AND home_team_id IN ({ids})
    UNION ALL
    SELECT game_date, away_team_id,
           (away_score > home_score)::INT, (away_score < home_score)::INT
    FROM game_schedule
    WHERE season = ? AND game_type = 'R' AND status = 'F' AND home_score IS NOT NULL
      AND away_team_id IN ({ids})
), grid AS (
    SELECT d, t FROM (SELECT DISTINCT d FROM g) CROSS JOIN (SELECT DISTINCT t FROM g)
), daily AS (
    SELECT grid.d, grid.t, COALESCE(SUM(g.w), 0)::INT AS w, COALESCE(SUM(g.l), 0)::INT AS l
    FROM grid LEFT JOIN g ON g.d = grid.d AND g.t = grid.t GROUP BY 1, 2
), cum AS (
    SELECT d, t, SUM(w) OVER (PARTITION BY t ORDER BY d)::INT AS w,
           SUM(l) OVER (PARTITION BY t ORDER BY d)::INT AS l
    FROM daily
)
SELECT d, t, w, l, RANK() OVER (PARTITION BY d ORDER BY w / (w + l)::DOUBLE DESC) AS rk
FROM cum WHERE w + l > 0 ORDER BY d, rk, t
"""


def _short(d: date) -> str:
    return f"{d.strftime('%b')} {d.day}"


class NlWestHistoryDetector:
    """The Padres' rank in the NL West on every game date, for the standings board."""

    name = "nl_west_history"

    def run(self, conn: duckdb.DuckDBPyConnection, as_of: date) -> list[StatCandidate]:
        """Emit one season-long NL West rank card, only if it reconciles to the standings.

        Args:
            conn: Read-mode padres.db connection.
            as_of: Reference date. The card is dated by its last game, not by this.

        Returns:
            A single-element list, or empty when the schedule is missing, the Padres
            are absent, or the rebuilt records disagree with the standings table.
        """
        ids = ",".join(str(i) for i in _NL_WEST)
        try:
            season_row = conn.execute(
                f"SELECT MAX(season) FROM standings WHERE team_id IN ({ids})"
            ).fetchone()
            if not season_row or season_row[0] is None:
                return []
            season = int(season_row[0])
            series = conn.execute(_HISTORY_SQL.format(ids=ids), [season, season]).fetchall()
            table = dict(
                (
                    (int(t), (int(w), int(ls)))
                    for t, w, ls in conn.execute(
                        f"SELECT team_id, wins, losses FROM standings "
                        f"WHERE season = ? AND team_id IN ({ids})",
                        [season],
                    ).fetchall()
                )
            )
        except Exception as exc:
            logger.warning("nl_west_history: query failed: %s", exc)
            return []
        if not series or _SD_ID not in table:
            return []

        last = series[-1][0]
        final = {int(t): (int(w), int(ls), int(rk)) for d, t, w, ls, rk in series if d == last}
        rebuilt = {t: (w, ls) for t, (w, ls, _rk) in final.items()}
        if rebuilt != table:
            logger.warning(
                "nl_west_history: schedule records %s do not match standings %s", rebuilt, table
            )
            explain("unsupported", "nl_west_history: the schedule and standings records disagree")
            return []

        mine = [(d, int(rk), int(w), int(ls)) for d, t, w, ls, rk in series if int(t) == _SD_ID]
        days = {r: sum(1 for m in mine if m[1] == r) for r in range(1, len(_NL_WEST) + 1)}
        final_rank = mine[-1][1]
        modal = max(days, key=lambda r: (days[r], -r))

        leader_id = min(final, key=lambda t: (final[t][2], t))
        sd_w, sd_l, _ = final[_SD_ID]
        if final_rank == 1:
            runner = min((t for t in final if t != _SD_ID), key=lambda t: (final[t][2], t))
            gap = _games_back((sd_w, sd_l), final[runner][:2])
            ending = "in front at the end"
        else:
            gap = _games_back(final[leader_id][:2], (sd_w, sd_l))
            ending = f"{gap:g} back at the end"
        headline = f"{ordinal(modal)} for {days[modal]} days, {ending}"

        facts: dict[str, str | int | float] = {
            "season": season,
            "game_days": len(mine),
            "padres_wins": sd_w,
            "padres_losses": sd_l,
            "padres_final_rank": final_rank,
            "leader": _NL_WEST[leader_id],
            "games_back": round(gap, 1),
            "modal_rank": modal,
        }
        for r, n in days.items():
            facts[f"days_rank_{r}"] = n
        for t, (w, ls, _rk) in final.items():
            facts[f"{_NL_WEST[t].lower()}_wins"] = w
            facts[f"{_NL_WEST[t].lower()}_losses"] = ls

        firsts = [m for m in mine if m[1] == 1]
        if firsts:
            for key, m in (("lead_first", firsts[0]), ("lead_last", firsts[-1])):
                facts[f"{key}_date"] = m[0].isoformat()
                facts[f"{key}_wins"], facts[f"{key}_losses"] = m[2], m[3]
        start = len(mine) - 1
        while start > 0 and mine[start - 1][1] == final_rank:
            start -= 1
        if start > 0:
            facts["settled_date"] = mine[start][0].isoformat()
            facts["settled_wins"], facts["settled_losses"] = mine[start][2], mine[start][3]

        rows: list[list[str | int | float | None]] = [
            [d.isoformat(), _NL_WEST[int(t)], int(rk)] for d, t, _w, _l, rk in series
        ]
        sd_last_row = max(i for i, r in enumerate(rows) if r[1] == _NL_WEST[_SD_ID])
        dataset = ChartDataset(
            title=headline,
            subtitle=(
                f"NL West rank by win percentage on each game day, {_short(series[0][0])} "
                f"to {_short(last)}. {ordinal(modal)} on {days[modal]} of {len(mine)} game days; "
                f"finished {sd_w}-{sd_l}."
            ),
            as_of=last,
            columns=[
                Column(key="date", label="Date", role="temporal"),
                Column(key="team", label="Team", role="dimension"),
                Column(key="rank", label="Rank", role="rank", domain=(1.0, float(len(_NL_WEST)))),
            ],
            rows=rows,
            highlight=[Mark(row_index=sd_last_row, label="Padres")],
            framing=headline,
            source="MLB Stats API · regular season · win percentage, ties share a rank",
            headline=headline,
            claim_scope=f"{season}",
            population_label="NL West",
            card_hint="bump",
            facts=facts,
        )

        subject = f"SDP|{self.name}|{season}"
        cid = make_candidate_id(self.name, subject, dataset.model_dump(mode="json"))
        return [
            StatCandidate(
                candidate_id=cid,
                detector=self.name,
                subject=subject,
                as_of=last,
                category="standings",
                payload_kind="dataset",
                facts_json=dataset.model_dump(mode="json"),
                provenance_json=[{"source_table": "game_schedule", "as_of": str(last)}],
                coverage_window=f"{season}-{season}",
                claim_scope=f"{season}",
                novelty_score=0.0,
                rarity_evidence=RarityEvidence(kind="none"),
            )
        ]


register(NlWestRaceDetector())
register(NlWestHistoryDetector())
