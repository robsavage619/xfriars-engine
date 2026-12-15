"""Seeded, paired bullpen series simulation that emits a replay input."""

from __future__ import annotations

import hashlib
import json
import math
import random
from datetime import date, datetime, timedelta
from pathlib import Path
from statistics import fmean, pvariance, stdev
from typing import Annotated, Any, Literal, Self

from pydantic import Field, model_validator

from padres_analytics.learn.lab import Record, Text, _unique
from padres_analytics.study import bullpen
from padres_analytics.study.replay import Key, decide

PREFIX = "series-sim-v1/"
PREFIX_V2 = "series-sim-v2/"
Rate = Annotated[float, Field(ge=0)]
FATIGUE_KEYS = {"0", "1", "2", "3"}


class PitcherRate(Record):
    """Expected runs allowed per out and its relative spread."""

    rate: Rate
    rate_sd: Rate


class Slot(Record):
    """One bullpen role, ordered by leverage, with an integer share of outs."""

    id: Key
    leverage: Annotated[float, Field(gt=0)]
    weight: Annotated[int, Field(gt=0)]


class Scenario(Record):
    """A named stress transform. No probability weight."""

    demand_multiplier: Annotated[float, Field(gt=0)]
    rate_multiplier: Annotated[float, Field(gt=0)]
    fatigue_multiplier: Rate


class Model(Record):
    """Frozen rates and structure. The simulator estimates none of it."""

    version: Literal[1]
    provenance: Text
    rates: dict[Key, PitcherRate]
    fatigue: dict[Key, Annotated[float, Field(gt=0)]]
    slots: list[Slot] = Field(min_length=1)
    demand: list[Annotated[int, Field(ge=0)]] = Field(min_length=1)
    max_outs: dict[Key, Annotated[int, Field(gt=0)]]
    game_shock_sd: Rate
    scenarios: dict[Key, Scenario]

    @model_validator(mode="after")
    def consistent(self) -> Self:
        """Check cross-field structure."""
        if set(self.fatigue) != FATIGUE_KEYS:
            raise ValueError("fatigue needs exactly keys 0, 1, 2 and 3")
        if set(self.max_outs) != set(self.rates):
            raise ValueError("max_outs and rates must name the same pitchers")
        if len({s.id for s in self.slots}) != len(self.slots):
            raise ValueError("slot IDs must be distinct")
        if "base" not in self.scenarios:
            raise ValueError("scenarios must include base")
        return self


class Assignment(Record):
    """The pitcher for a slot and ordered overflow fallbacks."""

    pitcher: int
    fallback: list[int]


class Options(Record):
    """The status quo and at least one challenger."""

    hold: dict[Key, Assignment]
    challengers: dict[Key, dict[Key, Assignment]] = Field(min_length=1)


def _parse[T: Record](cls: type[T], raw: str) -> T:
    json.loads(raw, object_pairs_hook=_unique)
    return cls.model_validate_json(raw)


def load_model(raw: str) -> Model:
    """Parse a model file, rejecting repeated keys and unknown fields."""
    return _parse(Model, raw)


def load_options(raw: str, model: Model) -> Options:
    """Parse the options file and check every mapping against the model."""
    opts = _parse(Options, raw)
    slots = {s.id for s in model.slots}
    maps = {"hold": opts.hold, **opts.challengers}
    for name, mapping in maps.items():
        if set(mapping) != slots:
            raise ValueError(f"option {name} must map every slot exactly once")
        for a in mapping.values():
            for pid in (a.pitcher, *a.fallback):
                if str(pid) not in model.rates:
                    raise ValueError(f"option {name} names pitcher {pid} missing from the model")
    if any(m == opts.hold for m in opts.challengers.values()) or "hold" in opts.challengers:
        raise ValueError("a challenger may not equal or be named hold")
    return opts


def _poisson(mean: float, u: float) -> int:
    if mean <= 0:
        return 0
    p = c = math.exp(-mean)
    k = 0
    while u > c and k < 200:
        k += 1
        p *= mean / k
        c += p
    return k


def _lognormal(rng: random.Random, sd: float) -> float:
    z = rng.gauss(0, 1)
    sigma = math.sqrt(math.log(1 + sd * sd))
    return math.exp(sigma * z - sigma * sigma / 2)


def _slot_outs(demand: int, slots: list[Slot]) -> list[int]:
    total = sum(s.weight for s in slots)
    base = [demand * s.weight // total for s in slots]
    for i in range(demand - sum(base)):
        base[i] += 1
    return base


def _prior_streak(last: str | None, streak: int, day: date) -> int:
    """Consecutive prior dates ending before `day`, given the last appearance."""
    if last is None:
        return 0
    gap = (day - date.fromisoformat(last)).days
    if gap == 1:
        return streak
    if gap == 0:
        return streak - 1
    return 0


def run(
    packet: dict[str, Any],
    model: Model,
    assignments: dict[str, dict[str, Assignment]],
    scenario: str,
    draws: int,
    seed: str,
    *,
    fixed: bool = False,
    demand_override: list[int] | None = None,
    only: set[str] | None = None,
    calendar_aware: bool = False,
) -> dict[str, list[int]]:
    """Simulate every option over the same shared variates.

    Args:
        packet: Bullpen packet. Supplies game count and starting consecutive days.
        model: Frozen model.
        assignments: Option ID to slot mapping, hold included.
        scenario: Scenario name from the model.
        draws: Number of draws.
        seed: Seed text. Each (seed, scenario, draw) gets its own stream.
        fixed: Hold latent rates and game shocks at 1, leaving run noise only.
        demand_override: Actual outs per game, replacing the sampled demand.
        only: Pitcher keys to simulate. Defaults to every pitcher in the model.
        calendar_aware: Version 2 workload. A streak counts consecutive calendar
            dates, so a gap in a pitcher's appearances or an unplayed date resets it
            and a second game on one date adds nothing. False keeps v1 behavior.

    Returns:
        Series bullpen runs allowed per draw for each option.

    Raises:
        ValueError: UNALLOCATED/option/scenario when outs cannot be placed.
    """
    sc = model.scenarios[scenario]
    games = len(packet["schedule"])
    if demand_override is not None and len(demand_override) != games:
        raise ValueError("demand_override must have one value per game")
    pids = sorted(only if only is not None else model.rates, key=int)
    start = {p: packet["workload"][p]["consecutive_days"] for p in pids}
    packet_day = datetime.fromisoformat(packet["as_of"][:-1]).date()
    dates = [date.fromisoformat(g["date"]) for g in packet["schedule"]]
    out: dict[str, list[int]] = {name: [] for name in assignments}
    for i in range(draws):
        seed_text = f"{seed}/{scenario}/{i}"
        rng = random.Random(int(hashlib.sha256(seed_text.encode()).hexdigest(), 16))
        sampled = [rng.choice(model.demand) for _ in range(games)]
        demand = demand_override or [round(d * sc.demand_multiplier) for d in sampled]
        latent = {p: _lognormal(rng, model.rates[p].rate_sd) for p in pids}
        shock = [_lognormal(rng, model.game_shock_sd) for _ in range(games)]
        if fixed:
            latent = dict.fromkeys(pids, 1.0)
            shock = [1.0] * games
        counts = [_slot_outs(d, model.slots) for d in demand]
        uniforms = [[[rng.random() for _ in range(n)] for n in row] for row in counts]
        for name, mapping in assignments.items():
            extra = dict.fromkeys(pids, 0)
            seen_last: dict[str, str | None] = {
                p: (packet_day - timedelta(days=1)).isoformat() if start[p] > 0 else None
                for p in pids
            }
            seen_streak = dict(start)
            runs = 0
            for g in range(games):
                left = {p: model.max_outs[p] for p in pids}
                today: set[str] = set()
                placed = 0
                for si, slot in enumerate(model.slots):
                    a = mapping[slot.id]
                    chain = [str(p) for p in (a.pitcher, *a.fallback)]
                    for u in uniforms[g][si]:
                        who = next((p for p in chain if left[p] > 0), None)
                        if who is None:
                            raise ValueError(f"UNALLOCATED/{name}/{scenario}")
                        left[who] -= 1
                        today.add(who)
                        placed += 1
                        if calendar_aware:
                            prior = _prior_streak(seen_last[who], seen_streak[who], dates[g])
                        else:
                            prior = start[who] + extra[who]
                        tired = model.fatigue[str(min(3, prior))]
                        tired = 1 + (tired - 1) * sc.fatigue_multiplier
                        mean = (
                            model.rates[who].rate
                            * latent[who]
                            * shock[g]
                            * slot.leverage
                            * tired
                            * sc.rate_multiplier
                        )
                        if mean < 0:
                            raise ValueError(f"NEGATIVE_RATE/{name}/{scenario}")
                        runs += _poisson(mean, u)
                if placed != demand[g]:
                    raise ValueError(f"UNALLOCATED/{name}/{scenario}")
                for who in today:
                    extra[who] += 1
                    day_g = dates[g].isoformat()
                    if seen_last[who] != day_g:
                        prior = _prior_streak(seen_last[who], seen_streak[who], dates[g])
                        seen_streak[who] = prior + 1
                        seen_last[who] = day_g
            out[name].append(runs)
    return out


def _eligibility(mapping: dict[str, Assignment], packet: dict[str, Any]) -> tuple[str, str]:
    states = {}
    for a in mapping.values():
        for pid in (a.pitcher, *a.fallback):
            states[pid] = packet["availability"].get(str(pid), {}).get("state", "unknown")
    out = sorted(p for p, s in states.items() if s == "confirmed_unavailable")
    unknown = sorted(p for p, s in states.items() if s != "confirmed_available" and p not in out)
    if out:
        return "no", f"Pitchers {out} are confirmed unavailable in the packet"
    if unknown:
        return "unknown", f"Pitchers {unknown} have unknown availability in the packet"
    return "yes", "All named pitchers are confirmed available"


def replay_input(
    *,
    packet_bytes: bytes,
    model_raw: str,
    options_raw: str,
    policy: dict[str, Any],
    draws: int,
    seed: str,
    case_id: str,
    mode: str,
    expires: str,
    decision_at: str | None = None,
    revision: int = 1,
    previous: str | None = None,
    calendar_aware: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build the replay input and the diagnostics from files already read."""
    packet = json.loads(packet_bytes)
    model = load_model(model_raw)
    opts = load_options(options_raw, model)
    ids = {int(p) for p in packet["pitchers"]}
    if {int(p) for p in model.rates} - ids:
        raise ValueError("model prices a pitcher missing from the packet")
    hold_state, hold_reason = _eligibility(opts.hold, packet)
    if hold_state == "no" or (calendar_aware and hold_state == "unknown"):
        raise ValueError(f"hold is unusable: {hold_reason}")
    maps = {"hold": opts.hold, **opts.challengers}
    elig = {name: _eligibility(m, packet) for name, m in maps.items()}
    live = {name: m for name, m in maps.items() if elig[name][0] == "yes" or name == "hold"}
    first = min(g["date"] for g in packet["schedule"])
    if datetime.fromisoformat(expires[:-1]) >= datetime.fromisoformat(f"{first}T00:00:00"):
        raise ValueError("expires must precede the first scheduled game date")
    digest = hashlib.sha256(packet_bytes).hexdigest()
    outcomes: dict[str, dict[str, list[int]]] = {n: {} for n in live}
    diag: dict[str, Any] = {
        "draws": draws,
        "seed": seed,
        "note": "Only Monte Carlo error is bounded here. Rates are taken as given.",
        "sim_version": 2 if calendar_aware else 1,
        "basis": (
            "pregame forecast: demand is sampled from the model, not realized outs; "
            "a run conditioned on realized usage is a diagnostic, not a forecast"
        ),
        "fatigue_note": (
            "Version 2 corrects workload arithmetic only. The fatigue multipliers are model "
            "inputs, not an estimate of a physiological effect"
        ),
        "options": {},
    }
    for sc in model.scenarios:
        full = run(packet, model, live, sc, draws, seed, calendar_aware=calendar_aware)
        flat = run(packet, model, live, sc, draws, seed, fixed=True, calendar_aware=calendar_aware)
        for name, runs in full.items():
            outcomes[name][sc] = runs
            if name == "hold":
                continue
            gain = [a - b for a, b in zip(full["hold"], runs, strict=True)]
            noise = [a - b for a, b in zip(flat["hold"], flat[name], strict=True)]
            total_var = pvariance(gain)
            share = 0.0 if total_var == 0 else max(0.0, 1 - pvariance(noise) / total_var)
            label = "variance_sensitivity" if calendar_aware else "model_uncertainty_share"
            diag["options"].setdefault(name, {})[sc] = {
                "mean_gain": fmean(gain),
                "mc_se": stdev(gain) / math.sqrt(draws) if draws > 1 else None,
                label: share,
            }
    options = []
    for name in maps:
        state, reason = elig[name]
        options.append(
            {
                "id": name,
                "eligibility": "yes" if name == "hold" else state,
                "reason": "Status quo assignment" if name == "hold" else reason,
                "evidence": ["bullpen_packet"],
                "outcomes": outcomes.get(name),
            }
        )
    cutoff = packet["as_of"]
    result = {
        "version": 1,
        "case_id": case_id,
        "revision": revision,
        "previous": previous,
        "mode": mode,
        "cutoff": cutoff,
        "decision_at": decision_at or cutoff,
        "expires": expires,
        "games": [str(g["game_pk"]) for g in packet["schedule"]],
        "policy": policy,
        "evidence": [
            {
                "id": "bullpen_packet",
                "sha256": digest,
                "known_at": cutoff,
                "through": cutoff,
                "valid_until": expires,
                "status": "pass" if packet["complete"] else "not_run",
            }
        ],
        "model": (PREFIX_V2 if calendar_aware else PREFIX)
        + hashlib.sha256(model_raw.encode()).hexdigest(),
        "draws": [f"d{i + 1}" for i in range(draws)],
        "scenarios": list(model.scenarios),
        "options": options,
    }
    decide(json.dumps(result))
    return result, diag


def write_replay(path: Path, result: dict[str, Any]) -> None:
    """Publish the replay input with the bullpen overwrite rule."""
    bullpen.publish(path, bullpen.canonical(result))
