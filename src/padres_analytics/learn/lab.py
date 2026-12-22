"""Private, append-only research record. Forecasts and outcomes arrive separately."""

from __future__ import annotations

import hashlib
import json
import math
from collections import defaultdict
from datetime import UTC, date, datetime
from itertools import pairwise
from statistics import mean
from typing import Annotated, Any, Literal, Self

import duckdb
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

Text = Annotated[str, Field(min_length=1, pattern=r"\S")]
Unit = Annotated[float, Field(ge=0, le=1)]
Digest = Annotated[str, Field(pattern="^[a-f0-9]{64}$")]
Area = Literal["knowledge", "forecast", "decision", "research", "calibration"]
Role = Literal["simple", "incumbent", "candidate", "public", "no_memory", "no_agents"]


class Record(BaseModel):
    """Reject unknown fields and coercions at the import boundary."""

    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Arm(Record):
    """One frozen system and total cost on exactly the registered cases."""

    version: Text
    usd: float = Field(ge=0)
    predictions: dict[Text, Unit]


class Exam(Record):
    """Precommit all answers before the first outcome can be observed."""

    kind: Literal["exam"]
    id: Text
    domain: Text
    area: Area
    question: Text
    investigator: Text
    snapshot: Digest
    protocol: Digest
    cutoff: date
    starts: date
    ends: date
    metric: Literal["brier", "mae"]
    minimum_gain: float = Field(gt=0, lt=1)
    blocks: dict[Text, Text] = Field(min_length=1)
    memory: dict[Text, Digest] = Field(default_factory=dict)
    arms: dict[Role, Arm]

    @model_validator(mode="after")
    def paired(self) -> Self:
        """Freeze the denominator and baseline before scoring."""
        if not self.cutoff < self.starts <= self.ends:
            raise ValueError("Invalid cutoff or outcome window")
        if not {"simple", "incumbent", "candidate"} <= self.arms.keys():
            raise ValueError("Need simple, incumbent and candidate")
        if len({a.version for a in self.arms.values()}) != len(self.arms):
            raise ValueError("Each arm requires a distinct version")
        if any(a.predictions.keys() != self.blocks.keys() for a in self.arms.values()):
            raise ValueError("Every arm must answer every registered case")
        return self


class Resolution(Record):
    """A single independent close, including explicit unavailable outcomes."""

    kind: Literal["resolution"]
    id: Text
    exam_digest: Digest
    source: Digest
    reviewer: Text
    outcomes: dict[Text, Unit | None]
    lesson: Text


class Belief(Record):
    """A scoped claim and its disconfirming evidence, preserved by revision."""

    kind: Literal["belief"]
    id: Text
    previous: Digest | None = None
    domain: Text
    claim: Text
    population: Text
    mechanism: Text
    interpretation: Literal["association", "causal", "forecast"]
    effect: Text
    uncertainty: Text
    evidence: list[Text] = Field(min_length=1)
    contrary: Text
    falsifier: Text
    review_on: date
    state: Literal["exploratory", "registered", "supported", "disputed", "retired"]
    exams: list[Text] = Field(default_factory=list)
    lesson: Text
    market: Text


class Review(Record):
    """Explicit human release decision for the private model registry."""

    kind: Literal["review"]
    id: Text
    previous: Digest | None = None
    action: Literal["promote", "rollback"]
    reviewer: Text
    exams: list[Text] = Field(min_length=1)
    reason: Text


Event = Exam | Resolution | Belief | Review
PRIVATE_KINDS = ("decision", "assessment", "config_run")
PARSER = TypeAdapter(Annotated[Event, Field(discriminator="kind")])


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return data


def parse(raw: str) -> Event:
    """Reject repeated IDs rather than overwriting an earlier answer."""
    json.loads(raw, object_pairs_hook=_unique)
    return PARSER.validate_json(raw)


def digest(event: Event) -> str:
    """Hash the typed, normalized record independently of JSON key order."""
    text = json.dumps(event.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def _radius(exam: Exam, role: Role, groups: list[list[str]]) -> float:
    """Half-width of the 95% family interval on the candidate's mean gain over ``role``."""
    ours, theirs = exam.arms["candidate"].predictions, exam.arms[role].predictions
    spans = [2 * mean(abs(ours[k] - theirs[k]) for k in keys) for keys in groups]
    tail = math.log(2 * (len(exam.arms) - 1) / 0.05)
    return math.sqrt(tail * sum(s * s for s in spans) / 2) / len(groups)


def evaluate(exam: Exam, result: Resolution) -> dict[str, Any]:
    """Compare paired losses on equally weighted independent blocks.

    Hoeffding bounds, Bonferroni within this examination. The answers are frozen, so
    each case's loss difference can span at most twice the gap between the two answers;
    the bound uses that span case by case and assumes nothing about the outcomes.
    Independence between blocks requires external review.
    """
    if result.exam_digest != digest(exam) or exam.id != result.id:
        raise ValueError("Resolution does not match the frozen exam")
    if result.reviewer.casefold().strip() == exam.investigator.casefold().strip():
        raise ValueError("Independent reviewer required")
    if result.outcomes.keys() != exam.blocks.keys():
        raise ValueError("Outcome keys must match the registered cohort")
    y = {k: v for k, v in result.outcomes.items() if v is not None}
    if exam.metric == "brier" and any(v not in (0, 1) for v in y.values()):
        raise ValueError("Brier requires binary outcomes")
    groups: dict[str, list[str]] = defaultdict(list)
    for key in sorted(y):
        groups[exam.blocks[key]].append(key)
    report: dict[str, Any] = {
        "n": len(y),
        "missing": len(exam.blocks) - len(y),
        "blocks": len(groups),
        "systems": {},
        "comparisons": {},
        "verdict": "incomplete",
    }
    if not y:
        return report
    losses: dict[Role, list[float]] = {}
    power = 2 if exam.metric == "brier" else 1
    for role, arm in exam.arms.items():
        preds = arm.predictions
        loss = [mean(abs(preds[k] - y[k]) ** power for k in keys) for keys in groups.values()]
        losses[role] = loss
        row = {
            "version": arm.version,
            "loss": mean(loss),
            "usd": arm.usd,
            "usd_per_scored": arm.usd / len(y),
        }
        if power == 2:
            bins = []
            for i in range(10):
                keys = [k for k in y if min(9, int(preds[k] * 10)) == i]
                if keys:
                    bins.append(
                        {
                            "bin": i,
                            "n": len(keys),
                            "forecast": mean(preds[k] for k in keys),
                            "actual": mean(y[k] for k in keys),
                        }
                    )
            row["calibration"] = bins
            row["calibration_error"] = sum(
                b["n"] * abs(b["forecast"] - b["actual"]) for b in bins
            ) / len(y)
        report["systems"][role] = row
    for role, values in losses.items():
        if role == "candidate":
            continue
        radius = _radius(exam, role, list(groups.values()))
        gain = mean(a - b for a, b in zip(values, losses["candidate"], strict=True))
        lo, hi = max(-1.0, gain - radius), min(1.0, gain + radius)
        verdict = (
            "improved" if lo > exam.minimum_gain else "regressed" if hi < 0 else "inconclusive"
        )
        if report["missing"]:
            verdict = "incomplete"
        extra = exam.arms["candidate"].usd - exam.arms[role].usd
        report["comparisons"][role] = {
            "gain": gain,
            "low": lo,
            "high": hi,
            "needs_gain": exam.minimum_gain + radius,
            "verdict": verdict,
            "extra_usd": extra,
            "gain_per_extra_usd": gain / extra if extra > 0 else None,
        }
    if not report["missing"]:
        verdicts = {r["verdict"] for r in report["comparisons"].values()}
        report["verdict"] = (
            "regressed"
            if "regressed" in verdicts
            else "improved"
            if verdicts == {"improved"}
            else "inconclusive"
        )
    return report


def history(conn: duckdb.DuckDBPyConnection, through: date) -> list[Event]:
    """Replay only records known at the end of the specified UTC day."""
    marks = ", ".join("?" for _ in PRIVATE_KINDS)
    rows = conn.execute(
        f"""
        SELECT payload, digest FROM lab_events
        WHERE kind NOT IN ({marks})
            AND (recorded_at AT TIME ZONE 'UTC')::DATE <= ?
        ORDER BY recorded_at, kind, item, revision
    """,
        [*PRIVATE_KINDS, through],
    ).fetchall()
    events = []
    for raw, expected in rows:
        event = parse(raw)
        if digest(event) != expected:
            raise ValueError(f"Damaged lab event {event.id}")
        events.append(event)
    return events


def _replications(ids: list[str], events: list[Event], domain: str) -> list[Exam]:
    exams = {e.id: e for e in events if isinstance(e, Exam)}
    closed = {e.id: e for e in events if isinstance(e, Resolution)}
    if len(ids) < 2 or not set(ids) <= closed.keys():
        raise ValueError("Two independent completed exams required")
    selected = sorted((exams[i] for i in ids), key=lambda e: e.starts)
    first = selected[0]
    if any(a.ends >= b.starts for a, b in pairwise(selected)):
        raise ValueError("Overlapping outcome windows")
    if len({e.snapshot for e in selected}) != len(selected) or len(
        {closed[e.id].source for e in selected}
    ) != len(selected):
        raise ValueError("Reused evidence")
    for e in selected:
        if (
            e.domain != domain
            or e.protocol != first.protocol
            or e.area != first.area
            or e.metric != first.metric
            or e.minimum_gain != first.minimum_gain
            or {k: v.version for k, v in e.arms.items()}
            != {k: v.version for k, v in first.arms.items()}
            or evaluate(e, closed[e.id])["verdict"] != "improved"
        ):
            raise ValueError("Need replicated improvement under the same protocol")
    return selected


def record(conn: duckdb.DuckDBPyConnection, event: Event) -> str:
    """Append one validated revision using the local UTC clock."""
    today = datetime.now(UTC).date()
    events = history(conn, today)
    prior = [e for e in events if e.kind == event.kind and e.id == event.id]
    fingerprint = digest(event)
    if prior and digest(prior[-1]) == fingerprint:
        return fingerprint
    if prior and (not isinstance(event, Belief | Review) or event.previous != digest(prior[-1])):
        raise ValueError("Frozen record or stale revision")
    if not prior and isinstance(event, Belief | Review) and event.previous is not None:
        raise ValueError("No previous revision")
    exams = {e.id: e for e in events if isinstance(e, Exam)}
    if isinstance(event, Exam):
        if event.memory:
            available = {
                b["id"]: b["digest"] for b in report(conn, event.cutoff)["beliefs"] if b["usable"]
            }
            if "no_memory" not in event.arms or any(
                available.get(k) != v for k, v in event.memory.items()
            ):
                raise ValueError("Memory requires supported, dated beliefs and a control")
        if not event.cutoff <= today < event.starts:
            raise ValueError("Register before outcomes begin, using known inputs")
        if any(
            e.protocol == event.protocol and e.starts <= event.ends and event.starts <= e.ends
            for e in exams.values()
        ):
            raise ValueError("Overlapping test for this protocol")
    elif isinstance(event, Resolution):
        if event.id not in exams or exams[event.id].ends >= today:
            raise ValueError("Unknown or immature exam")
        evaluate(exams[event.id], event)
    elif isinstance(event, Belief):
        if not set(event.exams) <= exams.keys() or any(
            exams[i].domain != event.domain for i in event.exams
        ):
            raise ValueError("Unknown or unrelated evidence")
        last = prior[-1] if prior else None
        if isinstance(last, Belief) and (last.domain, last.population, last.claim) != (
            event.domain,
            event.population,
            event.claim,
        ):
            raise ValueError("New claim or scope requires a new ID")
        if any(
            b.id != event.id
            and b.domain == event.domain
            and b.population.casefold().strip() == event.population.casefold().strip()
            and b.claim.casefold().strip() == event.claim.casefold().strip()
            for b in events
            if isinstance(b, Belief)
        ):
            raise ValueError("Duplicate belief. Revise its existing ID")
        if event.state == "registered" and any(exams[i].starts <= today for i in event.exams):
            raise ValueError("Beliefs must be registered before the outcome window")
        if event.state == "registered" and not event.exams:
            raise ValueError("Registration requires an exam")
        if event.state == "supported":
            if not isinstance(last, Belief) or last.state not in ("registered", "supported"):
                raise ValueError("Register a belief before supporting it")
            if event.exams != last.exams:
                raise ValueError("Cannot change registered evidence")
            _replications(event.exams, events, event.domain)
    elif event.action == "promote":
        selected = _replications(event.exams, events, event.id)
        if prior and isinstance(prior[-1], Review) and prior[-1].action == "promote":
            raise ValueError("Rollback current promotion first")
        if any(
            e.domain == event.id
            and e.arms["candidate"].version == selected[0].arms["candidate"].version
            and e.id not in event.exams
            for e in exams.values()
        ):
            raise ValueError("Cannot omit other exams for this candidate")
        if any(
            e.investigator.casefold().strip() == event.reviewer.casefold().strip() for e in selected
        ):
            raise ValueError("Cannot approve your own work")
        if not {"no_agents", "no_memory"} <= selected[0].arms.keys():
            raise ValueError("Missing agent and memory controls")
    else:
        last = prior[-1] if prior else None
        if not isinstance(last, Review) or last.action != "promote" or last.exams != event.exams:
            raise ValueError("Rollback must match the current promotion")
    conn.execute(
        "INSERT INTO lab_events (kind,item,revision,digest,payload) VALUES (?,?,?,?,?)",
        [event.kind, event.id, len(prior) + 1, fingerprint, event.model_dump_json()],
    )
    return fingerprint


def report(conn: duckdb.DuckDBPyConnection, through: date) -> dict[str, Any]:
    """Produce a cutoff-safe scorecard, memory and weekly adversarial assignment."""
    events = history(conn, through)
    exams = {e.id: e for e in events if isinstance(e, Exam)}
    beliefs = {e.id: e for e in events if isinstance(e, Belief)}
    reviews = {e.id: e for e in events if isinstance(e, Review)}
    results = {e.id: e for e in events if isinstance(e, Resolution)}
    scores = {}
    alerts = []
    prior_scores: dict[tuple[str, str, str], dict[str, Any]] = {}
    drift = []
    for exam in sorted(exams.values(), key=lambda e: (e.ends, e.id)):
        row: dict[str, Any] = {
            "domain": exam.domain,
            "area": exam.area,
            "metric": exam.metric,
            "question": exam.question,
            "ends": str(exam.ends),
            "digest": digest(exam),
            "protocol": exam.protocol,
            "verdict": "pending",
            "minimum_gain": exam.minimum_gain,
            "memory": exam.memory,
            "transfers": [i for i in exam.memory if beliefs[i].domain != exam.domain],
        }
        if exam.id in results:
            result = results[exam.id]
            row.update(evaluate(exam, result), lesson=result.lesson, source=result.source)
            if row["verdict"] in ("regressed", "incomplete"):
                alerts.append(f"{exam.id}: {row['verdict']}")
        elif exam.ends < through:
            alerts.append(f"{exam.id}: outcomes overdue")
        if row["verdict"] not in ("pending", "incomplete"):
            key = (exam.domain, exam.protocol, exam.arms["candidate"].version)
            current = row["systems"]["candidate"]
            if key in prior_scores:
                prev = prior_scores[key]
                delta = {
                    "exam": exam.id,
                    "previous": prev["id"],
                    "loss_change": current["loss"] - prev["loss"],
                }
                if "calibration_error" in current and "calibration_error" in prev:
                    delta["calibration_change"] = (
                        current["calibration_error"] - prev["calibration_error"]
                    )
                drift.append(delta)
            prior_scores[key] = {**current, "id": exam.id}
        scores[exam.id] = row
    memory = []
    for belief in beliefs.values():
        entry = belief.model_dump(mode="json")
        entry["digest"] = digest(belief)
        entry["due"] = belief.review_on <= through
        entry["usable"] = belief.state == "supported" and not entry["due"]
        if belief.state == "disputed":
            alerts.append(f"{belief.id}: unresolved contradiction")
        if entry["due"] and belief.state != "retired":
            alerts.append(f"{belief.id}: review due")
        if entry["usable"]:
            reference = min((exams[i] for i in belief.exams), key=lambda e: e.ends)
            if any(
                e.protocol == reference.protocol
                and e.ends > reference.ends
                and scores[e.id]["verdict"] == "regressed"
                for e in exams.values()
            ):
                entry["usable"] = False
                alerts.append(f"{belief.id}: contradictory replication")
        memory.append(entry)
    memory.sort(key=lambda b: (not b["due"], b["review_on"], b["id"]))
    active = [b for b in memory if b["state"] != "retired"]
    challenge = None
    if active:
        pool = [b for b in active if b["due"]] or active
        target = pool[(through.toordinal() - 1) // 7 % len(pool)]
        challenge = {
            "week": through.strftime("%G-W%V"),
            "id": target["id"],
            "claim": target["claim"],
            "test": target["falsifier"],
            "contrary": target["contrary"],
        }
    registry = {}
    usable = {b["id"]: b["digest"] for b in memory if b["usable"]}
    for domain, review in reviews.items():
        trial = exams[review.exams[0]]
        version = trial.arms["candidate"].version
        regressions = [
            e.id
            for e in exams.values()
            if e.domain == domain
            and e.arms["candidate"].version == version
            and scores[e.id]["verdict"] == "regressed"
        ]
        expired = sorted(
            {
                key
                for i in review.exams
                for key, value in exams[i].memory.items()
                if usable.get(key) != value
            }
        )
        if expired and review.action == "promote":
            alerts.append(f"{domain}: review changed memory {expired}")
        if regressions and review.action == "promote":
            alerts.append(f"{domain}: suspend {version} after {regressions}")
        registry[domain] = {
            "digest": digest(review),
            "action": review.action,
            "version": version
            if review.action == "promote" and not regressions and not expired
            else trial.arms["incumbent"].version,
            "reason": review.reason,
        }
    return {
        "through": str(through),
        "exams": scores,
        "beliefs": memory,
        "challenge": challenge,
        "registry": registry,
        "alerts": alerts,
        "drift": drift,
    }


def daily_packet(conn: duckdb.DuckDBPyConnection, through: date) -> dict[str, Any]:
    """Expose claims and challenges without revealing sealed forecasts."""
    if not conn.execute(
        "SELECT 1 FROM duckdb_tables() WHERE table_name='lab_events' "
        "AND database_name=current_database()"
    ).fetchone():
        return {"status": "Lab unavailable: initialize schema v31"}
    card = report(conn, through)
    packet = {key: card[key] for key in ("beliefs", "challenge", "alerts")}
    packet["lessons"] = [
        {"exam": key, "domain": row["domain"], "verdict": row["verdict"], "lesson": row["lesson"]}
        for key, row in card["exams"].items()
        if "lesson" in row
    ][-10:]
    return packet


def monthly(conn: duckdb.DuckDBPyConnection, through: date) -> dict[str, Any]:
    """Return cumulative evidence and changes since the prior month end."""
    from datetime import timedelta

    current = report(conn, through)
    previous = report(conn, through.replace(day=1) - timedelta(days=1))
    current["changes"] = {
        "new_exams": sorted(current["exams"].keys() - previous["exams"].keys()),
        "resolved": [
            key
            for key, row in current["exams"].items()
            if row["verdict"] != "pending"
            and previous["exams"].get(key, {}).get("verdict", "pending") == "pending"
        ],
        "beliefs": [b["id"] for b in current["beliefs"] if b not in previous["beliefs"]],
        "registry": [k for k, v in current["registry"].items() if v != previous["registry"].get(k)],
    }
    current["coverage"] = {
        area: sum(
            row["area"] == area and row["verdict"] not in ("pending", "incomplete")
            for row in current["exams"].values()
        )
        for area in ("knowledge", "forecast", "decision", "research", "calibration")
    }
    current["market_changes"] = [
        b["id"]
        for b in current["beliefs"]
        for old in previous["beliefs"]
        if old["id"] == b["id"] and old["market"] != b["market"]
    ]
    return current


def historical(conn: duckdb.DuckDBPyConnection) -> dict[str, Any]:
    """Replay the charter's offensive forecasts. Revised history cannot promote a model."""
    rows = conn.execute("""
        WITH pool AS (
            SELECT year,player_id,pa,woba,est_woba,
                sum(woba*pa) OVER w / sum(pa) OVER w AS lg,
                sum(est_woba*pa) OVER w / sum(pa) OVER w AS xlg
            FROM statcast_batting_expected
            WHERE year BETWEEN 2015 AND 2025 AND pa>=50
            WINDOW w AS (PARTITION BY year)
        )
        SELECT a.year,a.player_id,a.lg,(a.pa*a.woba+220*a.lg)/(a.pa+220),
            (a.pa*a.est_woba+220*a.xlg)/(a.pa+220),b.woba
        FROM pool a LEFT JOIN pool b ON a.player_id=b.player_id AND a.year+1=b.year AND b.pa>=300
        WHERE a.pa>=300 AND a.year NOT IN (2019,2020,2025)
        ORDER BY a.year,a.player_id
    """).fetchall()
    seasons = {}
    errors: dict[str, list[float]] = defaultdict(list)
    for year in (2015, 2016, 2017, 2018, 2021, 2022, 2023, 2024):
        cohort = [r for r in rows if r[0] == year]
        scored = [r for r in cohort if r[-1] is not None]
        if not scored or len(cohort) != len({r[1] for r in cohort}):
            raise ValueError(f"Missing or duplicate comparison data for {year}")
        section = {"eligible": len(cohort), "scored": len(scored)}
        for index, key in enumerate(("league", "actual", "expected"), start=2):
            if any(r[index] is None for r in cohort):
                raise ValueError(f"Missing {key} input in {year}")
            delta = [abs(r[index] - r[-1]) * 1000 for r in scored]
            errors[key].extend(delta)
            section[key] = mean(delta)
        seasons[str(year)] = section
    return {
        "scope": "Exploratory only. Next-season wOBA MAE in points, 300 PA both years.",
        "eligible": len(rows),
        "scored": len(errors["league"]),
        "seasons": seasons,
        "mae": {k: mean(v) for k, v in errors.items()},
        "expected_beats_actual": sum(s["expected"] < s["actual"] for s in seasons.values()),
    }
