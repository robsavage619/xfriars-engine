"""Near misses with a date: a frozen prediction, and one look once enough has happened.

Two gates, kept apart. ``remind_on`` is a calendar note: before it, nothing is read. ``needed``
is a number of opportunities: until they are in, a check says how many there are and not how
they went. The value is then read once, on the first ``needed`` opportunities and no others, so
nobody can stop on a good day. Every number is net of the league over the same dates, so a rule
or tracking change is not read as his.

Private. Nothing here writes to the database, the Board or a draft: a graded watch is evidence
for a person to read. Uses the hash-chained file of ``forecast_ledger``.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass, fields
from datetime import date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, NamedTuple

from padres_analytics.study.change_record import _plain, available_at
from padres_analytics.study.forecast_grading import GradingError, _require_complete
from padres_analytics.study.forecast_ledger import Ledger, LedgerError, _is_sha, baseball_day

if TYPE_CHECKING:
    import duckdb

Role = Literal["hitter", "starter", "reliever"]


class Measure(NamedTuple):
    """One rate: ``value`` averaged over the pitches where ``counts`` holds."""

    side: Literal["batter", "pitcher"]
    value: str
    counts: str
    unit: str


_XWOBA = "CASE WHEN type = 'X' THEN estimated_woba_using_speedangle ELSE woba_value END"
MEASURES = {
    "woba": Measure("batter", "woba_value", "woba_denom = 1", "PA"),
    "woba_gap": Measure(
        "batter", f"woba_value - ({_XWOBA})", f"woba_denom = 1 AND ({_XWOBA}) IS NOT NULL", "PA"
    ),
    "walk_rate": Measure("batter", "(events = 'walk')::INT", "woba_denom = 1", "PA"),
    "sinker_share": Measure(
        "pitcher", "(pitch_type = 'SI')::INT", "pitch_type IS NOT NULL", "pitches"
    ),
}


@dataclass(frozen=True)
class Watch:
    """One claim about one player's next opportunities, with what would prove it wrong.

    ``baseline`` says the change is gone, ``persistence`` says all of it stays, and
    ``prediction`` is ours. All three, and the result, are net of the league.
    """

    player_id: int
    player: str
    claim: str
    measure: str
    role: Role
    club: str
    tied_to_club: bool
    baseline: float
    persistence: float
    prediction: float
    meaningful: float
    evidence_through: date
    source_sha256: str
    rule: str
    opens: date
    closes: date
    remind_on: date
    needed: int
    update_rule: str
    disconfirmed_if: str
    question_id: str = "none"

    @property
    def id(self) -> str:
        """Who, what and when, but not the answer: a changed number is not a new watch."""
        key = [self.player_id, self.measure, self.opens.isoformat()]
        return hashlib.sha256(json.dumps(key).encode()).hexdigest()[:16]

    def check(self) -> None:
        """Refuse a watch that is vague, backdated or predicts nothing.

        Raises:
            LedgerError: Naming the first rule it breaks.
        """
        for f in fields(self):
            if getattr(self, f.name) in ("", None):
                raise LedgerError(f"{f.name} is required")
        if self.measure not in MEASURES:
            raise LedgerError(f"measure must be one of {sorted(MEASURES)}")
        if (MEASURES[self.measure].side == "batter") != (self.role == "hitter"):
            raise LedgerError("the role does not fit the measure")
        if not self.evidence_through < self.opens <= self.remind_on <= self.closes:
            raise LedgerError("need evidence_through < opens <= remind_on <= closes")
        if self.opens.year != self.closes.year:
            raise LedgerError("a window stays inside one season")
        if not all(map(math.isfinite, (self.baseline, self.persistence, self.prediction))):
            raise LedgerError("the three forecasts must be numbers")
        if self.meaningful <= 0 or self.needed < 1:
            raise LedgerError("a meaningful size and a number of opportunities are required")
        if abs(self.prediction - self.baseline) < self.meaningful:
            raise LedgerError("it predicts less than a meaningful difference: decline it")
        if not _is_sha(self.source_sha256):
            raise LedgerError("a snapshot hash is required")


def _club(side: str) -> str:
    half = "Bot" if side == "batter" else "Top"
    return f"CASE WHEN inning_topbot = '{half}' THEN home_team ELSE away_team END"


def _count(conn: duckdb.DuckDBPyConnection, w: dict[str, Any], until: date) -> int:
    """How many opportunities so far. Reads no result."""
    m = MEASURES[w["measure"]]
    row = conn.execute(
        f"""SELECT count(*) FROM statcast_all_pitches WHERE season = ? AND game_type = 'R'
        AND {m.side} = ? AND game_date::DATE BETWEEN ? AND ? AND {m.counts}""",
        [until.year, w["player_id"], w["opens"], until],
    ).fetchone()
    return int(row[0]) if row else 0


def _measure(conn: duckdb.DuckDBPyConnection, w: dict[str, Any], until: date) -> dict[str, Any]:
    """His rate on the first ``needed`` opportunities, net of the league on those dates."""
    m = MEASURES[w["measure"]]
    games = conn.execute(
        f"""WITH his AS (
            SELECT game_pk, game_date::DATE AS day, {_club(m.side)} AS club, ({m.value}) AS v,
                   row_number() OVER (ORDER BY game_date, game_pk, at_bat_number, pitch_number) n
            FROM statcast_all_pitches WHERE season = ? AND game_type = 'R' AND {m.side} = ?
              AND game_date::DATE BETWEEN ? AND ? AND {m.counts})
        SELECT game_pk, max(day), any_value(club), sum(v), count(v) FROM his WHERE n <= ?
        GROUP BY game_pk ORDER BY 2, 1""",
        [until.year, w["player_id"], w["opens"], until, w["needed"]],
    ).fetchall()
    last = games[-1][1]
    league = conn.execute(
        f"""SELECT avg({m.value}) FROM statcast_all_pitches WHERE season = ? AND game_type = 'R'
        AND game_date::DATE BETWEEN ? AND ? AND {m.counts}""",
        [until.year, w["opens"], last],
    ).fetchone()
    role = "hitter"
    if m.side == "pitcher":
        row = conn.execute(
            """SELECT count(DISTINCT game_pk) FROM (
                SELECT game_pk, arg_min(pitcher, at_bat_number * 100 + pitch_number) AS first
                FROM statcast_all_pitches WHERE season = ? AND game_type = 'R'
                  AND game_date::DATE BETWEEN ? AND ? GROUP BY game_pk, inning_topbot)
            WHERE first = ?""",
            [until.year, w["opens"], last, w["player_id"]],
        ).fetchone()
        role = "starter" if row and row[0] * 2 >= len(games) else "reliever"
    n = sum(g[4] for g in games)
    rate = sum(g[3] for g in games) / n
    k = len(games)
    # Ratio estimator by game: trips to the plate on one day are not independent.
    spread = sum((g[3] - rate * g[4]) ** 2 for g in games)
    return {
        "n": n,
        "games": k,
        "value": round(rate - float(league[0]), 5) if league else None,
        "standard_error": round(math.sqrt(spread * k / (k - 1)) / n, 5) if k > 1 else None,
        "clubs": sorted({g[2] for g in games}),
        "role": role,
        "last_day": last.isoformat(),
    }


def _verdict(w: dict[str, Any], value: float, se: float | None) -> str:
    """Held, disconfirmed, or unresolved when the interval allows both."""
    side = 1 if w["prediction"] > w["baseline"] else -1
    moved, wide = side * (value - w["baseline"]), 1.645 * (se if se is not None else math.inf)
    if moved - wide >= w["meaningful"]:
        return "held"
    return "disconfirmed" if moved + wide < w["meaningful"] else "unresolved"


@dataclass(frozen=True)
class WatchBook(Ledger):
    """The file of watches, the ideas declined, and what became of each."""

    @property
    def path(self) -> Path:
        """The file; the kind is part of its name."""
        return self.folder / f"watches-{self.kind}.jsonl"

    @staticmethod
    def _state(lines: list[dict]) -> dict[str, dict[str, Any]]:
        """Newest version of each watch, with its last closing line, by id."""
        out: dict[str, dict[str, Any]] = {}
        for x in lines:
            d = x["data"]
            if x["event"] == "watch":
                if d["replaces"]:
                    out[d["replaces"]]["closed"] = x
                out[d["id"]] = {"watch": d, "closed": None}
            elif x["event"] == "closed":
                out[d["id"]]["closed"] = x
        return out

    def add(
        self, watch: Watch, now: datetime, *, replaces: str | None = None, reason: str = ""
    ) -> dict[str, Any]:
        """File one watch before its window opens.

        Args:
            watch: The claim.
            now: The clock.
            replaces: Id of an open watch this one corrects. The old one stays on file and is
                never graded.
            reason: Why, when it replaces one.

        Raises:
            LedgerError: If the window has opened, the evidence was not in yet, or an open
                watch already covers this player and measure.
        """
        watch.check()
        if watch.opens <= baseball_day(now):
            raise LedgerError("the window has opened: too late to predict it")
        if now.tzinfo is None or now < available_at(watch.evidence_through):
            raise LedgerError("that day's games were not available yet")
        if replaces and not reason:
            raise LedgerError("a correction needs a reason")
        data = {"kind": self.kind, "id": watch.id, **_plain(asdict(watch)),
                "replaces": replaces, "reason": reason}  # fmt: skip

        def check(lines: list[dict]) -> dict | None:
            state = self._state(lines)
            for x in lines:
                if x["event"] == "watch" and x["data"] == data:
                    return x
            if replaces:
                old = state.get(replaces)
                if old is None or old["closed"]:
                    raise LedgerError("only an open watch can be corrected")
                if (old["watch"]["player_id"], old["watch"]["measure"]) != (
                    watch.player_id, watch.measure
                ):  # fmt: skip
                    raise LedgerError("a correction keeps the player and the measure")
                if replaces == watch.id:
                    raise LedgerError("a correction needs a new window, so both stay on file")
            for wid, s in state.items():
                d = s["watch"]
                if wid == watch.id or (
                    wid != replaces
                    and not s["closed"]
                    and (d["player_id"], d["measure"]) == (watch.player_id, watch.measure)
                    and d["opens"] <= data["closes"]
                    and data["opens"] <= d["closes"]
                ):
                    raise LedgerError("a watch for this player and measure is already on file")
            return None

        return self._append("watch", data, now, check)

    def decline(self, who: str, claim: str, reason: str, now: datetime) -> dict[str, Any]:
        """Keep an idea that was looked at and not watched."""
        data = {"player": who, "claim": claim, "reason": reason}
        return self._append(
            "declined", data, now,
            lambda lines: next((x for x in lines if x["data"] == data), None),
        )  # fmt: skip

    def check(
        self, wid: str, conn: duckdb.DuckDBPyConnection, source_sha256: str, now: datetime,
        *, recheck: bool = False,
    ) -> dict[str, Any]:  # fmt: skip
        """Look at one watch, and grade it if both gates are open.

        Args:
            wid: The watch.
            conn: Read connection to the store.
            source_sha256: Hash of the store.
            now: The clock. Games it could not have seen are not read.
            recheck: Read a graded watch again after a source correction. A changed value is
                added as a correction; the first one stays.

        Returns:
            ``status`` and, only once graded, the value. Statuses that close a watch: graded,
            insufficient_support, team_change, changed_role. ``data_failure`` is filed and
            can be tried again; ``not_due`` and ``waiting`` write nothing.
        """
        if now.tzinfo is None or not _is_sha(source_sha256):
            raise LedgerError("a clock with a time zone and a snapshot hash are required")
        found = self._state(self.lines()).get(wid)
        if found is None:
            raise LedgerError("no such watch")
        w, closed = found["watch"], found["closed"]
        if closed and closed["event"] == "watch":
            return {"id": wid, "status": "superseded"}
        if closed and not (recheck and closed["data"]["status"] == "graded"):
            return closed["data"]
        today = baseball_day(now)
        if today < date.fromisoformat(w["remind_on"]):
            return {"id": wid, "status": "not_due", "remind_on": w["remind_on"]}
        yesterday = date.fromordinal(today.toordinal() - 1)
        if now < available_at(yesterday):
            yesterday = date.fromordinal(yesterday.toordinal() - 1)
        closes = date.fromisoformat(w["closes"])
        until = min(yesterday, closes)
        data: dict[str, Any] = {"id": wid, "through": until.isoformat(),
                                "source_sha256": source_sha256}  # fmt: skip
        try:
            _require_complete(conn, until.year, until)
        except GradingError as exc:
            data |= {"status": "data_failure", "why": str(exc)}
            return self._append("look", data, now, lambda _: None)["data"]
        have = _count(conn, w, until)
        if have < w["needed"]:
            if yesterday < closes:
                return {"id": wid, "status": "waiting", "have": have, "needed": w["needed"]}
            data |= {"status": "insufficient_support", "have": have, "needed": w["needed"]}
            return self._append("closed", data, now, self._once(wid))["data"]
        seen = _measure(conn, w, until)
        if w["tied_to_club"] and seen["clubs"] != [w["club"]]:
            data |= {"status": "team_change", "clubs": seen["clubs"]}
        elif seen["role"] != w["role"]:
            data |= {"status": "changed_role", "role": seen["role"]}
        else:
            data |= {"status": "graded", **seen,
                     "moved_club": seen["clubs"] != [w["club"]],
                     "verdict": _verdict(w, seen["value"], seen["standard_error"])}  # fmt: skip
        if closed:
            if all(closed["data"].get(k) == data.get(k) for k in ("status", "n", "value")):
                return closed["data"]
            data["corrects_seq"] = closed["seq"]
            return self._append("closed", data, now, lambda _: None)["data"]
        return self._append("closed", data, now, self._once(wid))["data"]

    def _once(self, wid: str) -> Any:
        """Under the lock: another check may have closed it first."""
        return lambda lines: self._state(lines)[wid]["closed"]

    def due(self, now: datetime) -> list[str]:
        """Open watches whose reminder has come."""
        today = baseball_day(now).isoformat()
        return [
            wid for wid, s in self._state(self.lines()).items()
            if not s["closed"] and s["watch"]["remind_on"] <= today
        ]  # fmt: skip

    def report(self, now: datetime, scheduled: list[date] | None = None) -> dict[str, Any]:
        """Every state counted, and squared error weighted by opportunities.

        Args:
            now: The clock.
            scheduled: Unused; watches carry their own dates.
        """
        lines = self.lines()
        state = self._state(lines)
        status: dict[str, int] = {}
        verdicts: dict[str, int] = {}
        error = {"prediction": 0.0, "baseline": 0.0, "persistence": 0.0}
        total, beat = 0, 0
        for s in state.values():
            w, end = s["watch"], s["closed"]
            name = ("open" if end is None else "superseded" if end["event"] == "watch"
                    else end["data"]["status"])  # fmt: skip
            status[name] = status.get(name, 0) + 1
            if end is None or name != "graded":
                continue
            r = end["data"]
            verdicts[r["verdict"]] = verdicts.get(r["verdict"], 0) + 1
            miss = {k: (r["value"] - w[k]) ** 2 for k in error}
            beat += miss["prediction"] < miss["baseline"]
            total += r["n"]
            for k in error:
                error[k] += r["n"] * miss[k]
        return {
            "kind": self.kind,
            "watches": len(state),
            "declined": sum(x["event"] == "declined" for x in lines),
            "status": status,
            "verdicts": verdicts,
            "beat_baseline": beat,
            "corrections": sum("corrects_seq" in x["data"] for x in lines),
            "data_failures": sum(x["event"] == "look" for x in lines),
            "overdue": len(self.due(now)),
            "rmse": {k: math.sqrt(v / total) if total else None for k, v in error.items()},
        }
