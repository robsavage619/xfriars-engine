"""Sourced consent entries for no-trade and 10-and-5 rights. A missing entry means unknown."""

from __future__ import annotations

import csv
import math
from datetime import date, datetime
from typing import TYPE_CHECKING, Any

import duckdb

from padres_analytics.study.rights_import import CONSENT_STATES, TERM_KINDS, consent_state

if TYPE_CHECKING:
    from pathlib import Path

RULE_SOURCE = "rule:cba_ten_and_five_requires_10_years_service"
SERVICE_MARGIN = 9.5
CONFIRMED = ("confirmed_none", "confirmed_present")


class ConsentError(ValueError):
    """An entry or file was refused. Nothing is written."""


def _now() -> datetime:
    return datetime.now()


def _check(player_id: Any, term_kind: str, state: str, source: str, evidence: str) -> None:
    if term_kind not in TERM_KINDS:
        raise ConsentError(f"unknown term kind {term_kind!r}")
    if state not in CONSENT_STATES:
        raise ConsentError(f"unknown state {state!r}")
    if not isinstance(player_id, int):
        raise ConsentError(f"player_id must be an integer, got {player_id!r}")
    if state in CONFIRMED and not (source.strip() and evidence.strip()):
        raise ConsentError("a confirmed state needs a non-empty source and evidence")


def record(
    conn: duckdb.DuckDBPyConnection,
    player_id: int,
    term_kind: str,
    state: str,
    source: str,
    evidence: str,
    valid_through: date | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Append one consent entry. An opposite confirmation of a fresh one is stored disputed.

    Raises:
        ConsentError: When the entry is invalid. Nothing is written.
    """
    _check(player_id, term_kind, state, source, evidence)
    at = now or _now()
    stored, conflict = state, None
    if state in CONFIRMED:
        prior = consent_state(conn, player_id, term_kind, at)
        if prior in CONFIRMED and prior != state:
            old = conn.execute(
                "SELECT source FROM consent_terms WHERE player_id = ? AND term_kind = ? "
                "AND recorded_at <= ? ORDER BY recorded_at DESC LIMIT 1",
                [player_id, term_kind, at],
            ).fetchone()
            conflict = {"prior_state": prior, "prior_source": old[0] if old else None}
            stored = "disputed"
            evidence = f"{evidence} | conflicts with {prior} from {conflict['prior_source']}"
    conn.execute(
        "INSERT INTO consent_terms (player_id, term_kind, state, source, recorded_at, evidence, "
        "valid_through) VALUES (?, ?, ?, ?, ?, ?, ?)",
        [player_id, term_kind, stored, source, at, evidence, valid_through],
    )
    return {"stored_state": stored, "conflict": conflict}


def import_csv(
    conn: duckdb.DuckDBPyConnection, path: Path, now: datetime | None = None
) -> dict[str, Any]:
    """Record every row of a CSV or none: player_id,term_kind,state,source,evidence,valid_through.

    Raises:
        ConsentError: Naming each bad line, when any row is invalid.
    """
    with path.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    parsed, bad = [], []
    for n, r in enumerate(rows, start=2):
        try:
            pid = int(r["player_id"])
            until = date.fromisoformat(r["valid_through"]) if r.get("valid_through") else None
            _check(pid, r["term_kind"], r["state"], r.get("source") or "", r.get("evidence") or "")
            parsed.append(
                (pid, r["term_kind"], r["state"], r["source"], r.get("evidence") or "", until)
            )
        except (KeyError, ValueError) as exc:
            bad.append(f"line {n}: {exc}")
    if bad:
        raise ConsentError("; ".join(bad))
    at = now or _now()
    results = [record(conn, *p, now=at) for p in parsed]
    return {
        "recorded": len(results),
        "disputed": sum(r["stored_state"] == "disputed" for r in results),
    }


def _valid_through(service: float, observed: date) -> date:
    """First March 1 on which a player could already have 10 years, at most 1.0 a season."""
    needed = math.ceil(10.0 - service)
    first = observed.year if observed.month <= 10 else observed.year + 1
    return date(first + needed - 1, 3, 1)


def derive_ten_and_five(
    conn: duckdb.DuckDBPyConnection, trade_lab_db: Path, now: datetime | None = None
) -> dict[str, Any]:
    """Record ten_and_five as confirmed_none for players under 9.5 years of service."""
    at = now or _now()
    with duckdb.connect(str(trade_lab_db), read_only=True) as src:
        players = src.execute(
            "SELECT mlb_player_id, service_time, as_of FROM bref_contract_players "
            "WHERE mlb_player_id IS NOT NULL QUALIFY row_number() OVER ("
            "PARTITION BY mlb_player_id ORDER BY as_of DESC) = 1"
        ).fetchall()
    out = {"players": len(players), "recorded": 0, "already_recorded": 0, "no_service_time": 0,
           "at_or_above_margin": 0, "could_reach_this_season": 0}  # fmt: skip
    for pid, service, observed in players:
        if service is None:
            out["no_service_time"] += 1
            continue
        if service >= SERVICE_MARGIN:
            out["at_or_above_margin"] += 1
            continue
        until = _valid_through(float(service), observed)
        if until < observed:
            out["could_reach_this_season"] += 1
            continue
        evidence = f"service_time={float(service):.3f} per Baseball Reference snapshot {observed}"
        have = conn.execute(
            "SELECT 1 FROM consent_terms WHERE player_id = ? AND term_kind = 'ten_and_five' "
            "AND source = ? AND evidence = ? AND valid_through = ?",
            [int(pid), RULE_SOURCE, evidence, until],
        ).fetchone()
        if have:
            out["already_recorded"] += 1
            continue
        record(conn, int(pid), "ten_and_five", "confirmed_none", RULE_SOURCE, evidence, until, at)
        out["recorded"] += 1
    return out


def summary(conn: duckdb.DuckDBPyConnection, as_of: datetime) -> dict[str, Any]:
    """Players per term and state at as_of, entries by source, and entries now expired."""
    latest = conn.execute(
        "SELECT player_id, term_kind, state, source, valid_through FROM consent_terms "
        "WHERE recorded_at <= ? QUALIFY row_number() OVER ("
        "PARTITION BY player_id, term_kind ORDER BY recorded_at DESC) = 1",
        [as_of],
    ).fetchall()
    states: dict[str, dict[str, int]] = {t: {} for t in TERM_KINDS}
    by_source: dict[str, int] = {}
    expired = 0
    for _, term, state, source, until in latest:
        if until is not None and as_of.date() > until:
            expired += 1
            state = "unknown"
        states[term][state] = states[term].get(state, 0) + 1
        by_source[source] = by_source.get(source, 0) + 1
    return {"as_of": as_of.isoformat(), "players_by_term_and_state": states,
            "entries_by_source": by_source, "expired": expired}  # fmt: skip
