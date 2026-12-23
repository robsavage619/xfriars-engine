"""A private, append-only record of forecasts written before their games are played.

One JSON line per event, each holding the hash of the line before it, so an edit, a deletion
or a reordering shows. Cutting lines off the end does not show by itself: note ``head()``
somewhere else and pass it to ``verify()``.

Real and simulated records live in separate files and a file refuses the other kind. The
clock is always passed in. A forecast is dated by that clock and its evidence may be at most
``MAX_EVIDENCE_AGE`` old, so a day that was missed stays missed. Every eligible subject of a
run needs a line, a forecast or an abstention; anything else is reported as a gap.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import math
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

Kind = Literal["real", "simulated"]
START = "0" * 64
MAX_EVIDENCE_AGE = timedelta(days=2)  # older evidence could sit beside games already played
SCORING_RULES = ("log_loss_per_pa",)
# The last time zone with games. A UTC clock turns to tomorrow while tonight's are still on.
BASEBALL_CLOCK = ZoneInfo("America/Los_Angeles")
FIELDS = (
    "kind", "made_at", "as_of", "snapshot_sha256", "model_version", "subject_id", "eligible",
    "abstained", "reason", "prediction", "alternatives", "horizon", "matures_when",
    "scoring_rule",
)  # fmt: skip
IDENTITY = ("kind", "as_of", "model_version", "subject_id", "horizon")


class LedgerError(ValueError):
    """The entry broke a rule or the file was altered; nothing was written."""


def baseball_day(now: datetime) -> date:
    """The day ``now`` falls on where the last games are played; a bare time is taken as is."""
    return (now.astimezone(BASEBALL_CLOCK) if now.tzinfo else now).date()


def saw_whole_day(refreshed: datetime | None, day: date) -> bool:
    """Whether a schedule refreshed then, by the store's Pacific clock, holds all of ``day``.

    The schedule lists finished games only, so one still being played after midnight is not
    late on it, it is absent. The nightly sync runs at 3:30 am. A game suspended to another
    day stays absent until it ends, and this cannot see that.
    """
    return refreshed is not None and refreshed >= datetime.combine(day, time(3)) + timedelta(days=1)


def _sha(value: Any) -> str:
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(text.encode()).hexdigest()


def _is_sha(value: Any) -> bool:
    return isinstance(value, str) and len(value) == 64 and set(value) <= set("0123456789abcdef")


def _check_prediction(p: dict[str, Any]) -> None:
    try:
        lo, mid, hi = (float(p[k]) for k in ("lo", "p", "hi"))
    except (KeyError, TypeError, ValueError) as exc:
        raise LedgerError("a prediction needs numbers for p, lo and hi") from exc
    if not 0 < lo <= mid <= hi < 1:
        raise LedgerError("a prediction needs 0 < lo <= p <= hi < 1")


def _check_alternatives(rivals: Any) -> None:
    try:
        names = [r["name"] for r in rivals]
        ok = all(set(r) == {"name", "p"} and 0 < float(r["p"]) < 1 for r in rivals)
    except (KeyError, TypeError, ValueError) as exc:
        raise LedgerError("each alternative needs a name and a p") from exc
    if not ok or len(set(names)) != len(names):
        raise LedgerError("alternatives need different names and 0 < p < 1")


def _loss(p: float, outcome: dict[str, Any]) -> float:
    reached, pa = outcome["reached"], outcome["pa"]
    return -(reached * math.log(p) + (pa - reached) * math.log(1 - p))


def _rivals(part: list[tuple[dict, dict]]) -> dict[str, dict[str, Any]]:
    """Log loss each alternative saves against the prediction, on the forecasts that hold both."""
    out = {}
    for name in sorted({a["name"] for r, _ in part for a in r["alternatives"]}):
        saved: dict[int, list[float]] = {}
        n = 0
        for r, o in part:
            p = next((a["p"] for a in r["alternatives"] if a["name"] == name), None)
            if p is None or not o["pa"]:
                continue
            n += 1
            mine = saved.setdefault(r["subject_id"], [0.0, 0.0])
            mine[0] += _loss(r["prediction"]["p"], o) - _loss(p, o)
            mine[1] += o["pa"]
        pa = sum(v[1] for v in saved.values())
        gain = sum(v[0] for v in saved.values()) / pa if pa else None
        k = len(saved)
        # One hitter's forecasts overlap, so the error counts hitters and not forecasts.
        se = (
            (k / (k - 1) * sum((d - gain * m) ** 2 for d, m in saved.values())) ** 0.5 / pa
            if gain is not None and k > 1
            else None
        )
        out[name] = {"n": n, "subjects": k, "gain_per_pa": gain, "standard_error": se}
    return out


@dataclass(frozen=True)
class Ledger:
    """One ledger file holding one kind of record."""

    folder: Path
    kind: Kind

    @property
    def path(self) -> Path:
        """The file; the kind is part of its name."""
        return self.folder / f"forecasts-{self.kind}.jsonl"

    def lines(self, expected_head: str | None = None) -> list[dict[str, Any]]:
        """Every line, after checking the chain.

        Raises:
            LedgerError: If a line was changed, removed, moved or cut short, or the last hash
                is not ``expected_head``.
        """
        prev, out = START, []
        text = self.path.read_text() if self.path.exists() else ""
        for n, raw in enumerate(text.splitlines(), 1):
            try:
                line = json.loads(raw)
                body = {k: line[k] for k in ("seq", "at", "event", "data", "prev")}
                ok = line["hash"] == _sha(body) and line["prev"] == prev and line["seq"] == n
            except (json.JSONDecodeError, KeyError, TypeError) as exc:
                raise LedgerError(f"line {n} cannot be read") from exc
            if not ok:
                raise LedgerError(f"line {n} does not follow from the line before it")
            prev = line["hash"]
            out.append(line)
        if text and not text.endswith("\n"):
            raise LedgerError("the last line was cut short")
        if expected_head is not None and prev != expected_head:
            raise LedgerError("the ledger does not end where it was last seen to end")
        return out

    def head(self) -> str:
        """Hash of the last line, to be noted outside the file."""
        lines = self.lines()
        return lines[-1]["hash"] if lines else START

    def verify(self, expected_head: str | None = None) -> int:
        """Check the chain and return the number of lines."""
        return len(self.lines(expected_head))

    def _append(self, event: str, data: dict[str, Any], now: datetime, check: Any) -> dict:
        """Run ``check(lines)`` and append under one lock; a returned line means: already there."""
        self.folder.mkdir(parents=True, exist_ok=True)
        with self.path.open("a") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            lines = self.lines()
            if lines and now < datetime.fromisoformat(lines[-1]["at"]):
                raise LedgerError("the clock is behind the last line")
            if (found := check(lines)) is not None:
                return found
            prev = lines[-1]["hash"] if lines else START
            body = {"seq": len(lines) + 1, "at": now.isoformat(), "event": event, "data": data,
                    "prev": prev}  # fmt: skip
            line = {**body, "hash": _sha(body)}
            f.write(json.dumps(line, sort_keys=True, allow_nan=False) + "\n")
            f.flush()
            return line

    def start_run(
        self, as_of: date, model_version: str, eligible: list[int], now: datetime
    ) -> dict[str, Any]:
        """Name every eligible subject before any forecast, so a silent omission shows."""
        self._fresh(as_of, now)
        data = {"as_of": as_of.isoformat(), "model_version": model_version,
                "eligible": sorted(set(eligible))}  # fmt: skip

        def check(lines: list[dict]) -> dict | None:
            for line in lines:
                d = line["data"]
                if line["event"] == "run" and all(
                    d[k] == data[k] for k in ("as_of", "model_version")
                ):
                    if d == data:
                        return line
                    raise LedgerError("that day already has a run with other eligible subjects")
            return None

        return self._append("run", data, now, check)

    def add(self, record: dict[str, Any], now: datetime) -> str:
        """Append one forecast, abstention or ineligible subject.

        Args:
            record: The fields in ``FIELDS``; ``record_id`` is optional and must match.
            now: The clock.

        Returns:
            The record id. The same record again returns the same id and writes nothing.

        Raises:
            LedgerError: If the record is incomplete, backdated, of the other kind, or repeats
                a subject, day, model and horizon with a different answer.
        """
        rec = {k: v for k, v in record.items() if k != "record_id"}
        if set(rec) != set(FIELDS):
            raise LedgerError(f"fields must be exactly {list(FIELDS)}")
        if rec["kind"] != self.kind:
            raise LedgerError(f"this file holds {self.kind} records only")
        as_of, made_at = date.fromisoformat(rec["as_of"]), datetime.fromisoformat(rec["made_at"])
        if made_at != now:
            raise LedgerError("made_at must be the clock's time")
        self._fresh(as_of, now)
        if not _is_sha(rec["snapshot_sha256"]) or not rec["model_version"]:
            raise LedgerError("a snapshot hash and a model version are required")
        if rec["scoring_rule"] not in SCORING_RULES:
            raise LedgerError(f"scoring_rule must be one of {SCORING_RULES}")
        if rec["horizon"].get("unit") != "PA" or int(rec["horizon"].get("n", 0)) < 1:
            raise LedgerError("horizon must be a number of PA")
        if date.fromisoformat(rec["matures_when"]) <= as_of:
            raise LedgerError("matures_when is the last day to wait and must follow as_of")
        if rec["eligible"] and not rec["abstained"]:
            _check_prediction(rec["prediction"])
            _check_alternatives(rec["alternatives"])
        elif rec["prediction"] is not None or not rec["reason"]:
            raise LedgerError("an abstention or ineligible subject needs a reason and no number")
        rid = _sha({k: rec[k] for k in IDENTITY})[:20]
        if record.get("record_id", rid) != rid:
            raise LedgerError("record_id does not match the record")

        def check(lines: list[dict]) -> dict | None:
            runs = [r["data"] for r in lines if r["event"] == "run"]
            if not any(
                r["as_of"] == rec["as_of"]
                and r["model_version"] == rec["model_version"]
                and (rec["subject_id"] in r["eligible"]) == bool(rec["eligible"])
                for r in runs
            ):
                raise LedgerError("no run on file lists this subject that way")
            for line in lines:
                if line["event"] == "forecast" and line["data"]["record_id"] == rid:
                    same = all(line["data"][k] == rec[k] for k in FIELDS if k != "made_at")
                    if same:
                        return line
                    raise LedgerError("a different answer is already on file for this forecast")
            return None

        self._append("forecast", {**rec, "record_id": rid}, now, check)
        return rid

    @staticmethod
    def _fresh(as_of: date, now: datetime) -> None:
        if as_of > baseball_day(now):
            raise LedgerError("as_of is after the clock")
        if baseball_day(now) - as_of > MAX_EVIDENCE_AGE:
            raise LedgerError("too late: games after as_of may have been played")

    def grade(
        self, record_id: str, pa: int, reached: int, first_game: date | None,
        data_through: date, snapshot_sha256: str, now: datetime,
    ) -> dict[str, Any]:  # fmt: skip
        """Record what happened over the horizon, which opens the day after the forecast was made.

        A forecast is due when the plate appearances are in, or once ``matures_when`` has
        passed, when it is stored as incomplete. A later, different result is appended as a
        correction and the first one stays.
        """
        if not _is_sha(snapshot_sha256) or not 0 <= reached <= pa:
            raise LedgerError("a snapshot hash and 0 <= reached <= pa are required")
        if data_through >= baseball_day(now):
            raise LedgerError("data_through must be a day that is over")

        def check(lines: list[dict]) -> dict | None:
            rec = next((r["data"] for r in lines if r["event"] == "forecast"
                        and r["data"]["record_id"] == record_id), None)  # fmt: skip
            if rec is None:
                raise LedgerError("no such forecast")
            if rec["prediction"] is None:
                raise LedgerError("nothing to grade: no number was given")
            n, last_day = rec["horizon"]["n"], date.fromisoformat(rec["matures_when"])
            made = baseball_day(datetime.fromisoformat(rec["made_at"]))
            if pa > n:
                raise LedgerError("count only the plate appearances inside the horizon")
            if (pa > 0) != (first_game is not None) or (
                first_game is not None and not made < first_game <= min(data_through, last_day)
            ):
                raise LedgerError(
                    "the games must fall after the day it was made and inside the window"
                )
            if pa < n and data_through < last_day:
                raise LedgerError("not due: the horizon is still open")
            data["complete"] = pa == n
            before = [r for r in lines if r["event"] == "outcome"
                      and r["data"]["record_id"] == record_id]  # fmt: skip
            if before:
                if all(before[-1]["data"][k] == data[k] for k in ("pa", "reached")):
                    return before[-1]
                data["corrects_seq"] = before[-1]["seq"]
            return None

        data: dict[str, Any] = {
            "record_id": record_id, "pa": pa, "reached": reached,
            "first_game": first_game.isoformat() if first_game else None,
            "data_through": data_through.isoformat(), "snapshot_sha256": snapshot_sha256,
        }  # fmt: skip
        return self._append("outcome", data, now, check)

    def report(self, now: datetime, scheduled: list[date] | None = None) -> dict[str, Any]:
        """Counts of every state, and scores for complete and incomplete horizons apart.

        Args:
            now: The clock.
            scheduled: Days a run was due; those without one are listed as missed.
        """
        lines, today = self.lines(), baseball_day(now)
        by: dict[str, list[dict]] = {"run": [], "forecast": [], "outcome": []}
        for line in lines:
            by[line["event"]].append(line["data"])
        final = {o["record_id"]: o for o in by["outcome"]}
        calls = [r for r in by["forecast"] if r["prediction"] is not None]
        done = [r for r in calls if r["record_id"] in final]
        waiting = [r for r in calls if r["record_id"] not in final]
        have = {(r["as_of"], r["model_version"], r["subject_id"]) for r in by["forecast"]}
        ran = {r["as_of"] for r in by["run"]}
        out: dict[str, Any] = {
            "kind": self.kind,
            "runs": len(by["run"]),
            "eligible": sum(len(r["eligible"]) for r in by["run"]),
            "forecasts": len(calls),
            "abstained": sum(r["eligible"] and r["abstained"] for r in by["forecast"]),
            "ineligible": sum(not r["eligible"] for r in by["forecast"]),
            "gaps": sum((r["as_of"], r["model_version"], s) not in have
                        for r in by["run"] for s in r["eligible"]),
            "missed_runs": [d.isoformat() for d in scheduled or []
                            if d <= today and d.isoformat() not in ran],
            "open": sum(date.fromisoformat(r["matures_when"]) >= today for r in waiting),
            "overdue": sum(date.fromisoformat(r["matures_when"]) < today for r in waiting),
            "corrections": sum("corrects_seq" in o for o in by["outcome"]),
            "no_plate_appearances": sum(final[r["record_id"]]["pa"] == 0 for r in done),
        }  # fmt: skip
        for name, want in (("complete", True), ("incomplete", False)):
            part = [(r, final[r["record_id"]]) for r in done
                    if final[r["record_id"]]["complete"] is want]  # fmt: skip
            pa = sum(o["pa"] for _, o in part)
            loss = sum(_loss(r["prediction"]["p"], o) for r, o in part)
            expected = sum(r["prediction"]["p"] * o["pa"] for r, o in part)
            out[name] = {
                "n": len(part),
                "subjects": len({r["subject_id"] for r, _ in part}),
                "pa": pa,
                "log_loss_per_pa": loss / pa if pa else None,
                "expected_rate": expected / pa if pa else None,
                "actual_rate": sum(o["reached"] for _, o in part) / pa if pa else None,
                "alternatives": _rivals(part),
            }
        return out
