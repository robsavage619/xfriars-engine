"""Injured-list replacement question: identify each replacement and rebuild the pool from records.

Question 3de422bad48bf16b asks who the Padres brought up when a pitcher went on the injured
list. This module is the collection step only; it measures nothing about baseball.

Identification follows the pairing rule Rob froze on 2026-12-19, before any outcome was read:
a first-time in-season placement is identified only when its window (the placement day and
the next day) holds exactly one Padres pitcher placement and exactly one Padres pitcher recall
or selection (CU or SE leg), that recall is not the injured pitcher himself, descriptions are
RHP and LHP only, and windows with several placements or several recalls stay unidentified.
Nothing here pairs greedily or guesses. Every placement leaves with a status and a reason.

Two readings of "exactly one recall" differ by one placement and are both reported: the
primary reading drops the injured pitcher's own recall before counting (it reproduces the 28
in the frozen text), the literal reading counts every recall in the window and then requires
the one to be someone else.

The pool is rebuilt from records, not game lines. The rule, fixed before the first run:
a pitcher is in the Padres organization on a date when the last transaction leg naming him
before that date sends him to the Padres, a Padres affiliate or the Padres alternate training
site, and is not a release, retirement or election of free agency. A pitcher with no earlier
leg is not in the pool. Options remaining and rights holder are not rebuilt here and are
reported as unknown. The 40-man replay is checked against the stored snapshots; the pool is
accepted only if the replay matches every snapshot day.
"""

from __future__ import annotations

import json
import re
import sys
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

import duckdb

from padres_analytics.ingest.league_transactions import current_legs_sql

if TYPE_CHECKING:
    from collections.abc import Iterable

PADRES = 135
ALT_SITE = 3284  # Padres Alternate Training Site, absent from milb_clubs
MIN_IDENTIFIED = 30
MIN_IN_POOL = 0.80
EARLIEST_LEG = date(2010, 1, 1)
LATEST_LEG = date(2026, 12, 31)
PITCHER = re.compile(r"\b(RHP|LHP)\b")
PITCHER_OR_BARE = re.compile(r"\b(RHP|LHP|P)\b")
_LEFT_ORG = re.compile(r"elected free agency|released|retired", re.IGNORECASE)
_TABLES = (
    "transaction_legs",
    "transaction_leg_events",
    "milb_clubs",
    "roster_snapshots",
    "roster_snapshot_players",
)

IDENTIFIED = "identified"
NO_RECALL = "no_recall_in_window"
SEVERAL_PLACEMENTS = "several_placements"
SEVERAL_RECALLS = "several_recalls"
SEVERAL_BOTH = "several_placements_and_recalls"
ONLY_SELF_RECALL = "only_self_recall"
UNNAMED_RECALL = "recall_without_player_id"
CAUSES = (
    IDENTIFIED,
    NO_RECALL,
    SEVERAL_PLACEMENTS,
    SEVERAL_RECALLS,
    SEVERAL_BOTH,
    ONLY_SELF_RECALL,
    UNNAMED_RECALL,
)


@dataclass(frozen=True)
class Leg:
    """One transaction leg naming a player."""

    transaction_id: int
    leg_index: int
    day: date
    type_code: str
    from_team: int | None
    to_team: int | None
    player_id: int | None
    player_name: str | None
    description: str

    def ref(self) -> str:
        """Stable reference: transaction id, leg index, date and type."""
        return f"{self.transaction_id}/{self.leg_index} {self.day} {self.type_code}"


@dataclass(frozen=True)
class Pairing:
    """The outcome for one first-time placement, with the legs that support it."""

    placement: Leg
    status: str
    replacement: Leg | None
    self_recall_in_window: bool
    placements_in_window: int
    recalls_in_window: int
    nearby_recalls: tuple[Leg, ...] = ()

    @property
    def identified_literal(self) -> bool:
        """Identified under the literal reading: no recall of the injured pitcher in the window."""
        return self.status == IDENTIFIED and not self.self_recall_in_window


@dataclass(frozen=True)
class PoolCheck:
    """Whether the replacement was in the rebuilt organization pool, and the leg that says so."""

    placement_day: date
    replacement_id: int
    in_pool: bool
    support: Leg | None
    pool_size: int


@dataclass
class Recount:
    """Everything the recount reports, with denominators."""

    total: int
    by_season: dict[int, int]
    pairings: list[Pairing]
    causes: dict[str, int]
    identified: int
    identified_literal: int
    identified_all_placements: int
    identified_symmetric: int
    pool: list[PoolCheck]
    replay_days: int = 0
    replay_days_equal: int = 0
    replay_diffs: list[dict[str, Any]] = field(default_factory=list)
    bad_dates: int = 0
    diagnostics: dict[str, int] = field(default_factory=dict)

    @property
    def in_pool(self) -> int:
        """Identified placements whose replacement is in the rebuilt pool."""
        return sum(1 for p in self.pool if p.in_pool)

    @property
    def replay_accepted(self) -> bool:
        """The replay matched the stored 40-man on every snapshot day (and there was one)."""
        return self.replay_days > 0 and self.replay_days_equal == self.replay_days


def open_source(source: str | Path) -> duckdb.DuckDBPyConnection:
    """Open a DuckDB file read-only, or a backup directory of parquet files as views."""
    path = Path(source)
    if path.is_dir():
        conn = duckdb.connect()
        for table in _TABLES:
            file = path / f"{table}.parquet"
            if table == "transaction_leg_events" and not file.exists():
                continue  # a backup taken before schema v50 has none
            conn.execute(f"CREATE VIEW {table} AS SELECT * FROM read_parquet('{file}')")
        return conn
    return duckdb.connect(str(path), read_only=True)


def _legs(conn: duckdb.DuckDBPyConnection, where: str, params: list[Any]) -> list[Leg]:
    rows = conn.execute(
        "SELECT transaction_id, leg_index, COALESCE(effective_date, txn_date), type_code, "
        "from_team_id, to_team_id, player_id, player_name, COALESCE(description, '') "
        f"FROM {current_legs_sql(conn)} WHERE {where} ORDER BY 3, 1, 2",
        params,
    ).fetchall()
    return [Leg(*r) for r in rows]


def bad_date_count(conn: duckdb.DuckDBPyConnection) -> int:
    """Legs whose date falls outside 2010 to 2026, which no rule here reads."""
    row = conn.execute(
        f"SELECT COUNT(*) FROM {current_legs_sql(conn)} WHERE COALESCE(effective_date, txn_date) "
        "NOT BETWEEN ? AND ?",
        [EARLIEST_LEG, LATEST_LEG],
    ).fetchone()
    return int(row[0]) if row else 0


def _first_of_each(legs: Iterable[Leg]) -> list[Leg]:
    """One leg per player and day: the earliest by transaction id and leg index.

    A leg with no player id stays on its own, so an unnamed recall is counted, not merged.
    """
    seen: dict[tuple[Any, ...], Leg] = {}
    for leg in legs:
        key = (leg.player_id, leg.day)
        if leg.player_id is None:  # an unnamed leg is never merged with another
            key += (leg.transaction_id, leg.leg_index)
        seen.setdefault(key, leg)
    return list(seen.values())


def _without_unnamed_siblings(legs: list[Leg]) -> list[Leg]:
    """Drop legs with no player id that repeat a named leg of the same transaction.

    A multi-player transaction carries extra legs with no player id (the description lists
    the players, comma-separated); they restate the named leg and are not further events.
    An unnamed leg whose transaction has no named leg stays, and is counted as unnamed.
    """
    named = {leg.transaction_id for leg in legs if leg.player_id is not None}
    return [leg for leg in legs if leg.player_id is not None or leg.transaction_id not in named]


def load_placements(
    conn: duckdb.DuckDBPyConnection, pattern: re.Pattern[str] = PITCHER
) -> tuple[list[Leg], list[Leg]]:
    """First-time in-season Padres pitcher placements, and every Padres pitcher placement.

    A placement is first-time when the player has no injured-list leg in the 120 days
    before. In season means March 25 to October 31, 2021 onward.
    """
    legs = _legs(
        conn,
        "(from_team_id = ? OR to_team_id = ?) "
        "AND COALESCE(effective_date, txn_date) BETWEEN ? AND ?",
        [PADRES, PADRES, date(2020, 11, 1), LATEST_LEG],
    )
    il = [leg for leg in legs if "injured list" in leg.description.lower()]
    placed = _first_of_each(
        _without_unnamed_siblings(
            [
                leg
                for leg in il
                if "placed" in leg.description.lower() and pattern.search(leg.description)
            ]
        )
    )
    placed.sort(key=lambda leg: (leg.day, leg.transaction_id, leg.leg_index))
    days_by_player: dict[int | None, list[date]] = defaultdict(list)
    for leg in il:
        days_by_player[leg.player_id].append(leg.day)

    def in_season(day: date) -> bool:
        return day.year >= 2021 and 3 <= day.month <= 10 and (day.month, day.day) >= (3, 25)

    def first_time(leg: Leg) -> bool:
        window = timedelta(days=120)
        return not any(leg.day - window <= d < leg.day for d in days_by_player[leg.player_id])

    return [p for p in placed if in_season(p.day) and first_time(p)], placed


def load_recalls(conn: duckdb.DuckDBPyConnection, pattern: re.Pattern[str] = PITCHER) -> list[Leg]:
    """Padres pitcher recalls and selections (CU or SE legs), one per player and day."""
    legs = _legs(
        conn,
        "to_team_id = ? AND type_code IN ('CU', 'SE') AND COALESCE(effective_date, txn_date) "
        "BETWEEN ? AND ?",
        [PADRES, date(2020, 11, 1), LATEST_LEG],
    )
    return _first_of_each(
        _without_unnamed_siblings([leg for leg in legs if pattern.search(leg.description)])
    )


def pair_placements(
    placements: list[Leg],
    recalls: list[Leg],
    all_placements: list[Leg],
    *,
    window_days: int = 1,
) -> list[Pairing]:
    """Apply the frozen rule to every placement; none is dropped and none is guessed.

    Args:
        placements: First-time in-season placements.
        recalls: Pitcher recall and selection legs.
        all_placements: Every pitcher placement, used only for the stricter reading.
        window_days: Days after the placement day in the window. The frozen rule is 1.

    Returns:
        One Pairing per placement, in date order.
    """
    out: list[Pairing] = []
    for p in placements:
        end = p.day + timedelta(days=window_days)
        in_window = [r for r in recalls if p.day <= r.day <= end]
        others = [r for r in in_window if r.player_id != p.player_id]
        self_recall = len(in_window) != len(others)
        n_place = sum(1 for q in placements if p.day <= q.day <= end)
        n_all = sum(1 for q in all_placements if p.day <= q.day <= end)
        if n_place > 1 and len(others) > 1:
            status = SEVERAL_BOTH
        elif n_place > 1:
            status = SEVERAL_PLACEMENTS
        elif len(others) > 1:
            status = SEVERAL_RECALLS
        elif len(others) == 1 and others[0].player_id is None:
            status = UNNAMED_RECALL
        elif len(others) == 1:
            status = IDENTIFIED
        elif self_recall:
            status = ONLY_SELF_RECALL
        else:
            status = NO_RECALL
        near = ()
        if status in (NO_RECALL, ONLY_SELF_RECALL):
            lo, hi = p.day - timedelta(days=3), p.day + timedelta(days=5)
            near = tuple(r for r in recalls if lo <= r.day <= hi and r not in in_window)
        out.append(
            Pairing(
                placement=p,
                status=status,
                replacement=others[0] if status == IDENTIFIED else None,
                self_recall_in_window=self_recall,
                placements_in_window=n_all,
                recalls_in_window=len(in_window),
                nearby_recalls=near,
            )
        )
    return out


def organization_ids(conn: duckdb.DuckDBPyConnection) -> set[int]:
    """Team ids of the Padres, their affiliates in any season, and the alternate site."""
    rows = conn.execute("SELECT DISTINCT team_id FROM milb_clubs WHERE parent_org_id = ?", [PADRES])
    return {int(r[0]) for r in rows.fetchall()} | {PADRES, ALT_SITE}


def organization_legs(conn: duckdb.DuckDBPyConnection, org: set[int]) -> dict[int, list[Leg]]:
    """Every dated leg for every player who ever touched the organization, by player."""
    ids = sorted(org)
    legs = _legs(
        conn,
        "COALESCE(effective_date, txn_date) BETWEEN ? AND ? AND player_id IN ("
        f"SELECT DISTINCT player_id FROM {current_legs_sql(conn)} "
        "WHERE from_team_id IN (SELECT UNNEST(?)) OR to_team_id IN (SELECT UNNEST(?)))",
        [EARLIEST_LEG, LATEST_LEG, ids, ids],
    )
    by_player: dict[int, list[Leg]] = defaultdict(list)
    for leg in legs:
        if leg.player_id is not None:
            by_player[leg.player_id].append(leg)
    return by_player


def _last_before(legs: list[Leg], day: date) -> Leg | None:
    days = [leg.day for leg in legs]
    i = bisect_left(days, day)
    return legs[i - 1] if i else None


def in_organization(leg: Leg | None, org: set[int]) -> bool:
    """Whether a player's last leg leaves him in the organization."""
    return (
        leg is not None
        and leg.to_team is not None
        and leg.to_team in org
        and not _LEFT_ORG.search(leg.description)
    )


def check_pool(
    pairing: Pairing, by_player: dict[int, list[Leg]], org: set[int]
) -> PoolCheck | None:
    """Whether the identified replacement was in the rebuilt pool, with the supporting leg."""
    if pairing.replacement is None or pairing.replacement.player_id is None:
        return None
    day = pairing.placement.day
    rid: int = pairing.replacement.player_id
    last = _last_before(by_player.get(rid, []), day)
    size = sum(
        1
        for pid, legs in by_player.items()
        if any(PITCHER.search(leg.description) for leg in legs)
        and in_organization(_last_before(legs, day), org)
    )
    return PoolCheck(day, rid, in_organization(last, org), last, size)


_LEAVES_40 = {"OUT", "REL"}
_ENTERS_40 = {"SE", "R5", "R5M", "CLW", "TR", "CU", "RTN"}


def replay_40man(by_player: dict[int, list[Leg]], day: date) -> set[int]:
    """Players on the Padres 40-man on a date, replayed from legs.

    Declared before it was compared. A player is on the 40-man after the last leg of a type
    that changes it: select, Rule 5, waiver claim, trade, recall or return to the Padres puts
    him on; an option from the Padres keeps him on; an outright, release, claim or trade
    away, retirement or free agency takes him off. Other legs change nothing.
    """
    members: set[int] = set()
    for pid, legs in by_player.items():
        state = False
        for leg in legs:
            if leg.day >= day:
                break
            if leg.type_code in _LEAVES_40 or _LEFT_ORG.search(leg.description):
                state = False
            elif leg.type_code in _ENTERS_40:
                state = leg.to_team == PADRES
            elif leg.type_code == "OPT":
                state = leg.from_team == PADRES
        if state:
            members.add(pid)
    return members


def compare_replay(
    conn: duckdb.DuckDBPyConnection, by_player: dict[int, list[Leg]]
) -> tuple[int, int, list[dict[str, Any]]]:
    """Replay the 40-man to each stored snapshot day and compare player sets.

    Returns:
        Snapshot days compared, days that matched exactly, and the differences per day.
    """
    rows = conn.execute(
        "SELECT CAST(s.captured_at AS DATE) AS day, s.snapshot_id FROM roster_snapshots s "
        "WHERE s.team_id = ? AND s.roster_type = '40Man' ORDER BY s.captured_at",
        [PADRES],
    ).fetchall()
    latest: dict[date, str] = {}
    for day, snapshot_id in rows:
        latest[day] = snapshot_id
    equal = 0
    diffs: list[dict[str, Any]] = []
    for day, snapshot_id in sorted(latest.items()):
        stored = {
            int(r[0])
            for r in conn.execute(
                "SELECT player_id FROM roster_snapshot_players WHERE snapshot_id = ?",
                [snapshot_id],
            ).fetchall()
        }
        replayed = replay_40man(by_player, day)
        if stored == replayed:
            equal += 1
        diffs.append(
            {
                "day": day.isoformat(),
                "stored": len(stored),
                "replayed": len(replayed),
                "only_stored": len(stored - replayed),
                "only_replayed": len(replayed - stored),
            }
        )
    return len(latest), equal, diffs


def recount(conn: duckdb.DuckDBPyConnection) -> Recount:
    """Run the whole collection step read-only and return the counts against both bars."""
    placements, all_placements = load_placements(conn)
    recalls = load_recalls(conn)
    pairings = pair_placements(placements, recalls, all_placements)
    org = organization_ids(conn)
    by_player = organization_legs(conn, org)
    pool = [c for c in (check_pool(p, by_player, org) for p in pairings) if c is not None]
    days, equal, diffs = compare_replay(conn, by_player)
    causes = Counter(p.status for p in pairings)
    by_season = Counter(p.placement.day.year for p in pairings)

    def count(window: int, pattern: re.Pattern[str]) -> int:
        pl, allp = load_placements(conn, pattern)
        rc = load_recalls(conn, pattern)
        return sum(
            1 for p in pair_placements(pl, rc, allp, window_days=window) if p.status == IDENTIFIED
        )

    return Recount(
        total=len(pairings),
        by_season=dict(sorted(by_season.items())),
        pairings=pairings,
        causes={c: causes.get(c, 0) for c in CAUSES},
        identified=causes.get(IDENTIFIED, 0),
        identified_literal=sum(1 for p in pairings if p.identified_literal),
        identified_symmetric=sum(
            1
            for p in pairings
            if p.status == IDENTIFIED
            and not any(
                q is not p and abs((q.placement.day - p.placement.day).days) <= 1 for q in pairings
            )
        ),
        identified_all_placements=sum(
            1 for p in pairings if p.status == IDENTIFIED and p.placements_in_window == 1
        ),
        pool=pool,
        replay_days=days,
        replay_days_equal=equal,
        replay_diffs=diffs,
        bad_dates=bad_date_count(conn),
        diagnostics={
            "window_plus_2_days": count(2, PITCHER),
            "window_plus_3_days": count(3, PITCHER),
            "bare_P_added": count(1, PITCHER_OR_BARE),
        },
    )


def _leg_line(leg: Leg | None) -> str:
    return "none" if leg is None else f"[{leg.ref()}] {leg.description[:100]}"


def render(result: Recount) -> str:
    """The recount as plain text: counts with denominators, then one block per placement."""
    ident = result.identified
    n_pool = len(result.pool)
    lines = [
        "IL replacement recount (collection only; no outcome was read)",
        f"placements: {result.total}  by season {result.by_season}",
        f"identified under the frozen rule: {ident} of {result.total} "
        f"(bar {MIN_IDENTIFIED}) -> {'MEETS' if ident >= MIN_IDENTIFIED else 'FAILS'}",
        f"  literal reading (no self-recall in the window): {result.identified_literal}",
        f"  if windows looked back a day as well as forward (no neighboring placement): "
        f"{result.identified_symmetric}",
        f"  counting every pitcher placement in the window, not only first-time: "
        f"{result.identified_all_placements}",
        "unidentified by cause: "
        + ", ".join(f"{c} {n}" for c, n in result.causes.items() if c != IDENTIFIED),
        f"replacement in the rebuilt pool: {result.in_pool} of {n_pool} identified "
        f"(bar {MIN_IN_POOL:.0%}) -> "
        + ("MEETS" if n_pool and result.in_pool / n_pool >= MIN_IN_POOL else "FAILS"),
    ]
    sizes = sorted(p.pool_size for p in result.pool)
    if sizes:
        lines.append(
            f"pool size (pitchers in the organization): min {sizes[0]}, "
            f"median {sizes[len(sizes) // 2]}, max {sizes[-1]}"
        )
    lines.append(
        f"40-man replay equals the stored snapshot on {result.replay_days_equal} of "
        f"{result.replay_days} days -> pool "
        + ("ACCEPTED" if result.replay_accepted else "NOT ACCEPTED")
    )
    lines += [f"  {d}" for d in result.replay_diffs]
    lines.append("options remaining and rights holder: unknown for every placement (not rebuilt)")
    lines.append(f"legs with a date outside 2010 to 2026 (ignored): {result.bad_dates}")
    lines.append(
        "diagnostics, identified count if the window or description rule were different "
        f"(not adopted, Rob's call): {result.diagnostics}"
    )
    pools: dict[tuple[date, int | None], PoolCheck] = {
        (c.placement_day, c.replacement_id): c for c in result.pool
    }
    for p in result.pairings:
        pl = p.placement
        lines.append(f"\n{pl.day} {pl.player_name} ({pl.player_id}) -> {p.status}")
        lines.append(f"  placement {_leg_line(pl)}")
        if p.replacement is not None:
            lines.append(f"  recall    {_leg_line(p.replacement)}")
            check = pools.get((pl.day, p.replacement.player_id))
            if check is not None:
                lines.append(
                    f"  pool      {'in' if check.in_pool else 'NOT in'} (size {check.pool_size}); "
                    f"last leg before: {_leg_line(check.support)}"
                )
        else:
            lines.append(
                f"  window: {p.placements_in_window} placement(s), {p.recalls_in_window} recall(s)"
            )
            lines += [f"  nearby recall outside window {_leg_line(r)}" for r in p.nearby_recalls]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """Print the recount for a database file or a backup directory; never writes."""
    args = sys.argv[1:] if argv is None else argv
    if not args:
        print("usage: python -m padres_analytics.study.il_replacement DB_OR_BACKUP_DIR [--json]")
        return 2
    conn = open_source(args[0])
    result = recount(conn)
    if "--json" in args:
        print(json.dumps(asdict(result), default=str, indent=1))
    else:
        print(render(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
