"""Absence episodes (injured list, special lists, rehab) built from archived transaction legs."""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import TYPE_CHECKING, Any, Literal

from padres_analytics.ingest.league_transactions import CLUB_IDS, dated_by, known_by

if TYPE_CHECKING:
    import duckdb

Basis = Literal["dated", "known"]

_LIST = (
    r"(?:full-season |(?P<days>\d+)[ -]day )?(?P<name>injured|disabled|bereavement|paternity|"
    r"restricted|family medical emergency|suspended) list"
)
PLACED = re.compile(rf"\bplaced\b.*?\bon the {_LIST}")
ACTIVATED = re.compile(rf"\b(?:activated|reinstated|returned)\b.*?\bfrom the {_LIST}")
_OLD = _LIST.replace("days", "old_days").replace("name", "old_name")
TRANSFERRED = re.compile(rf"\btransferred\b.*?\bfrom the {_OLD} to the {_LIST}")
BARE_ACTIVATED = re.compile(r"\bactivated\b")
MOVE = re.compile(
    r"\b(optioned|designated|released|retired|elected|traded|selected|outright|recalled|"
    r"assigned|claimed|signed|status changed|acquired|returned|reinstated|suspended)"
)
REHAB = re.compile(r"rehab assignment")
RETRO = re.compile(r"retroactive to ([a-z]+ \d{1,2}, \d{4})")
ANY_LIST = re.compile(
    r"(injured list|disabled list|bereavement list|paternity list|family medical emergency|"
    r"restricted list|suspended list|rehab assignment)"
)
MLB = frozenset(CLUB_IDS)


def _reason(name: str) -> str:
    return "injury" if name in ("injured", "disabled") else name.replace(" ", "_")


def classify(leg: dict[str, Any]) -> dict[str, Any] | None:
    """Classify one leg as placed, activated, transferred or rehab, or None."""
    text = (leg.get("description") or "").lower()
    event = leg.get("effective_date") or leg.get("txn_date")
    club = leg.get("to_team_id") or leg.get("from_team_id")
    base = {"level": "mlb" if club in MLB else "minor", "club_id": club, "event_date": event}
    if m := TRANSFERRED.search(text):
        return {**base, "kind": "transferred", "reason": _reason(m["name"]),
                "list": f"{m['days']}-day" if m["days"] else "full-season"}  # fmt: skip
    if m := PLACED.search(text):
        retro = RETRO.search(text)
        onset = datetime.strptime(retro[1].title(), "%B %d, %Y").date() if retro else event
        tail = text.split(". ", 1)[1].strip() if ". " in text else None
        return {**base, "kind": "placed", "reason": _reason(m["name"]),
                "list": f"{m['days']}-day" if m["days"] else "full-season",
                "onset_date": onset, "injury_text": tail}  # fmt: skip
    if m := ACTIVATED.search(text):
        return {**base, "kind": "activated", "reason": _reason(m["name"])}
    if REHAB.search(text):
        return {**base, "kind": "rehab", "reason": "injury"}
    if BARE_ACTIVATED.search(text) and not ANY_LIST.search(text):
        return {**base, "kind": "activated_bare", "reason": None}
    return None


def _day(value: Any) -> date | None:
    if value is None:
        return None
    return value if isinstance(value, date) else date.fromisoformat(str(value)[:10])


def episodes(conn: duckdb.DuckDBPyConnection, as_of: date, basis: Basis) -> dict[str, Any]:
    """Build absence episodes from legs as of a date.

    Args:
        conn: Padres database connection.
        as_of: Required date.
        basis: ``dated`` (effective by the date) or ``known`` (observed by the date).

    Returns:
        episodes, unclassified (legs with list wording no rule classifies), no_player and
        orphan counts. An absence with no observed return stays open.
    """
    if basis not in ("dated", "known"):
        raise ValueError(f"basis must be 'dated' or 'known', got {basis!r}")
    legs = dated_by(conn, as_of) if basis == "dated" else known_by(conn, as_of)
    events, unclassified, no_player = [], [], 0
    moves: dict[int, list[tuple[date, str, str]]] = {}
    for leg in legs:
        c = classify(leg)
        if c is None:
            text = (leg.get("description") or "").lower()
            if ANY_LIST.search(text):
                unclassified.append(leg)
            elif leg.get("player_id") is not None and (m := MOVE.search(text)):
                day = _day(leg.get("effective_date") or leg.get("txn_date"))
                if day:
                    moves.setdefault(leg["player_id"], []).append((day, m[1], text[:120]))
            continue
        if leg.get("player_id") is None:
            no_player += 1
            continue
        key = (_day(c["event_date"]) or date.min, leg["transaction_id"], leg["leg_index"])
        events.append((key, leg, c))
    events.sort(key=lambda e: e[0])

    open_by: dict[tuple[int, str], dict[str, Any]] = {}
    done: list[dict[str, Any]] = []
    orphans = {"activated": 0, "transferred": 0, "rehab": 0}
    superseded = duplicates = repeated = 0
    closed_on: set[tuple[int, str, date | None]] = set()  # player, reason, day
    for _, leg, c in events:
        if c["kind"] == "activated_bare":
            for k in [k for k in open_by if k[0] == leg["player_id"]]:
                open_by[k].update(status="closed", end_date=_day(c["event_date"]),
                                  end_observed_at=leg["first_observed_at"])  # fmt: skip
                done.append(open_by.pop(k))
            continue
        k = (leg["player_id"], c["reason"])
        cur = open_by.get(k)
        if c["kind"] == "placed":
            if cur and cur["placed_date"] == _day(c["event_date"]):
                duplicates += 1
                continue
            if cur:
                cur.update(status="superseded", end_date=_day(c["event_date"]))
                done.append(open_by.pop(k))
                superseded += 1
            open_by[k] = {
                "player_id": leg["player_id"], "club_id": c["club_id"], "level": c["level"],
                "reason": c["reason"], "start_date": _day(c["onset_date"]),
                "placed_date": _day(c["event_date"]), "end_date": None,
                "start_observed_at": leg["first_observed_at"], "end_observed_at": None,
                "list_history": [c["list"]], "rehab_count": 0,
                "injury_text": c["injury_text"], "status": "open",
            }  # fmt: skip
        elif cur is None:
            # the feed repeats one activation under several transaction ids
            if c["kind"] == "activated" and (*k, _day(c["event_date"])) in closed_on:
                repeated += 1
            else:
                orphans[c["kind"]] += 1
        elif c["kind"] == "transferred":
            cur["list_history"].append(c["list"])
        elif c["kind"] == "rehab":
            cur["rehab_count"] += 1
        else:
            cur.update(status="closed", end_date=_day(c["event_date"]),
                       end_observed_at=leg["first_observed_at"])  # fmt: skip
            done.append(open_by.pop(k))
            closed_on.add((*k, _day(c["event_date"])))
    all_eps = done + list(open_by.values())
    for e in all_eps:
        if e["status"] == "closed":
            continue
        later = [m for m in moves.get(e["player_id"], []) if m[0] >= e["placed_date"]]
        later.sort()
        e["next_move_date"], e["next_move_kind"] = (
            (later[0][0], later[0][1]) if later else (None, None)
        )
    return {
        "duplicate_placements": duplicates,
        "duplicate_activations": repeated,
        "episodes": all_eps,
        "unclassified": unclassified,
        "no_player": no_player,
        "orphans": orphans,
        "superseded": superseded,
    }


def check(conn: duckdb.DuckDBPyConnection, as_of: date) -> dict[str, Any]:
    """Classification coverage and anomalies for legs dated by ``as_of``. Writes nothing."""
    out = episodes(conn, as_of, "dated")
    eps = out["episodes"]
    by_year: dict[int, dict[str, int]] = {}
    for e in eps:
        row = by_year.setdefault(e["start_date"].year, {"mlb": 0, "minor": 0})
        row[e["level"]] += 1
    long_open = [
        e for e in eps
        if e["status"] == "open" and e["level"] == "mlb" and (as_of - e["start_date"]).days > 365
    ]  # fmt: skip
    dangling = [e for e in long_open if e["next_move_date"] is None]
    explained = sum(
        1
        for e in eps
        if e["status"] == "superseded"
        and e["next_move_date"]
        and e["next_move_date"] <= e["end_date"]
    )
    open_kinds: dict[str, int] = {}
    for e in eps:
        if e["status"] == "open":
            key = e["next_move_kind"] or "none"
            open_kinds[key] = open_kinds.get(key, 0) + 1
    return {
        "episodes": len(eps),
        "by_year": {str(y): v for y, v in sorted(by_year.items())},
        "unclassified": {
            "count": len(out["unclassified"]),
            "sample": [x["description"] for x in out["unclassified"][:10]],
        },
        "no_player": out["no_player"],
        "orphans": out["orphans"],
        "superseded": out["superseded"],
        "superseded_after_a_move": explained,
        "duplicate_placements": out["duplicate_placements"],
        "duplicate_activations": out["duplicate_activations"],
        "open_by_next_move": dict(sorted(open_kinds.items(), key=lambda kv: -kv[1])),
        "mlb_open_over_365_days": len(long_open),
        "mlb_open_over_365_days_no_later_move": len(dangling),
        "fail": bool(out["unclassified"]),
    }
