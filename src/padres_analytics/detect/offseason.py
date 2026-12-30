"""Offseason lenses: season review, acquisitions, franchise history.

The in-season detectors speak in "recent stretch" and "live streak". These read a
*finished* season, or the winter that follows it, so every claim is true in
December. Every number comes from SQL; the headline only words what the rows say.

Each lens stays inside the coverage window of the table it reads (``_WINDOWS``);
``scope_for`` refuses a claim that starts before its source does, so a lens cannot
quietly promote a 2010+ API fact to "in franchise history".
"""

from __future__ import annotations

import logging
import re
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
from padres_analytics.detect.sql import ordinal

logger = logging.getLogger(__name__)

_SD_ID = 135
_SEASON_GAMES = 162
_FULL_SEASON_MIN_GAMES = 150  # drops 1994, 1995 and 2020 from win-total comparisons
_PRIOR_SEASONS_SHOWN = 8
_MIN_PRIOR_OFFSEASONS = 3
_OFFSEASON_START = (11, 1)  # free agency opens; earlier transactions are in-season

# First year each source is trustworthy for a superlative.
_WINDOWS: dict[str, int] = {
    "mlb_api": 2010,
    "statcast": 2015,
    "bwar": 1871,
    "retrosheet_transactions": 1880,
    "standings": 1990,  # hist.standings and hist.game_logs
}

_POSITION_PREFIX = re.compile(r"\b(?:RHP|LHP|1B|2B|3B|SS|LF|CF|RF|OF|DH|INF|UT|C|P)\s+")


def scope_for(source: str, start_year: int) -> str:
    """Claim-scope tag for a claim reaching back to ``start_year`` on ``source``.

    Raises:
        ValueError: If the claim starts before the source's coverage window.
    """
    floor = _WINDOWS[source]
    if start_year < floor:
        raise ValueError(f"{source} covers {floor}+, claim starts {start_year}")
    return f"since_{floor}"


def _supported(conn: duckdb.DuckDBPyConnection, as_of: date) -> bool:
    """Coverage gate for season-aggregate batting; fixtures without it pass."""
    from padres_analytics.storage.coverage import CAREER_BASELINE, audit, can_support

    try:
        ok, reason = can_support(audit(conn, as_of), CAREER_BASELINE)
    except Exception as exc:  # coverage machinery absent (fixtures) — don't block
        logger.debug("offseason: coverage check unavailable: %s", exc)
        return True
    if not ok:
        explain("unsupported", f"offseason: batting leaders blocked by coverage: {reason}")
    return ok


def _padres_record(conn: duckdb.DuckDBPyConnection) -> tuple[int, int, int] | None:
    """(season, wins, losses) of the latest *complete* Padres season, else None."""
    try:
        row = conn.execute(
            "SELECT season, wins, losses FROM standings WHERE team_id = ? "
            "ORDER BY season DESC LIMIT 1",
            [_SD_ID],
        ).fetchone()
    except Exception as exc:
        logger.warning("offseason: standings unavailable (%s)", exc)
        return None
    if not row or row[1] + row[2] < _SEASON_GAMES:
        return None
    return int(row[0]), int(row[1]), int(row[2])


def _prior_full_seasons(
    conn: duckdb.DuckDBPyConnection, season: int, floor: int
) -> list[tuple[int, int, int]]:
    """Padres (season, wins, losses) in [floor, season), full-length seasons only."""
    return [
        (int(y), int(w), int(ls))
        for y, w, ls in conn.execute(
            """
            SELECT season, wins, losses FROM hist.standings
            WHERE team_id = ? AND season >= ? AND season < ? AND wins + losses >= ?
            ORDER BY season
            """,
            [_SD_ID, floor, season, _FULL_SEASON_MIN_GAMES],
        ).fetchall()
    ]


def _candidate(
    name: str,
    subject: str,
    dataset: ChartDataset,
    as_of: date,
    *,
    category: str,
    evidence: RarityEvidence,
    source_table: str,
    coverage: str,
) -> StatCandidate:
    facts = dataset.model_dump(mode="json")
    return StatCandidate(
        candidate_id=make_candidate_id(name, subject, facts),
        detector=name,
        subject=subject,
        as_of=as_of,
        category=category,
        payload_kind="dataset",
        facts_json=facts,
        provenance_json=[{"source_table": source_table, "as_of": str(as_of)}],
        coverage_window=coverage,
        claim_scope=dataset.claim_scope,
        novelty_score=0.0,  # overwritten by emit() from rarity_evidence
        rarity_evidence=evidence,
    )


class SeasonReviewDetector:
    """The finished season: record, rank among the 30 clubs, the club's best year since."""

    name = "season_review"

    def run(self, conn: duckdb.DuckDBPyConnection, as_of: date) -> list[StatCandidate]:
        """Emit one review of the latest complete Padres season.

        Args:
            conn: Read-mode padres.db connection with hist attached.
            as_of: Reference date.

        Returns:
            A single-element list, or empty if the season is incomplete or unsupported.
        """
        rec = _padres_record(conn)
        if rec is None:
            return []
        season, wins, losses = rec
        scope = scope_for("mlb_api", _WINDOWS["mlb_api"])
        try:
            prior = _prior_full_seasons(conn, season, _WINDOWS["mlb_api"])
            gap = conn.execute(
                """
                SELECT ((l.wins - p.wins) + (p.losses - l.losses)) / 2.0
                FROM standings p JOIN standings l
                  ON l.season = p.season AND l.division_id = p.division_id
                WHERE p.team_id = ? AND p.season = ?
                ORDER BY l.win_pct DESC LIMIT 1
                """,
                [_SD_ID, season],
            ).fetchone()
            ahead, total = conn.execute(
                """
                SELECT COUNT(*) FILTER (WHERE win_pct > (
                           SELECT win_pct FROM standings WHERE team_id = ? AND season = ?)),
                       COUNT(*)
                FROM standings WHERE season = ?
                """,
                [_SD_ID, season, season],
            ).fetchone() or (0, 0)
        except Exception as exc:
            logger.warning("season_review: history unavailable (%s)", exc)
            return []
        if total < 30 or len(prior) < _MIN_PRIOR_OFFSEASONS:
            return []

        rank = int(ahead) + 1
        better = [y for y, w, _ in prior if w >= wins]
        since = (
            f"their best record since {max(better)}"
            if better
            else f"their best record since at least {_WINDOWS['mlb_api']}"
        )
        leader = None
        if _supported(conn, as_of):
            leader = conn.execute(
                """
                SELECT player_name, hr FROM player_season_batting
                WHERE team_id = ? AND season = ? ORDER BY hr DESC, pa DESC LIMIT 1
                """,
                [_SD_ID, season],
            ).fetchone()
        headline = (
            f"The Padres went {wins}-{losses} in {season}, {ordinal(rank)} of {total} "
            f"clubs by winning percentage and {since}"
        )
        games_back = float(gap[0]) if gap and gap[0] is not None else None
        if games_back is not None:
            headline += (
                f", {games_back:g} games behind the division winner"
                if games_back > 0
                else ", and won the division"
            )
        if leader and leader[1]:
            headline += f"; {leader[0]} led them with {leader[1]} HR"

        shown = prior[-_PRIOR_SEASONS_SHOWN:]
        rows: list[list[str | int | float | None]] = [
            [str(y), w, f"{w}-{ls}"] for y, w, ls in shown
        ] + [[str(season), wins, f"{wins}-{losses}"]]
        facts: dict[str, str | int | float] = {
            "season": season,
            "wins": wins,
            "losses": losses,
            "mlb_rank": rank,
            "clubs": int(total),
            "_no_rank": True,
        }
        if games_back is not None:
            facts["games_back"] = games_back
        if better:
            facts["best_since"] = max(better)
        if leader and leader[1]:
            facts["hr_leader"] = leader[0]
            facts["hr_leader_hr"] = int(leader[1])
        dataset = ChartDataset(
            title=f"{wins} WINS IN {season}",
            subtitle=f"Padres regular-season record, {shown[0][0]}-{season}",
            as_of=as_of,
            columns=[
                Column(key="year", label="Year", role="dimension"),
                Column(key="wins", label="Wins", role="measure", format="d"),
                Column(key="record", label="Record", role="label"),
            ],
            rows=rows,
            highlight=[Mark(row_index=len(rows) - 1, label=str(season))],
            framing=headline,
            source="MLB Stats API standings",
            headline=headline,
            claim_scope=scope,
            population_label=f"{total} MLB clubs, {season}",
            card_hint="nameplates",
            facts=facts,
        )
        return [
            _candidate(
                self.name,
                f"SDP|season_review|{season}",
                dataset,
                as_of,
                category="season",
                evidence=RarityEvidence(kind="rank", qualifying=rank, population=int(total)),
                source_table="standings",
                coverage=f"{_WINDOWS['mlb_api']}-{season}",
            )
        ]


def _adds_from(rows: list[tuple[int, str, str]]) -> tuple[int, int, list[str]]:
    """(signings, trades, incoming names) from (transaction_id, type_code, description)."""
    signed = 0
    trades = set()
    names: list[str] = []
    for tid, code, desc in rows:
        if code == "TR":
            if tid in trades:
                continue
            trades.add(tid)
            text = re.search(r"traded (.+?) to San Diego Padres", desc)
            raw = text.group(1) if text else ""
            incoming = [raw] if " and " not in raw else re.split(r",\s*|\s+and\s+", raw)
        else:
            signed += 1
            incoming = [desc.split("signed free agent ", 1)[-1].removesuffix(".")]
        names += [_POSITION_PREFIX.sub("", n).strip() for n in incoming if n.strip()]
    return signed, len(trades), names


def _rank_by_bwar(
    conn: duckdb.DuckDBPyConnection, tx_ids: list[int], names: list[str], season: int
) -> tuple[list[str], int]:
    """Order incoming names by the just-finished season's bWAR; unrated ones go last.

    Returns:
        (names, how many have no bWAR on file). Nothing is guessed for the unrated:
        they keep transaction order after every rated name.
    """
    ids = {
        n: i
        for n, i in conn.execute(
            """
            SELECT UNNEST(player_names), UNNEST(player_ids) FROM mlb_transactions
            WHERE transaction_id IN (SELECT UNNEST(?::INTEGER[]))
            """,
            [tx_ids],
        ).fetchall()
    }
    try:
        war = dict(
            conn.execute(
                """
                SELECT mlb_id, SUM(war) FROM hist.bwar_player_seasons
                WHERE year_id = ? AND war IS NOT NULL GROUP BY mlb_id
                """,
                [season],
            ).fetchall()
        )
    except duckdb.Error as exc:
        logger.warning("offseason_acquisitions: bWAR unavailable (%s)", exc)
        war = {}
    rated = sorted((n for n in names if ids.get(n) in war), key=lambda n: -war[ids[n]])
    unrated = [n for n in names if ids.get(n) not in war]
    return [*rated, *unrated], len(unrated)


_ADDS_WHERE = """
    type_code IN ('SFA', 'TR')
    AND date BETWEEN ? AND ?
    AND NOT (type_code = 'SFA' AND description LIKE '%minor league contract%')
    AND NOT (type_code = 'TR' AND description NOT LIKE '% to San Diego Padres%')
"""


class OffseasonAcquisitionsDetector:
    """Non-minor-league additions since November 1, against the club's recent winters."""

    name = "offseason_acquisitions"

    def run(self, conn: duckdb.DuckDBPyConnection, as_of: date) -> list[StatCandidate]:
        """Emit this winter's additions with the same-dates count from earlier winters.

        Args:
            conn: Read-mode padres.db connection with hist attached.
            as_of: Reference date.

        Returns:
            A single-element list, or empty before November or with no additions.
        """
        rec = _padres_record(conn)
        if rec is None:
            return []
        season = rec[0]
        start = date(season, *_OFFSEASON_START)
        if as_of < start:
            return []
        scope = scope_for("mlb_api", _WINDOWS["mlb_api"])
        try:
            cur = conn.execute(
                f"""
                SELECT transaction_id, type_code, description FROM (
                    SELECT transaction_id, type_code, description,
                           transaction_date AS date
                    FROM mlb_transactions WHERE team_id = ?
                ) WHERE {_ADDS_WHERE} ORDER BY date, transaction_id
                """,
                [_SD_ID, start, as_of],
            ).fetchall()
            history: dict[int, int] = {}
            for y in range(_WINDOWS["mlb_api"], season):
                past = conn.execute(
                    f"""
                    SELECT transaction_id, type_code, description FROM hist.transactions
                    WHERE to_team_id = ? AND {_ADDS_WHERE}
                    """,
                    [_SD_ID, date(y, *_OFFSEASON_START), date(y, as_of.month, as_of.day)],
                ).fetchall()
                history[y] = sum(_adds_from(past)[:2])
        except Exception as exc:
            logger.warning("offseason_acquisitions: transactions unavailable (%s)", exc)
            return []

        signings, trades, names = _adds_from(cur)
        names, unrated = _rank_by_bwar(conn, [r[0] for r in cur], names, season)
        total = signings + trades
        if total == 0 or sum(1 for n in history.values() if n) < _MIN_PRIOR_OFFSEASONS:
            return []

        rank = 1 + sum(1 for n in history.values() if n > total)
        window = f"Nov 1 to {as_of:%b} {as_of.day}"
        named = ", ".join(names[:5]) + ("…" if len(names) > 5 else "")
        headline = (
            f"The Padres have added {total} players since Nov 1 "
            f"({signings} signed, {trades} by trade)"
            + (f", led by {named} (ranked by {season} bWAR)" if names else "")
            + f": {'the most' if rank == 1 else ordinal(rank) + '-most'} of the "
            f"{len(history) + 1} winters since {min(history)}"
            f" over the same dates"
        )
        rows: list[list[str | int | float | None]] = [
            [str(y), n, "same dates"] for y, n in sorted(history.items())[-_PRIOR_SEASONS_SHOWN:]
        ] + [[str(season), total, window]]
        dataset = ChartDataset(
            title=f"{total} OFFSEASON ADDITIONS",
            subtitle=f"Signings (minor-league deals excluded) and trades to San Diego, {window}",
            as_of=as_of,
            columns=[
                Column(key="winter", label="Winter", role="dimension"),
                Column(key="adds", label="Additions", role="measure", format="d"),
                Column(key="window", label="Window", role="label"),
            ],
            rows=rows,
            highlight=[Mark(row_index=len(rows) - 1, label=str(season))],
            framing=headline,
            source="MLB Stats API transactions",
            headline=headline,
            claim_scope=scope,
            population_label="Padres winters, Nov 1 to the same date",
            card_hint="nameplates",
            facts={
                "winter": season,
                "additions": total,
                "signings": signings,
                "trades": trades,
                "winter_rank": rank,
                "names_ranked_by": f"{season} bWAR (Baseball Reference, {_WINDOWS['bwar']}+)",
                "names_without_bwar": unrated,
                "_no_rank": True,
            },
        )
        return [
            _candidate(
                self.name,
                f"SDP|offseason_acquisitions|{season}",
                dataset,
                as_of,
                category="season",
                evidence=RarityEvidence(kind="rank", qualifying=rank, population=len(history) + 1),
                source_table="mlb_transactions",
                coverage=f"{_WINDOWS['mlb_api']}-{as_of.year}",
            )
        ]


class FranchiseHistoryDetector:
    """The finished season against every full Padres season in the standings window."""

    name = "franchise_history"

    def run(self, conn: duckdb.DuckDBPyConnection, as_of: date) -> list[StatCandidate]:
        """Emit the season's place among full Padres seasons since 1990.

        Args:
            conn: Read-mode padres.db connection with hist attached.
            as_of: Reference date.

        Returns:
            A single-element list, or empty if the season is incomplete or history thin.
        """
        rec = _padres_record(conn)
        if rec is None:
            return []
        season, wins, losses = rec
        first = _WINDOWS["standings"]
        scope = scope_for("standings", first)
        try:
            prior = _prior_full_seasons(conn, season, first)
        except Exception as exc:
            logger.warning("franchise_history: standings unavailable (%s)", exc)
            return []
        if len(prior) < 10:
            return []

        every = sorted([*prior, (season, wins, losses)], key=lambda r: (-r[1], -r[0]))
        rank = 1 + sum(1 for _, w, _ in prior if w > wins)
        earlier = [y for y, w, _ in prior if w >= wins]
        tail = (
            f"; the last Padres team to win at least that many was {max(earlier)}"
            if earlier
            else f"; no Padres team since {first} has won more"
        )
        best_year, best_wins, _ = every[0]
        record = f"; the club high is {best_wins} in {best_year}" if rank > 1 else ""
        headline = (
            f"The {season} Padres' {wins} wins are the {ordinal(rank)}-most in a full season "
            f"since {first} ({len(every)} seasons){tail}{record}"
        )
        top = every[:6]
        if all(y != season for y, _, _ in top):
            top = [*top[:5], (season, wins, losses)]
        rows: list[list[str | int | float | None]] = [[str(y), w, f"{w}-{ls}"] for y, w, ls in top]
        dataset = ChartDataset(
            title=f"{ordinal(rank).upper()}-MOST PADRES WINS SINCE {first}",
            subtitle=f"Full seasons only ({_FULL_SEASON_MIN_GAMES}+ games), {first}-{season}",
            as_of=as_of,
            columns=[
                Column(key="year", label="Year", role="dimension"),
                Column(key="wins", label="Wins", role="measure", format="d"),
                Column(key="record", label="Record", role="label"),
            ],
            rows=rows,
            highlight=[
                Mark(
                    row_index=next(i for i, r in enumerate(rows) if r[0] == str(season)),
                    label=str(season),
                )
            ],
            framing=headline,
            source="MLB standings",
            headline=headline,
            claim_scope=scope,
            population_label=f"Padres full seasons, {first}-{season}",
            card_hint="nameplates",
            facts={
                "season": season,
                "wins": wins,
                "franchise_rank": rank,
                "seasons_compared": len(every),
                "window_start": first,
            },
        )
        return [
            _candidate(
                self.name,
                f"SDP|franchise_history|{season}",
                dataset,
                as_of,
                category="franchise",
                evidence=RarityEvidence(kind="rank", qualifying=rank, population=len(every)),
                source_table="standings",
                coverage=f"{first}-{season}",
            )
        ]


_LAD_ID = 119
_NL_DIVISIONS = (203, 204, 205)  # NL West, Central, East; the AL is 200-202
_WILD_CARDS = 3

_RACE_SQL = """
WITH nl AS (
    SELECT team_id, team_name, division_id, wins, losses,
           ROW_NUMBER() OVER (PARTITION BY division_id ORDER BY wins DESC, losses) AS div_rank
    FROM standings WHERE season = ? AND division_id IN (203, 204, 205)
), wc AS (
    SELECT *, ROW_NUMBER() OVER (ORDER BY wins DESC, losses) AS wc_rank
    FROM nl WHERE div_rank > 1
)
SELECT
    (SELECT wc_rank FROM wc WHERE team_id = ?),
    (SELECT div_rank FROM nl WHERE team_id = ?),
    (SELECT team_name || '|' || wins || '|' || losses FROM wc WHERE wc_rank = ?),
    (SELECT team_name || '|' || wins || '|' || losses FROM wc WHERE wc_rank = ?),
    (SELECT wins || '|' || losses FROM nl WHERE team_id = ?)
"""


def _racers_supported(conn: duckdb.DuckDBPyConnection, as_of: date) -> bool:
    """Standings must back the division gap and wild-card read."""
    from padres_analytics.storage.coverage import STANDINGS_RACE, audit, can_support

    try:
        ok, reason = can_support(audit(conn, as_of), STANDINGS_RACE)
    except Exception as exc:  # coverage machinery absent (fixtures) — don't block
        logger.debug("dodgers_gap: coverage check unavailable: %s", exc)
        return True
    if not ok:
        explain("unsupported", f"dodgers_gap: blocked by coverage: {reason}")
    return ok


class DodgersGapDetector:
    """How far behind Los Angeles the Padres finished, and where the wild card left them."""

    name = "dodgers_gap"

    def run(self, conn: duckdb.DuckDBPyConnection, as_of: date) -> list[StatCandidate]:
        """Emit the final gap to the Dodgers and the Padres' wild-card cushion.

        Args:
            conn: Read-mode padres.db connection.
            as_of: Reference date.

        Returns:
            A single-element list, or empty if the season is unfinished, the Padres won
            the division, or standings are unsupported.
        """
        rec = _padres_record(conn)
        if rec is None or not _racers_supported(conn, as_of):
            return []
        season, wins, losses = rec
        scope = scope_for("mlb_api", _WINDOWS["mlb_api"])
        try:
            wc_rank, div_rank, last_in, first_out, lad = (
                conn.execute(
                    _RACE_SQL, [season, _SD_ID, _SD_ID, _WILD_CARDS, _WILD_CARDS + 1, _LAD_ID]
                ).fetchone()
                or (None,) * 5
            )
        except duckdb.Error as exc:
            logger.warning("dodgers_gap: standings unavailable (%s)", exc)
            return []
        if div_rank != 2 or not lad or not first_out or not last_in:
            return []  # only the "chasing Los Angeles" story; a division win is another card
        lw, ll = (int(x) for x in lad.split("|"))
        gap = ((lw - wins) + (losses - ll)) / 2
        out_name, ow, ol = first_out.split("|")
        cushion = ((wins - int(ow)) + (int(ol) - losses)) / 2
        rank = int(wc_rank) if wc_rank is not None else 0
        if 0 < rank <= _WILD_CARDS:
            tail = (
                f"and took the {'top' if rank == 1 else ordinal(rank)} wild-card spot, "
                f"{cushion:g} games clear of the first team out"
            )
        else:
            tail = f"and missed the wild card, {-cushion:g} games short of the last spot in"
        headline = f"The Padres finished {gap:g} games behind the Dodgers {tail}"
        rows: list[list[str | int | float | None]] = [
            ["Dodgers", lw, f"{lw}-{ll}"],
            ["Padres", wins, f"{wins}-{losses}"],
            [out_name, int(ow), f"{ow}-{ol}"],
        ]
        dataset = ChartDataset(
            title=f"{gap:g} GAMES BEHIND LOS ANGELES",
            subtitle=f"{season} final standings; {_WILD_CARDS} non-winners take wild cards",
            as_of=as_of,
            columns=[
                Column(key="team", label="Team", role="dimension"),
                Column(key="wins", label="Wins", role="measure", format="d"),
                Column(key="record", label="Record", role="label"),
            ],
            rows=rows,
            highlight=[Mark(row_index=1, label="Padres")],
            framing=headline,
            source="MLB Stats API standings",
            headline=headline,
            claim_scope=scope,
            population_label=f"15 NL clubs, {season}",
            facts={
                "season": season,
                "games_behind_lad": gap,
                "wild_card_rank": rank,
                "games_clear_of_first_out": cushion,
                "lad_wins": lw,
                "lad_losses": ll,
                "padres_wins": wins,
                "padres_losses": losses,
                "_no_rank": True,
            },
        )
        return [
            _candidate(
                self.name,
                f"SDP|dodgers_gap|{season}",
                dataset,
                as_of,
                category="season",
                evidence=RarityEvidence(kind="none"),
                source_table="standings",
                coverage=f"{season}",
            )
        ]


register(SeasonReviewDetector())
register(DodgersGapDetector())
register(OffseasonAcquisitionsDetector())
register(FranchiseHistoryDetector())
