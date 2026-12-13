"""Private paired bullpen decisions under frozen workload and risk assumptions."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Annotated, Any, Literal, Self

from pydantic import AfterValidator, Field, model_validator

from padres_analytics.learn.lab import Digest, Record, Text, _unique

Key = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_.-]+$")]


def _timestamp(value: str) -> datetime:
    if not value.endswith("Z") or "T" not in value:
        raise ValueError("Use UTC timestamps ending in Z")
    return datetime.fromisoformat(value)


def _distinct(values: list[str]) -> list[str]:
    if not values or len(set(values)) != len(values):
        raise ValueError("Expected distinct nonempty IDs")
    return values


Keys = Annotated[list[Key], AfterValidator(_distinct)]
Stamp = Annotated[str, Field(pattern=r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{1,6})?Z$")]


class Evidence(Record):
    """Cutoff and expiry proof."""

    id: Key
    sha256: Digest
    known_at: Stamp
    through: Stamp
    valid_until: Stamp
    status: Literal["pass", "fail", "not_run"]


class Option(Record):
    """One fully paired alternative or documented exclusion."""

    id: Key
    eligibility: Literal["yes", "no", "unknown"]
    reason: Text
    evidence: Keys
    outcomes: dict[Key, list[Annotated[int, Field(ge=0)]]] | None


class Policy(Record):
    """Thresholds are inputs, never learned from winners."""

    id: Key
    minimum: Annotated[Decimal | int, Field(gt=0)]
    max_downside: Annotated[Decimal | int, Field(ge=0)]
    percent: int = Field(ge=1, le=49)


class Packet(Record):
    """One frozen decision, no live execution mode."""

    version: int = Field(ge=1, le=1)
    case_id: Key
    revision: int = Field(gt=0)
    previous: Digest | None
    mode: Literal["synthetic", "retrospective"]
    cutoff: Stamp
    decision_at: Stamp
    expires: Stamp
    games: Keys
    policy: Policy
    evidence: list[Evidence] = Field(min_length=1)
    model: Text
    draws: Keys
    scenarios: Keys
    options: list[Option] = Field(min_length=2)

    @model_validator(mode="after")
    def consistent(self) -> Self:
        """Validate the common draw space and knowledge boundary."""
        if (self.revision == 1) != (self.previous is None):
            raise ValueError("previous must identify the preceding revision")
        if not _timestamp(self.cutoff) <= _timestamp(self.decision_at) < _timestamp(self.expires):
            raise ValueError("cutoff, decision_at or expires out of order")
        if "base" not in self.scenarios:
            raise ValueError("scenarios must include base")
        _distinct([e.id for e in self.evidence])
        _distinct([o.id for o in self.options])
        if not any(o.id == "hold" and o.eligibility == "yes" for o in self.options):
            raise ValueError("options must include eligible hold")
        for e in self.evidence:
            if not _timestamp(e.through) <= _timestamp(e.known_at) <= _timestamp(self.cutoff):
                raise ValueError(f"evidence.{e.id}.known_at precedes through or exceeds cutoff")
        for o in self.options:
            if (o.outcomes is None) != (o.eligibility != "yes"):
                raise ValueError(f"options.{o.id}.outcomes contradict eligibility")
            if o.outcomes is not None and (
                set(o.outcomes) != set(self.scenarios)
                or any(len(v) != len(self.draws) for v in o.outcomes.values())
            ):
                raise ValueError(f"options.{o.id}.outcomes incomplete or unpaired")
        return self


def _display(value: Fraction) -> str:
    scaled = round(value * 1_000_000)
    return f"{Decimal(scaled).scaleb(-6):.6f}"


def decide(raw: str) -> dict[str, Any]:
    """Choose only a unique, robust winner over standing pat."""
    packet = Packet.model_validate(json.loads(raw, object_pairs_hook=_unique, parse_float=Decimal))
    source = json.loads(raw)
    encoded = json.dumps(source, sort_keys=True, separators=(",", ":"), allow_nan=False)
    result = {
        k: source[k]
        for k in (
            "version",
            "mode",
            "case_id",
            "revision",
            "previous",
            "policy",
            "model",
            "cutoff",
            "expires",
        )
    }
    comparisons = []
    reasons = set()
    result.update(
        input_sha256=hashlib.sha256(encoded.encode()).hexdigest(),
        evaluator_version="series-v1",
        publishable=False,
        comparisons=comparisons,
    )

    def finish(disposition: str, selected: str | None = None) -> dict[str, Any]:
        return dict(result, disposition=disposition, selected=selected, reasons=sorted(reasons))

    ids = {e.id for e in packet.evidence}
    for e in packet.evidence:
        if e.status != "pass":
            code = "FAILED" if e.status == "fail" else "NOT_RUN"
            reasons.add(f"EVIDENCE_{code}/{e.id}")
        if _timestamp(e.valid_until) <= _timestamp(packet.decision_at):
            reasons.add(f"EVIDENCE_STALE/{e.id}")
    for o in packet.options:
        reasons.update(f"EVIDENCE_MISSING/{i}" for i in set(o.evidence) - ids)
    if reasons:
        return finish("blocked")
    reasons.update(
        f"ELIGIBILITY_UNKNOWN/{o.id}" for o in packet.options if o.eligibility == "unknown"
    )
    if reasons:
        return finish("defer")
    reasons.update(f"INELIGIBLE/{o.id}" for o in packet.options if o.eligibility == "no")
    outcomes = {o.id: o.outcomes for o in packet.options if o.outcomes is not None}
    hold = outcomes.pop("hold")
    if not outcomes:
        reasons.add("NO_ALTERNATIVE")
        return finish("hold", "hold")
    policy = packet.policy
    n = len(packet.draws)
    index = (policy.percent * n - 1) // 100
    qualified = {}
    for name, values in sorted(outcomes.items()):
        totals = {}
        lower = {}
        for scenario in sorted(values):
            gains = [a - b for a, b in zip(hold[scenario], values[scenario], strict=True)]
            totals[scenario] = sum(gains)
            lower[scenario] = sorted(gains)[index]
        passed = True
        for scenario, total in totals.items():
            gain = Fraction(total, n)
            margin = gain - Fraction(policy.minimum)
            downside = Fraction(lower[scenario]) + Fraction(policy.max_downside)
            if margin < 0:
                reasons.add(f"BELOW_MINIMUM/{name}/{scenario}")
            if downside < 0:
                reasons.add(f"DOWNSIDE/{name}/{scenario}")
            ok = margin >= 0 and downside >= 0
            passed = passed and ok
            comparisons.append(
                {
                    "option": name,
                    "scenario": scenario,
                    "sum_gain": total,
                    "count": n,
                    "mean_gain": _display(gain),
                    "lower_gain": lower[scenario],
                    "mean_margin": _display(margin),
                    "downside_margin": _display(downside),
                    "pass": ok,
                    "binding_mean": total == min(totals.values()),
                    "binding_downside": lower[scenario] == min(lower.values()),
                }
            )
        if passed:
            qualified[name] = totals
    if not qualified:
        return finish("hold", "hold")
    winners = set()
    for scenario in packet.scenarios:
        best = max(v[scenario] for v in qualified.values())
        leaders = [k for k, v in qualified.items() if v[scenario] == best]
        if len(leaders) > 1:
            reasons.add("TIE")
            return finish("defer")
        winners.add(leaders[0])
    if len(winners) > 1:
        reasons.add("REVERSAL")
        return finish("defer")
    reasons.add("CLEAR")
    return finish("prefer", winners.pop())


def replay(path: Path, out: Path) -> str:
    """Publish a complete local file atomically without replacing other evidence."""
    result = decide(path.read_text(encoding="utf-8"))
    data = json.dumps(result, sort_keys=True, indent=2).encode() + b"\n"
    with NamedTemporaryFile(dir=out.parent) as tmp:
        tmp.write(data)
        tmp.flush()
        try:
            out.hardlink_to(tmp.name)
        except FileExistsError:
            if out.read_bytes() != data:
                raise
    return result["disposition"]
