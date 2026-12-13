# Design for a paired series simulator

## Command

`pad study simulate --packet P --model M --options O --draws N --seed S --out R [--diagnostics D]`. No database, clock or network. Output R is a replay input version 1, written atomically with the replay's overwrite rule. Standard library only unless a measured need appears (`random.Random` seeded from a SHA-256 of the seed string, so the stream does not depend on the Python build).

## Inputs

**Bullpen packet**: version 1 from `lab-bullpen-packet`. Its file SHA-256 becomes an evidence row with status `pass` only when the packet's `complete` is true, else `not_run`. Its `as_of` becomes the replay `cutoff`. The simulator rejects a retrospective packet unless `--mode retrospective`.

**Model file** (UTF-8 JSON, repeated keys and unknown fields rejected, hashed by sorted-key compact bytes; the hash is the replay `model` string prefixed `series-sim-v1/`). It holds, per pitcher in the packet: expected runs allowed per out (`rate`) and a relative standard deviation of that rate (`rate_sd`); a fatigue table mapping consecutive days pitched (0, 1, 2, 3 or more) to a rate multiplier; slot definitions (ordered by leverage) with a leverage multiplier and each slot's share of bullpen outs; a per-game bullpen-out demand distribution as a list of integer values drawn uniformly; a per-pitcher per-game maximum outs; scenarios as named transforms (`base` required) with fields `demand_multiplier`, `rate_multiplier` and `fatigue_multiplier`, no weights; and `provenance` naming how the rates were produced. Fixtures use synthetic models only. The simulator checks that every pitcher an option names appears in the packet and the model.

**Options file**: the incumbent `hold` plus challengers. Each option maps every slot to a pitcher ID, with an ordered fallback list per slot for overflow outs. Required: total mapping, known pitchers, no duplicate options and no option equal to hold.

## Simulation (per scenario, per draw)

1. Derive one stream from (seed, scenario, draw ID). Before any option is applied, draw every shared variate in a fixed order: the demand for each series game, one latent rate multiplier per pitcher from a lognormal with the model's `rate_sd`, one game shock per game, and one uniform per (game, slot, out position). Nothing in the stream depends on the option. This is what pairs the options.
2. For each option and game, allocate the demanded outs by slot share, then give each slot's outs to its mapped pitcher up to the per-game maximum. Overflow goes down the slot's fallback list. If the fallbacks run out the draw is invalid: stop and report `UNALLOCATED/option/scenario`. Do not drop outs. Total outs for every option in every game must equal the demand exactly.
3. Fatigue: the multiplier for each pitcher comes from the packet's `consecutive_days` at the start of the series and rises by one day for each prior game in the series he pitched in this draw.
4. Each out yields runs by inverting a Poisson cumulative distribution at the shared uniform, with mean `rate × latent × shock × leverage × fatigue × scenario multipliers`. The same uniform and a higher mean never gives fewer runs.
5. The outcome is the integer total bullpen runs allowed over the series, per option, scenario and draw.

## Eligibility

An option that places a pitcher whose packet availability is `confirmed_unavailable` is `no` with that reason and null outcomes. One that places a pitcher with `unknown` availability is `unknown` with null outcomes, so the replay defers and the preferred move is withheld rather than guessed. `hold` is always simulated and requires no change from the packet. If hold itself names an unavailable pitcher the simulator refuses to write output. All option references include the packet evidence ID.

## Replay input produced

version 1, case_id and revision from flags (revision 1 with previous null unless given), mode from flag, cutoff from the packet, decision_at equal to cutoff plus a flag, expires from a flag (must be before the first scheduled game's date at 00:00Z), games from the packet, policy from a flag file that is validated but never modified, evidence from the packet, model hash, draws `d1..dN`, scenarios from the model file, options as above. The replay's own validation is the final gate. Output that the replay would reject is never written.

## Diagnostics sidecar (not part of the replay packet)

Per option and scenario: mean gain over hold, Monte Carlo standard error (sd of paired gain over the square root of N), and the model-uncertainty share, computed by a second pass with latent rate multipliers fixed at 1 and the shocks fixed at 1. The share is `1 - noise_variance / total_variance`, floored at 0, and is reported as unitless. Report the draw count and seed. The diagnostics state that Monte Carlo error is the only error they bound and that the model file's rates are taken as given.

## Calibration (`pad study calibrate`)

Inputs: a model file, a held-out table of past series (packet file, actual bullpen runs allowed, frozen before scoring, sorted by series date), and a frozen benchmark: the league-average runs per out times the same demanded outs, with no pitcher information. Metric: continuous ranked probability score of the simulated distribution of series bullpen runs against the actual, per series. Compare paired per-series scores. Report mean difference, a series-level bootstrap interval with fixed seed, the count of series and the fraction improved. Pass means the interval lies entirely below zero (model better) and the series count meets the frozen minimum in the file. A fail or too few series writes `calibration: failed` or `insufficient` and exits nonzero. Output carries no flag that unlocks live use. A passed calibration only removes the `exploratory` label from the diagnostics. It never authorizes a recommendation.

## Boundaries

Bullpen runs only. No batter, platoon, opponent or park effects, no workload beyond the fatigue table, no injury model and no cross-series carryover. The packet's facts and the model file's rates are inputs, not findings. The replay policy and its thresholds are never tuned from simulated winners.
