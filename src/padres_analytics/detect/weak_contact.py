"""Hits on weak contact: is a hitter's count unusual among hitters with a similar workload?

A ball hit like that is "weak" when Savant's expected wOBA for it is under .250, and it
is a hit when it went for a single, double, triple or home run. Soft hits are common in
baseball, so the question is never "does he have them" but "how many, against hitters who
put a comparable number of balls in play". Peers are the hitters within 15 percent of
his rated balls in play (2026 regular season, Statcast window 2015+). Every number comes
from SQL; the detector emits only when his count is in the top tenth of his peers.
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
WEAK_XWOBA = 0.250
PEER_BAND = 0.15
MIN_PEERS = 20
MIN_BIP = 200
_TOP_SHARE = 0.10  # emit when at most this share of peers have as many weak hits

_SQL = """
WITH b AS (
    SELECT player_id, ANY_VALUE(player_name) AS name,
           GREATEST(MONTH(game_date), 4) AS m, estimated_woba AS x,
           events IN ('single', 'double', 'triple', 'home_run') AS hit
    FROM statcast_batted_balls
    WHERE season = ? AND game_type = 'R' AND estimated_woba IS NOT NULL
    GROUP BY player_id, game_date, game_pk, at_bat_number, pitch_number, estimated_woba, events
), p AS (
    SELECT player_id, ANY_VALUE(name) AS name, COUNT(*) AS bip,
           COUNT(DISTINCT m) FILTER (WHERE hit AND x < ?) AS weak_months,
           COUNT(*) FILTER (WHERE hit AND x < ?) AS weak_hits,
           COUNT(DISTINCT m) AS months
    FROM b GROUP BY player_id
), f AS (SELECT * FROM p WHERE player_id = ?)
SELECT f.name, f.bip, f.months, f.weak_months, f.weak_hits,
       COUNT(*) FILTER (WHERE p.player_id <> f.player_id
                        AND ABS(p.bip - f.bip) <= ? * f.bip),
       COUNT(*) FILTER (WHERE p.player_id <> f.player_id
                        AND ABS(p.bip - f.bip) <= ? * f.bip
                        AND p.weak_hits >= f.weak_hits),
       COUNT(*) FILTER (WHERE p.player_id <> f.player_id
                        AND ABS(p.bip - f.bip) <= ? * f.bip
                        AND p.weak_months >= f.weak_months)
FROM f CROSS JOIN p GROUP BY f.name, f.bip, f.months, f.weak_months, f.weak_hits
"""


def peer_comparison(
    conn: duckdb.DuckDBPyConnection, player_id: int, season: int
) -> dict[str, int | str] | None:
    """One hitter's weak-contact hits against peers with a similar balls-in-play count.

    Returns:
        Name, rated balls in play, months with a ball, months with a weak-contact hit,
        weak-contact hits, the peer count, and how many peers have at least as many hits
        and at least as many months; None when he has no rated balls or too few peers.
    """
    row = conn.execute(
        _SQL, [season, WEAK_XWOBA, WEAK_XWOBA, player_id, PEER_BAND, PEER_BAND, PEER_BAND]
    ).fetchone()
    if row is None or row[1] < MIN_BIP or row[5] < MIN_PEERS:
        return None
    keys = ("name", "bip", "months", "weak_months", "weak_hits", "peers")
    out: dict[str, int | str] = dict(zip(keys, row[:6], strict=True))
    out["peers_with_as_many_hits"] = int(row[6])
    out["peers_with_as_many_months"] = int(row[7])
    return out


def _supported(conn: duckdb.DuckDBPyConnection, as_of: date) -> bool:
    """Batted-ball data must be present and current (the contract's batted-ball domain)."""
    from padres_analytics.storage.coverage import CONTACT_TREND, audit, can_support

    try:
        ok, reason = can_support(audit(conn, as_of), CONTACT_TREND)
    except Exception as exc:  # coverage machinery absent (fixtures) — don't block
        logger.debug("weak_contact: coverage check unavailable: %s", exc)
        return True
    if not ok:
        explain("unsupported", f"weak_contact: blocked by coverage: {reason}")
    return ok


class WeakContactHitsDetector:
    """A Padre whose hits on weak contact stand out against hitters with his workload."""

    name = "weak_contact_hits"

    def run(self, conn: duckdb.DuckDBPyConnection, as_of: date) -> list[StatCandidate]:
        """Emit one candidate per Padre in the top tenth of his peers.

        Args:
            conn: Read-mode padres.db connection.
            as_of: Reference date.

        Returns:
            Candidates; empty when coverage fails or nobody stands out. A hitter whose
            count is ordinary among his peers is deliberately not emitted.
        """
        scope = scope_for("statcast", 2015)
        if not _supported(conn, as_of):
            return []
        try:
            season_row = conn.execute(
                "SELECT MAX(season) FROM statcast_batted_balls WHERE game_type = 'R'"
            ).fetchone()
            if not season_row or season_row[0] is None:
                return []
            season = int(season_row[0])
            ids = {
                int(r[0])
                for r in conn.execute(
                    "SELECT player_id FROM player_season_batting WHERE team_id = ? AND season = ?",
                    [_SD_ID, season],
                ).fetchall()
            }
            ids = available_subset(conn, ids, season)
            found = [(pid, peer_comparison(conn, pid, season)) for pid in sorted(ids)]
        except duckdb.Error as exc:
            logger.warning("weak_contact_hits: data unavailable (%s)", exc)
            return []

        out: list[StatCandidate] = []
        for pid, c in found:
            if c is None or int(c["peers_with_as_many_hits"]) > _TOP_SHARE * int(c["peers"]):
                continue
            name, hits, peers = str(c["name"]), int(c["weak_hits"]), int(c["peers"])
            as_many = int(c["peers_with_as_many_hits"])
            last_first, _, first = name.partition(", ")
            full = f"{first} {last_first}" if first else name
            last = last_first.split()[-1] if not first else last_first
            headline = (
                f"{full} had {hits} hits on balls that Savant rated under .250 expected wOBA; "
                + (
                    f"none of {peers} hitters with a similar number of balls in play had as many"
                    if as_many == 0
                    else f"only {as_many} of {peers} hitters with a similar number of balls in "
                    f"play had as many"
                )
            )
            dataset = ChartDataset(
                title=f"{last.upper()}: HITS ON WEAK CONTACT",
                subtitle=(
                    f"{season} regular season. Weak contact: a ball Savant's model says is "
                    f"usually worth under .250 wOBA. Peers: hitters within "
                    f"{round(PEER_BAND * 100)} percent of his balls in play"
                ),
                as_of=as_of,
                columns=[
                    Column(key="measure", label="Measure", role="dimension"),
                    Column(key="n", label="Count", role="measure", format="d"),
                ],
                rows=[["His hits on weak contact", hits], ["Peers with as many", as_many]],
                highlight=[Mark(row_index=0, label=full)],
                framing=headline,
                source="Baseball Savant Statcast batted balls",
                headline=headline,
                claim_scope=scope,
                population_label=f"{peers} peers, {season}",
                n=peers,
                facts={
                    "season": season,
                    "player_id": pid,
                    "player_name": full,
                    "balls_in_play": int(c["bip"]),
                    "months_with_a_weak_hit": int(c["weak_months"]),
                    "months_played": int(c["months"]),
                    "weak_hits": hits,
                    "peers": peers,
                    "peers_with_as_many_hits": as_many,
                    "peers_with_as_many_months": int(c["peers_with_as_many_months"]),
                    "_no_rank": True,
                },
            )
            subject = f"SDP|weak_contact_hits|{pid}|{season}"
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
                        {"source_table": "statcast_batted_balls", "as_of": str(as_of)}
                    ],
                    coverage_window=f"2015-{season}",
                    claim_scope=scope,
                    novelty_score=0.0,
                    rarity_evidence=RarityEvidence(
                        kind="rank", qualifying=as_many + 1, population=peers + 1
                    ),
                )
            )
        return out


register(WeakContactHitsDetector())
