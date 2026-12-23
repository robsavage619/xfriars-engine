"""A private record of players who became different, kept apart from whether they got better.

Three dates never mix. ``onset_est`` is when the change is thought to have begun and may be
revised. ``alerted_at`` is when the engine first said so, and no later entry moves it. The
performance verdict has its own entry, graded on games played after the alert. A real change that
helped nobody is still a correct observation.

Uses the hash-chained file of ``forecast_ledger``, one for real and one for simulated records.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Literal

from padres_analytics.study.forecast_ledger import (
    BASEBALL_CLOCK,
    Ledger,
    LedgerError,
    _is_sha,
    baseball_day,
)

Behavior = Literal["persisted", "reverted", "unclear"]
Verdict = Literal["helped", "hurt", "made no real difference", "unresolved"]


def available_at(game_day: date) -> datetime:
    """First moment a game day's rows can be used: 3 am Pacific the next day, as the sync has it."""
    return datetime.combine(game_day + timedelta(days=1), time(3), BASEBALL_CLOCK)


def verdict(lo: float, hi: float, margin: float) -> Verdict:
    """What an interval on the performance change allows, given a margin set before looking."""
    if not lo <= hi or margin <= 0:
        raise ValueError("need lo <= hi and a positive margin")
    if lo > margin:
        return "helped"
    if hi < -margin:
        return "hurt"
    return "made no real difference" if -margin <= lo and hi <= margin else "unresolved"


@dataclass(frozen=True)
class Observation:
    """One dated claim that a player's process changed, with what would prove it wrong."""

    player_id: int
    role: Literal["hitter", "pitcher"]
    family: str
    feature: str
    unit: str
    evidence: Literal["process", "outcome"]
    as_of: date
    status: Literal["alert", "watch"]
    onset_est: date
    onset_lo: date
    onset_hi: date
    opportunity: str
    n_before: int
    n_after: int
    baseline: float
    shift: float
    lo: float
    hi: float
    strongest_rival: str
    evidence_against: str
    falsified_if: str
    next_observation: str
    review_on: date
    outcome_unit: str
    outcome_margin: float
    source: str
    source_sha256: str
    rule: str
    rule_commit: str

    def check(self) -> None:
        """Refuse a claim that is undated, unfalsifiable or built on nothing.

        Raises:
            LedgerError: Naming the first rule it breaks.
        """
        if not self.onset_lo <= self.onset_est <= self.onset_hi <= self.as_of < self.review_on:
            raise LedgerError("onset must fall by as_of, and the review after it")
        if not self.lo <= self.shift <= self.hi:
            raise LedgerError("the shift must lie inside its interval")
        if self.status == "alert" and self.lo <= 0 <= self.hi:
            raise LedgerError("an alert's interval cannot include no change; record a watch")
        if min(self.n_before, self.n_after) < 1 or self.outcome_margin <= 0:
            raise LedgerError("both spans need opportunities, and the outcome margin must be set")
        if not _is_sha(self.source_sha256):
            raise LedgerError("a snapshot hash is required")
        for f in fields(self):
            if getattr(self, f.name) in ("", None):
                raise LedgerError(f"{f.name} is required")

    @property
    def change(self) -> tuple[int, str, str, bool]:
        """Which change this is: later looks at the same one are not new alerts."""
        return self.player_id, self.family, self.feature, self.shift > 0


def _plain(data: dict[str, Any]) -> dict[str, Any]:
    return {k: v.isoformat() if isinstance(v, date) else v for k, v in data.items()}


@dataclass(frozen=True)
class ChangeRecord(Ledger):
    """The file of observations, what became of the behavior, and what it did to results."""

    @property
    def path(self) -> Path:
        """The file; the kind is part of its name."""
        return self.folder / f"changes-{self.kind}.jsonl"

    def observe(self, obs: Observation, now: datetime) -> dict[str, Any]:
        """Append one observation; ``alerted_at`` is this clock, or the change's first alert.

        Args:
            obs: The claim.
            now: The clock.

        Returns:
            The line written, or the one already there for the same claim on the same evidence.
        """
        obs.check()
        self._fresh(obs.as_of, now)
        if now.tzinfo is None or now < available_at(obs.as_of):
            raise LedgerError("that day's games were not available yet")
        data = {"kind": self.kind, **_plain(asdict(obs))}

        def check(lines: list[dict]) -> dict | None:
            same = [
                x for x in lines if x["event"] == "observation"
                and (x["data"]["player_id"], x["data"]["family"], x["data"]["feature"],
                     x["data"]["shift"] > 0) == obs.change
                and x["data"]["as_of"][:4] == str(obs.as_of.year)
                and x["data"]["rule"] == obs.rule
            ]  # fmt: skip
            for x in same:
                if x["data"]["as_of"] == data["as_of"]:
                    if all(x["data"][k] == v for k, v in data.items()):
                        return x
                    raise LedgerError("a different answer is already on file for that day")
            alerts = [x["data"]["alerted_at"] for x in same if x["data"]["alerted_at"]]
            data["alerted_at"] = (
                alerts[0] if alerts else now.isoformat() if obs.status == "alert" else None
            )
            data["revises_seq"] = same[-1]["seq"] if same else None
            return None

        return self._append("observation", data, now, check)

    def _alert(self, lines: list[dict], seq: int) -> dict[str, Any]:
        found = next((x for x in lines if x["seq"] == seq and x["event"] == "observation"), None)
        if found is None or found["data"]["alerted_at"] is None:
            raise LedgerError("that line is not an alert")
        return found["data"]

    def follow_behavior(
        self, seq: int, state: Behavior, evidence: str, first_day: date, last_day: date,
        n: int, now: datetime,
    ) -> dict[str, Any]:  # fmt: skip
        """Whether the change held on opportunities that came after the alert."""
        data = {"seq_of": seq, "state": state, "evidence": evidence, "n": n,
                "first_day": first_day.isoformat(), "last_day": last_day.isoformat()}  # fmt: skip
        return self._later("behavior", seq, data, first_day, last_day, n, now)

    def grade_results(
        self, seq: int, est: float, lo: float, hi: float, first_day: date, last_day: date,
        n: int, now: datetime,
    ) -> dict[str, Any]:  # fmt: skip
        """What it did to results, by the margin written down when the change was first seen."""
        margin = self._alert(self.lines(), seq)["outcome_margin"]
        if not lo <= est <= hi:
            raise LedgerError("the estimate must lie inside its interval")
        data = {"seq_of": seq, "est": est, "lo": lo, "hi": hi, "margin": margin, "n": n,
                "verdict": verdict(lo, hi, margin), "first_day": first_day.isoformat(),
                "last_day": last_day.isoformat()}  # fmt: skip
        return self._later("result", seq, data, first_day, last_day, n, now)

    def _later(
        self, event: str, seq: int, data: dict[str, Any], first_day: date, last_day: date,
        n: int, now: datetime,
    ) -> dict[str, Any]:  # fmt: skip
        def check(lines: list[dict]) -> dict | None:
            alerted = datetime.fromisoformat(self._alert(lines, seq)["alerted_at"])
            if n < 1 or not baseball_day(alerted) <= first_day <= last_day:
                raise LedgerError("only games after the alert count")
            if now < available_at(last_day):
                raise LedgerError("those games were not available yet")
            return next((x for x in lines if x["event"] == event and x["data"] == data), None)

        return self._append(event, data, now, check)

    def timeline(self, player_id: int, feature: str) -> dict[str, Any]:
        """The three dates and every step between them, as they were known at the time."""
        lines = self.lines()
        obs = [x for x in lines if x["event"] == "observation"
               and x["data"]["player_id"] == player_id
               and x["data"]["feature"] == feature]  # fmt: skip
        seqs = {x["seq"] for x in obs}
        later = [x for x in lines if x["data"].get("seq_of") in seqs]
        firm = [x["at"] for x in later
                if x["event"] == "result" and x["data"]["verdict"] != "unresolved"]  # fmt: skip
        return {
            "player_id": player_id,
            "feature": feature,
            "onset_est": obs[-1]["data"]["onset_est"] if obs else None,
            "first_alert": next((x["data"]["alerted_at"] for x in obs if x["data"]["alerted_at"]),
                                None),
            "first_verdict": firm[0] if firm else None,
            "steps": sorted(obs + later, key=lambda x: x["seq"]),
        }  # fmt: skip
