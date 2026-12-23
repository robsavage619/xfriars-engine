"""One private page of evidence on a club's hitters, as known at the end of a day.

Joins the season-change test, the approach-and-contact reading and the watchlist without
letting any of them borrow another's standing: only the test can say a hitter changed, the
approach reading can only say it cleared its bar, and the watchlist is a reading order. A hitter
none of them settles is reported as unresolved, not left out. Nothing here is published,
queued or fed to a detector. :func:`record` keeps the page's forecasts so they can be graded.
"""

from __future__ import annotations

import hashlib
from dataclasses import asdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb

from padres_analytics.detect.linked_evidence import linked_change
from padres_analytics.detect.season_change import Shift, contact_shift, known_before, plate_shifts
from padres_analytics.detect.sql import available_roster_ids
from padres_analytics.detect.watchlist import watchlist
from padres_analytics.study.forecast_ledger import Ledger, LedgerError, saw_whole_day

MODEL_VERSION = "projection-last-season-plus-this-2"
PADRES_ID = 135
HORIZON_PA = 100
Z90 = 1.645


def conclude(cleared: list[str], approach: bool, tested: bool = True) -> str:
    """The strongest claim the evidence allows for one hitter."""
    if cleared:
        return f"possible change, check it: {', '.join(cleared)}. Cause not tested here."
    if approach:
        return "approach reading cleared its bar. No change in results shown, and none is forecast."
    if not tested:
        return "not tested: too few plate appearances to compare two stretches."
    return "unresolved: no test cleared. A change smaller than the test can see is possible."


def projection(reached: int, pa: int, known: tuple[float, float] | None) -> dict[str, float] | None:
    """On-base rate for his next plate appearances: last season shrunk, plus this season."""
    worth, rate = known or (0.0, 0.0)
    n = pa + worth
    if n <= 0:
        return None
    p = (reached + worth * rate) / n
    half = Z90 * (p * (1 - p) / n) ** 0.5
    return {"p": p, "lo": p - half, "hi": p + half} if p - half > 0 and p + half < 1 else None


def rivals(
    known: tuple[float, float] | None, on_base: Shift | None
) -> list[dict[str, float | str]]:
    """Other answers to the same question, kept so the rule's worth can be graded.

    ``after_change`` drops the games before a change the test found; with no change it is not
    listed, because it would be the projection itself.
    """
    if known is None:
        return []
    worth, rate = known
    out: list[dict[str, float | str]] = [{"name": "last_season_only", "p": rate}]
    if on_base is not None and on_base.cleared:
        p = (on_base.recent * on_base.recent_n + worth * rate) / (on_base.recent_n + worth)
        out.append({"name": "after_change", "p": p})
    return out


def evidence_gap(conn: duckdb.DuckDBPyConnection, season: int, as_of: date) -> str | None:
    """Why the game logs do not reach the end of ``as_of``, or None when they do.

    An old log looks exactly like a quiet week, so a forecast made from it would claim
    evidence it never had.
    """
    total, refreshed, missing = conn.execute(
        """
        SELECT count(*), max(ingested_at),
               count(*) FILTER (WHERE status = 'F' AND game_date <= ?
                                AND ? IN (home_team_id, away_team_id)
                                AND game_pk NOT IN (SELECT game_pk FROM player_game_batting
                                                    WHERE season = ? AND game_pk IS NOT NULL))
        FROM game_schedule WHERE season = ? AND game_type = 'R'
        """,
        [as_of, PADRES_ID, season, season],
    ).fetchone() or (0, None, 0)
    if not total:
        return f"no {season} schedule on file"
    if not saw_whole_day(refreshed, as_of):
        return f"the {season} schedule was last refreshed {refreshed}, before {as_of} was over"
    if missing:
        return f"{missing} finished games through {as_of} have no batting lines"
    return None


def hitter_packet(
    conn: duckdb.DuckDBPyConnection,
    season: int,
    as_of: date,
    *,
    prevalence: float,
    snapshot_sha256: str,
    made_at: datetime,
) -> dict[str, Any]:
    """Evidence, the claim it allows and a forecast for every available hitter.

    Args:
        conn: Read connection to the store.
        season: Season year.
        as_of: Last day of evidence allowed.
        prevalence: Assumed share of hitters who change in a season, for the watchlist only.
        snapshot_sha256: Hash of the store the evidence came from.
        made_at: The clock, with a time zone.
    """
    watch = watchlist(conn, season, as_of, prevalence=prevalence)
    place = {row["player_id"]: i for i, row in enumerate(watch["rows"], start=1)}
    hitters, not_batted = [], []
    for pid in available_roster_ids(conn, season):
        row = conn.execute(
            """
            SELECT any_value(player_name), sum(hits + bb + hbp), sum(ab + bb + hbp)
            FROM player_game_batting WHERE player_id = ? AND season = ? AND game_date <= ?
            """,
            [pid, season, as_of],
        ).fetchone()
        name, reached, pa = row if row else (None, 0, 0)
        if not pa:
            not_batted.append(pid)
            continue
        shifts = plate_shifts(conn, pid, season, as_of)
        contact = contact_shift(conn, pid, season, as_of)
        shifts += [contact] if contact else []
        approach = linked_change(conn, pid, season, as_of)
        known = known_before(conn, pid, season).get("on_base")
        guess = projection(int(reached), int(pa), known)
        on_base = next((s for s in shifts if s.measure == "on_base"), None)
        hitters.append(
            {
                "player_id": pid,
                "name": name,
                "pa": int(pa),
                "claim": conclude(
                    [s.measure for s in shifts if s.cleared], approach["cleared"], bool(shifts)
                ),
                "tests": [
                    {k: v for k, v in asdict(s).items() if k != "series"} | {"cleared": s.cleared}
                    for s in shifts
                ],
                "tests_missing": None if shifts else "too few plate appearances to split",
                "approach": approach,
                "watchlist_place": place.get(pid),
                "forecast": {
                    "kind": "real",
                    "made_at": made_at.isoformat(),
                    "as_of": as_of.isoformat(),
                    "snapshot_sha256": snapshot_sha256,
                    "model_version": MODEL_VERSION,
                    "subject_id": pid,
                    "eligible": True,
                    "abstained": guess is None,
                    "reason": None if guess else "no usable rate yet",
                    "prediction": guess,
                    "alternatives": rivals(known, on_base) if guess else [],
                    "horizon": {"unit": "PA", "n": HORIZON_PA},
                    "matures_when": (as_of + timedelta(days=60)).isoformat(),
                    "scoring_rule": "log_loss_per_pa",
                },
            }
        )
    return {
        "private": "evidence for review, not a story, lead or alert",
        "season": season,
        "as_of": as_of.isoformat(),
        "snapshot_sha256": snapshot_sha256,
        "evidence_gap": evidence_gap(conn, season, as_of),
        "watchlist": watch,
        "roster_limits": "names come from the latest roster on file, not the roster on that day",
        "approach_limits": "with nothing changed, some hitter clears this bar in 4 to 7 of 100 "
        "club-seasons; its power rested largely on one hitter's data",
        "watchlist_limits": "reading order only: about 1 name in 20 had changed in simulation, "
        "and the stated chances are not calibrated",
        "not_batted": not_batted,
        "hitters": hitters,
    }


def record(ledger: Ledger, packet: dict[str, Any], now: datetime) -> int:
    """Append every forecast and abstention on a page to the ledger.

    Args:
        ledger: The forecast record.
        packet: A page from :func:`hitter_packet`.
        now: The clock the page was made with.

    Returns:
        How many hitters on the page now have a line. A page already on file adds nothing.

    Raises:
        LedgerError: If the page's evidence is too old or incomplete, or the record holds a
            different answer.
    """
    if packet["evidence_gap"]:
        raise LedgerError(packet["evidence_gap"])
    calls = [h["forecast"] | {"kind": ledger.kind} for h in packet["hitters"]]
    eligible = [c["subject_id"] for c in calls]
    ledger.start_run(date.fromisoformat(packet["as_of"]), MODEL_VERSION, eligible, now)
    return len({ledger.add(c, now) for c in calls})


def sha256_file(path: Path) -> str:
    """Hash of a store file."""
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()
