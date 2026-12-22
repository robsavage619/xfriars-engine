"""Who holds each player's rights on a date: one club, unsigned, disputed or unknown.

Rights move on ``txn_date``. The feed's ``effective_date`` is often the player's next reporting
day: a July trade can carry the following March, and until then would leave him with the club that
sold him.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from padres_analytics.ingest.league_transactions import CLUB_IDS, basis_note, legs_as_of

if TYPE_CHECKING:
    import duckdb

Basis = Literal["dated", "known"]

# Transaction types that say who holds the player: trades, claims, signings, selections,
# purchases, the draft and Rule 5. Options, assignments, outrights, designations and loans
# move no rights, so they never name a second holder.
HELD = frozenset(
    ["TR", "CLW", "SFA", "SGN", "SE", "CU", "R5", "R5M", "PUR", "CP", "ACQ", "OBT", "RTN", "DR"]
)
RELEASED = frozenset({"REL", "DFA", "DEC"})  # DFA is "declared free agency", not designation
RETIRED = "RET"  # a club may keep a retired player's rights; the feed does not say


def _organizations(conn: duckdb.DuckDBPyConnection) -> dict[tuple[int, int], int]:
    """(season, affiliate team id) to the MLB club that is its parent."""
    return {
        (s, t): p
        for s, t, p in conn.execute(
            "SELECT season, team_id, parent_org_id FROM milb_clubs WHERE affiliated"
        ).fetchall()
    }


def _from_legs(legs: list[dict[str, Any]], orgs: dict[tuple[int, int], int]) -> dict[str, Any]:
    """The state the newest rights leg leaves a player in."""

    def org(team: int | None, season: int) -> int | None:
        if team in CLUB_IDS:
            return team
        return None if team is None else orgs.get((season, team))

    legs = sorted(legs, key=lambda x: (x["txn_date"], x["transaction_id"], x["leg_index"]))
    last = legs[-1]["txn_date"]
    today = [x for x in legs if x["txn_date"] == last]
    ends = []
    for x in today:
        if x["type_code"] == RETIRED:
            ends.append(("unknown", None))
        elif x["type_code"] in RELEASED:
            ends.append(("unsigned", None))
        else:
            holder = org(x["to_team_id"], last.year)
            ends.append(("held" if holder else "unknown", holder))
    # Several moves on one day are a chain when each starts where the one before ended.
    chained = all(
        org(b["from_team_id"], last.year) == end[1]
        for b, end in zip(today[1:], ends[:-1], strict=True)
    )
    state, team = ends[-1]
    if len(set(ends)) > 1 and not chained:
        state, team = "disputed", None
    ref = legs[-1]["transaction_id"]
    return {"state": state, "team_id": team, "date": last, "evidence": f"transaction {ref}"}


def _rosters(conn: duckdb.DuckDBPyConnection, as_of: date) -> dict[int, list[tuple[int, date]]]:
    """Player to the clubs listing him on their latest 40-man captured by ``as_of``."""
    rows = conn.execute(
        """
        WITH latest AS (
            SELECT snapshot_id, team_id, CAST(captured_at AS DATE) AS day
            FROM roster_snapshots
            WHERE roster_type = '40Man' AND player_count > 0 AND captured_at < ?
            QUALIFY row_number() OVER (PARTITION BY team_id ORDER BY captured_at DESC) = 1
        )
        SELECT p.player_id, l.team_id, l.day
        FROM latest l JOIN roster_snapshot_players p USING (snapshot_id)
        """,
        [datetime.combine(as_of, datetime.min.time()) + timedelta(days=1)],
    ).fetchall()
    out: dict[int, list[tuple[int, date]]] = {}
    for pid, team, day in rows:
        out.setdefault(pid, []).append((team, day))
    return out


def resolve(
    conn: duckdb.DuckDBPyConnection,
    as_of: date,
    basis: Basis,
    *,
    known_at: date | datetime | None = None,
) -> dict[int, dict[str, Any]]:
    """One rights state per player with evidence by ``as_of``.

    A player absent from the result has no evidence either way: treat that as unknown.
    A 40-man listing newer than the last transaction confirms it or disputes it; a transaction
    on or after the listing's date wins, because the listing is older news.

    Args:
        conn: Padres database connection.
        as_of: Required date.
        basis: ``dated`` (dated by then, in today's wording) or ``known`` (dated and
            observed by the date). See ``league_transactions.basis_note`` for what each can say;
            a known answer from before the first observation is empty because nothing is known.
        known_at: Knowledge time apart from ``as_of``: who held him on ``as_of``, judged only by
            what had been observed by then. Overrides what ``basis`` implies for transactions.

    Returns:
        ``player_id`` to ``state`` (held, unsigned, disputed, unknown), ``team_id``, ``date``
        and ``evidence``.

    Raises:
        ValueError: If ``basis`` is not one of the two.
    """
    if basis not in ("dated", "known"):
        raise ValueError(f"basis must be 'dated' or 'known', got {basis!r}")
    if known_at is None and basis == "known":
        known_at = as_of
    legs = [x for x in legs_as_of(conn, known_at=known_at) if x["txn_date"] <= as_of]
    moves: dict[int, list[dict[str, Any]]] = {}
    for leg in legs:
        if leg["player_id"] and leg["type_code"] in HELD | RELEASED | {RETIRED}:
            moves.setdefault(leg["player_id"], []).append(leg)
    orgs = _organizations(conn)
    out = {pid: _from_legs(x, orgs) for pid, x in moves.items()}
    for pid, listed in _rosters(conn, as_of).items():
        cur = out.get(pid)
        day = max(d for _, d in listed)
        if cur and cur["date"] >= day:
            continue
        clubs = sorted({t for t, _ in listed})
        agrees = cur is None or cur["team_id"] == clubs[0] or cur["state"] == "unknown"
        if len(clubs) == 1 and agrees:
            out[pid] = {"state": "held", "team_id": clubs[0], "date": day, "evidence": "40-man"}
        else:
            said = f" against {cur['evidence']}" if cur else ""
            out[pid] = {
                "state": "disputed",
                "team_id": None,
                "date": day,
                "evidence": f"40-man of {clubs}{said}",
            }
    return out


def check(conn: duckdb.DuckDBPyConnection, as_of: date) -> dict[str, Any]:
    """Counts by state for ``as_of`` on the dated basis. Writes nothing."""
    out = resolve(conn, as_of, "dated")
    states: dict[str, int] = {}
    for row in out.values():
        states[row["state"]] = states.get(row["state"], 0) + 1
    disputed = sorted(p for p, r in out.items() if r["state"] == "disputed")
    return {
        **basis_note(conn, as_of, "dated"),
        "players_with_evidence": len(out),
        "by_state": dict(sorted(states.items())),
        "disputed_sample": [{"player_id": p, **out[p]} for p in disputed[:10]],
    }
