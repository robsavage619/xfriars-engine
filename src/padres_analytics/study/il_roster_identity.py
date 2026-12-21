"""Injured-list replacement question: identify the rest from dated active-roster snapshots.

Rob adopted this on 2026-12-21 for placements the frozen transaction rule left unidentified
(``il_replacement``). It is a post-hoc change: it was chosen after the transaction rule fell
short of the bar of 30, so it is not pre-registered, and every report carries both counts.

Rule, written down before the first run and not varied afterward: for each first-time
in-season Padres pitcher placement still unidentified under the transaction rule, take the
Padres 26-man active roster on the day before and on the second day after the placement
(MLB Stats API, ``rosterType=active``, by date). The replacement is the one pitcher on the
after-roster who was not on the before-roster and is not the injured pitcher. Exactly one
identifies. None, or several, leave the placement unidentified with that reason. The
placements the transaction rule identified are kept as they are.

Eligibility pool, declared before the first run and reported two ways on the same snapshots:
before-state, the pitchers on the 40-man on the day before who were not on the active roster
that day and are not the injured pitcher; after-state, the same with the 40-man two days
after. A replacement selected from outside the 40-man is on neither day-before list and is
counted as such. Options remaining and rights holder are still not rebuilt.

The 40-man replay in ``il_replacement`` is compared a second time against the dated 40-man
rosters the API returns for each placement day.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from padres_analytics.study import il_replacement as il

if TYPE_CHECKING:
    import duckdb

logger = logging.getLogger(__name__)

PADRES = il.PADRES
PITCHER_CODES = {"P", "TWP"}
ACTIVE = "active"
FORTY = "40Man"
BEFORE_DAYS = 1
AFTER_DAYS = 2

ADDED_ONE = "one_pitcher_added"
ADDED_NONE = "no_pitcher_added"
ADDED_SEVERAL = "several_pitchers_added"

RULE_TEXT = (
    "For each first-time in-season Padres pitcher injured-list placement still unidentified "
    "under the frozen transaction rule, take the Padres 26-man active roster the day before "
    "and two days after the placement (MLB Stats API roster snapshots, team 135, rosterType "
    "active, by date). The replacement is the one pitcher on the after-roster who was not on "
    "the before-roster and is not the injured pitcher; exactly one such pitcher identifies, "
    "zero or several leave it unidentified with the reason. Placements identified by the "
    "transaction rule are kept unchanged. Adopted after the transaction rule fell short of "
    "30; not pre-registered."
)
RULE_SHA256 = hashlib.sha256(RULE_TEXT.encode()).hexdigest()
DISCLOSURE = (
    "Post-hoc change, not pre-registered: this identification method was chosen after the "
    "frozen transaction rule fell 2 short of the bar of 30 (28 identified). Both counts are "
    "reported: 28 by the frozen rule alone, and the combined count with roster snapshots."
)


class RosterSource(Protocol):
    """What the fetcher needs from the MLB client."""

    def roster(
        self,
        team_id: int = ...,
        season: int | None = ...,
        roster_type: str = ...,
        on: date | None = ...,
    ) -> list[dict[str, Any]]:
        """A team's roster as it stood on a date."""
        ...


Roster = dict[int, str]  # player id to position code


@dataclass(frozen=True)
class RosterIdentity:
    """What the roster rule found for one placement."""

    status: str
    replacement_id: int | None
    added: tuple[int, ...]
    returned_from_injured_list: bool = False


@dataclass(frozen=True)
class Eligibility:
    """The replacement against the two eligibility pools."""

    replacement_id: int
    on_forty_before: bool
    in_pool_before: bool
    in_pool_after: bool
    size_before: int
    size_after: int


@dataclass
class Outcome:
    """One placement, its final identification and where it came from."""

    pairing: il.Pairing
    method: str | None  # "transaction", "roster" or None
    replacement_id: int | None
    replacement_name: str | None
    roster: RosterIdentity | None
    eligibility: Eligibility | None = None


@dataclass
class Combined:
    """Counts against both bars, and everything behind them."""

    outcomes: list[Outcome]
    frozen_alone: int
    combined: int
    roster_statuses: dict[str, int]
    eligible_before: int
    eligible_after: int
    selected_from_outside: int
    returned_from_injured_list: int
    shared_replacement: int = 0
    replay_days: int = 0
    replay_days_equal: int = 0
    replay_diffs: list[dict[str, Any]] = field(default_factory=list)

    @property
    def total(self) -> int:
        """Placements considered."""
        return len(self.outcomes)

    @property
    def pool_rate_before(self) -> float:
        """Share of identified placements whose replacement is in the before-state pool."""
        return self.eligible_before / self.combined if self.combined else 0.0

    @property
    def pool_rate_after(self) -> float:
        """Share of identified placements whose replacement is in the after-state pool."""
        return self.eligible_after / self.combined if self.combined else 0.0


def needed_rosters(pairings: list[il.Pairing]) -> list[tuple[str, date]]:
    """Every (roster type, day) the recount reads, once each, in date order."""
    wanted: set[tuple[str, date]] = set()
    for p in pairings:
        day = p.placement.day
        for kind in (ACTIVE, FORTY):
            wanted.add((kind, day - timedelta(days=BEFORE_DAYS)))
            wanted.add((kind, day + timedelta(days=AFTER_DAYS)))
    return sorted(wanted, key=lambda w: (w[1], w[0]))


def _cache_file(cache: Path, kind: str, day: date) -> Path:
    return cache / f"{kind}_{day.isoformat()}.json"


def load_roster(
    cache: Path, kind: str, day: date, source: RosterSource | None = None
) -> Roster | None:
    """A cached roster, fetching and caching it when a source is given.

    Returns:
        Player id to position code, or None when it is not cached and no source was given.
    """
    path = _cache_file(cache, kind, day)
    if path.exists():
        rows = json.loads(path.read_text(encoding="utf-8"))
    elif source is None:
        return None
    else:
        rows = source.roster(PADRES, day.year, kind, day)
        cache.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(rows, sort_keys=True), encoding="utf-8")
    return {int(r["player_id"]): str(r.get("position_code") or "") for r in rows}


def pitchers(roster: Roster) -> set[int]:
    """The pitchers on a roster."""
    return {pid for pid, pos in roster.items() if pos in PITCHER_CODES}


def identify_from_rosters(
    injured_id: int,
    before: Roster,
    after: Roster,
    activated: set[int] | None = None,
) -> RosterIdentity:
    """Apply the roster rule: one pitcher added, not the injured pitcher, identifies.

    Args:
        injured_id: The pitcher placed on the injured list.
        before: Active roster the day before.
        after: Active roster two days after.
        activated: Pitchers whose own legs show an injured-list activation in the window,
            kept only to flag a caveat; it never changes the outcome.
    """
    added = sorted(pitchers(after) - set(before) - {injured_id})
    if len(added) == 1:
        returned = bool(activated and added[0] in activated)
        return RosterIdentity(ADDED_ONE, added[0], tuple(added), returned)
    return RosterIdentity(ADDED_NONE if not added else ADDED_SEVERAL, None, tuple(added))


def eligibility(
    injured_id: int,
    replacement_id: int,
    active_before: Roster,
    forty_before: Roster,
    forty_after: Roster,
) -> Eligibility:
    """Whether the replacement sat in the before-state and after-state eligibility pools."""
    off_active = pitchers(active_before)

    def pool(forty: Roster) -> set[int]:
        return pitchers(forty) - off_active - {injured_id}

    before, after = pool(forty_before), pool(forty_after)
    return Eligibility(
        replacement_id,
        replacement_id in forty_before,
        replacement_id in before,
        replacement_id in after,
        len(before),
        len(after),
    )


def _activated(by_player: dict[int, list[il.Leg]], day: date) -> set[int]:
    """Pitchers with an injured-list activation leg from the day before to two days after."""
    lo, hi = day - timedelta(days=BEFORE_DAYS), day + timedelta(days=AFTER_DAYS)
    return {
        pid
        for pid, legs in by_player.items()
        for leg in legs
        if lo <= leg.day <= hi and "activated" in leg.description.lower()
    }


def _shares(o: Outcome, done: list[Outcome]) -> bool:
    """Another placement within the same few days took the same replacement."""
    reach = BEFORE_DAYS + AFTER_DAYS
    day = o.pairing.placement.day
    return any(
        x is not o
        and x.replacement_id == o.replacement_id
        and abs((x.pairing.placement.day - day).days) <= reach
        for x in done
    )


def combine(
    recounted: il.Recount,
    by_player: dict[int, list[il.Leg]],
    cache: Path,
    source: RosterSource | None = None,
) -> Combined:
    """Keep the transaction identifications, add the roster rule for the rest, count both.

    Raises:
        FileNotFoundError: A needed roster is not cached and no source was given.
    """
    missing = [w for w in needed_rosters(recounted.pairings) if not _cache_file(cache, *w).exists()]
    if missing and source is None:
        raise FileNotFoundError(f"{len(missing)} rosters not cached, first {missing[0]}")
    out: list[Outcome] = []
    statuses: Counter[str] = Counter()
    for p in recounted.pairings:
        day, injured = p.placement.day, p.placement.player_id
        assert injured is not None
        before_day = day - timedelta(days=BEFORE_DAYS)
        after_day = day + timedelta(days=AFTER_DAYS)
        active_before = load_roster(cache, ACTIVE, before_day, source) or {}
        active_after = load_roster(cache, ACTIVE, after_day, source) or {}
        forty_before = load_roster(cache, FORTY, before_day, source) or {}
        forty_after = load_roster(cache, FORTY, after_day, source) or {}
        roster_result: RosterIdentity | None = None
        if p.status == il.IDENTIFIED and p.replacement is not None:
            method: str | None = "transaction"
            rid, name = p.replacement.player_id, p.replacement.player_name
        else:
            roster_result = identify_from_rosters(
                injured, active_before, active_after, _activated(by_player, day)
            )
            statuses[roster_result.status] += 1
            rid = roster_result.replacement_id
            method = "roster" if rid is not None else None
            name = None
        elig = (
            eligibility(injured, rid, active_before, forty_before, forty_after)
            if rid is not None
            else None
        )
        out.append(Outcome(p, method, rid, name, roster_result, elig))
    done = [o for o in out if o.replacement_id is not None]
    return Combined(
        outcomes=out,
        frozen_alone=sum(1 for o in out if o.method == "transaction"),
        combined=len(done),
        roster_statuses=dict(statuses),
        eligible_before=sum(1 for o in done if o.eligibility and o.eligibility.in_pool_before),
        eligible_after=sum(1 for o in done if o.eligibility and o.eligibility.in_pool_after),
        selected_from_outside=sum(
            1 for o in done if o.eligibility and not o.eligibility.on_forty_before
        ),
        returned_from_injured_list=sum(
            1 for o in done if o.roster and o.roster.returned_from_injured_list
        ),
        shared_replacement=sum(1 for o in done if _shares(o, done)),
    )


def replay_against_api(
    combined: Combined,
    by_player: dict[int, list[il.Leg]],
    cache: Path,
) -> None:
    """Compare the legs-based 40-man replay with the API's dated 40-man for each placement.

    The replay is the one in ``il_replacement``, unchanged. For a placement on day d it is
    replayed through the day before and compared with the API 40-man for d-1.
    """
    equal = 0
    diffs: list[dict[str, Any]] = []
    for o in combined.outcomes:
        day = o.pairing.placement.day
        api = load_roster(cache, FORTY, day - timedelta(days=BEFORE_DAYS)) or {}
        replayed = il.replay_40man(by_player, day)
        if set(api) == replayed:
            equal += 1
        diffs.append(
            {
                "day": day.isoformat(),
                "api": len(api),
                "replayed": len(replayed),
                "only_api": len(set(api) - replayed),
                "only_replayed": len(replayed - set(api)),
            }
        )
    combined.replay_days = len(diffs)
    combined.replay_days_equal = equal
    combined.replay_diffs = diffs


def run(
    conn: duckdb.DuckDBPyConnection, cache: Path, source: RosterSource | None = None
) -> tuple[il.Recount, Combined]:
    """Recount by transactions, then add the roster rule and the eligibility pools."""
    recounted = il.recount(conn)
    by_player = il.organization_legs(conn, il.organization_ids(conn))
    combined = combine(recounted, by_player, cache, source)
    replay_against_api(combined, by_player, cache)
    return recounted, combined


def render(recounted: il.Recount, c: Combined) -> str:
    """The recount with both counts, the disclosure, and per-placement outcomes."""
    bar, pool_bar = il.MIN_IDENTIFIED, il.MIN_IN_POOL
    lines = [
        "IL replacement: roster-snapshot identification (post-hoc, not pre-registered)",
        DISCLOSURE,
        f"rule sha256 {RULE_SHA256}",
        f"placements: {c.total}",
        f"identified by the frozen transaction rule alone: {c.frozen_alone} of {c.total}",
        f"identified combined: {c.combined} of {c.total} (bar {bar}) -> "
        f"{'MEETS' if c.combined >= bar else 'FAILS'}",
        "roster rule on the "
        f"{c.total - c.frozen_alone} left: "
        + ", ".join(f"{k} {v}" for k, v in sorted(c.roster_statuses.items())),
        f"  of the roster identifications, {c.returned_from_injured_list} had the added pitcher "
        "activated from the injured list in the window (kept, flagged)",
        f"  {c.shared_replacement} identified placements within three days share one "
        "replacement (kept, flagged: one pitcher cannot replace several)",
        f"eligibility pool, before-state: replacement in pool {c.eligible_before} of "
        f"{c.combined} = {c.pool_rate_before:.0%} (bar {pool_bar:.0%}) -> "
        f"{'MEETS' if c.pool_rate_before >= pool_bar else 'FAILS'}",
        f"eligibility pool, after-state: {c.eligible_after} of {c.combined} = "
        f"{c.pool_rate_after:.0%} -> {'MEETS' if c.pool_rate_after >= pool_bar else 'FAILS'}",
        f"replacements selected from outside the 40-man (not in any before-state pool): "
        f"{c.selected_from_outside}",
    ]
    sizes = sorted(o.eligibility.size_before for o in c.outcomes if o.eligibility)
    if sizes:
        lines.append(
            f"before-state pool size: min {sizes[0]}, median {sizes[len(sizes) // 2]}, "
            f"max {sizes[-1]}"
        )
    lines.append(
        f"40-man replay equals the API 40-man on {c.replay_days_equal} of {c.replay_days} "
        "placement days (the stored-snapshot check stays "
        f"{'passing' if recounted.replay_accepted else 'failing'}: "
        f"{recounted.replay_days_equal} of {recounted.replay_days})"
    )
    for o in c.outcomes:
        p = o.pairing
        who = f"{o.replacement_id}" if o.replacement_id else "unidentified"
        why = o.method or (o.roster.status if o.roster else p.status)
        lines.append(f"{p.placement.day} {p.placement.player_name}: {why} -> {who}")
    return "\n".join(lines)


def proposed_revision(recounted: il.Recount, c: Combined) -> dict[str, Any]:
    """The revision text for Rob's approval. Nothing here writes to a database."""
    meets = c.combined >= il.MIN_IDENTIFIED and c.pool_rate_before >= il.MIN_IN_POOL
    text = (
        f"{DISCLOSURE} Counts on {c.total} first-time in-season Padres pitcher placements, "
        f"2021 to 2026: {c.frozen_alone} identified by the frozen transaction rule alone; "
        f"{c.combined} identified combined with the roster-snapshot rule (bar "
        f"{il.MIN_IDENTIFIED}). The roster rule applied to {c.total - c.frozen_alone} "
        f"placements: {dict(sorted(c.roster_statuses.items()))}. Eligibility pool "
        f"(40-man pitchers off the active roster the day before): the replacement was in it "
        f"for {c.eligible_before} of {c.combined} ({c.pool_rate_before:.0%}, bar "
        f"{il.MIN_IN_POOL:.0%}); {c.selected_from_outside} replacements were selected from "
        f"outside the 40-man. Flags kept in the count: {c.returned_from_injured_list} "
        f"roster identifications had the added pitcher activated from the injured list in the "
        f"window, and {c.shared_replacement} identified placements share a replacement with "
        f"another placement within three days. Computed on the after-snapshots instead: "
        f"{c.eligible_after} of "
        f"{c.combined}. The 40-man replay from transactions matched the stored snapshot on "
        f"{recounted.replay_days_equal} of {recounted.replay_days} days and the dated API "
        f"40-man on {c.replay_days_equal} of {c.replay_days}. Options remaining and rights "
        f"holder are not rebuilt. Collection task; this says nothing about baseball."
    )
    return {
        "question_id": "3de422bad48bf16b",
        "proposed_state": "blocked" if not meets else "blocked pending Rob's decision to register",
        "criteria_met": meets,
        "rule_sha256": RULE_SHA256,
        "rule_text": RULE_TEXT,
        "post_hoc": True,
        "counts": {
            "placements": c.total,
            "identified_frozen_rule_alone": c.frozen_alone,
            "identified_combined": c.combined,
            "bar_identified": il.MIN_IDENTIFIED,
            "roster_rule_statuses": c.roster_statuses,
            "in_eligibility_pool_before_state": c.eligible_before,
            "in_eligibility_pool_after_state": c.eligible_after,
            "bar_pool": il.MIN_IN_POOL,
            "selected_from_outside_40man": c.selected_from_outside,
            "roster_identified_with_injured_list_activation": c.returned_from_injured_list,
            "identified_sharing_a_replacement": c.shared_replacement,
        },
        "blocked_reason_addendum": text,
        "needs_rob": "Approve or reject this text; the revision write runs on the iMac.",
    }


def main(argv: list[str] | None = None) -> int:
    """Print the combined recount; fetch rosters only with ``--fetch``. Never writes a database."""
    args = sys.argv[1:] if argv is None else argv
    flags = {a for a in args if a.startswith("--")}
    values = [a for a in args if not a.startswith("--")]
    if len(values) != 2:
        print(
            "usage: python -m padres_analytics.study.il_roster_identity SOURCE CACHE_DIR "
            "[--fetch] [--revision-to=FILE]"
        )
        return 2
    cache = Path(values[1])
    conn = il.open_source(values[0])
    if "--fetch" in flags:
        from padres_analytics.ingest.mlb_api import MlbStatsClient

        with MlbStatsClient() as client:
            recounted, combined = run(conn, cache, client)
    else:
        recounted, combined = run(conn, cache)
    print(render(recounted, combined))
    for flag in flags:
        if flag.startswith("--revision-to="):
            Path(flag.split("=", 1)[1]).write_text(
                json.dumps(proposed_revision(recounted, combined), indent=2), encoding="utf-8"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
