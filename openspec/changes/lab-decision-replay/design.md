# Design for a reproducible baseball decision

## Scope

The first unit of work is a private, offline comparison. The proposed command is `pad study replay INPUT --out OUTPUT`. Use the existing study_app in cli.py. Preserve every existing invocation. Use the repo's typed validation and CLI patterns. Do not deploy or change default jobs. Each input represents one series, one cutoff and one complete set of alternatives. No LLM call, randomness, wall clock, network or database query during evaluation.

## Input version 1

Require UTF-8 JSON, reject repeated object keys, unknown fields, blank identifiers, nonfinite numbers, numeric strings and booleans posing as integers. IDs are case sensitive. All times are UTC ISO 8601 ending in Z. Use the [example](example.json) as a complete input. Synthetic values are test fixtures only.

| Field | Contract |
|---|---|
| version, case_id, revision, previous | Integer 1, stable case ID, positive integer revision, prior input SHA-256 or null only at revision 1. Validate prior identity and sequencing on registration. |
| mode, cutoff, decision_at, expires, games | synthetic or retrospective. cutoff is the evidence boundary. cutoff <= decision_at < expires. games is a nonempty ordered list of distinct game IDs fixed at cutoff. Expiry is no later than scheduled first pitch by producer contract. Reject live mode. |
| policy | Named version, minimum worthwhile benefit in runs per series, maximum allowed downside in runs, and lower percentile as an integer percent in 1..49. Minimum strictly positive, downside nonnegative. Preserve policy with packet. Never tune values per winner. |
| evidence | Nonempty list of unique IDs with content SHA-256, known_at, through, valid_until and status pass, fail or not_run. Require through <= known_at <= cutoff and decision_at < valid_until. Reject future leakage. Refuse stale, failed or missing required proofs. A hash identifies an upstream artifact, not proof that the artifact is true. |
| model, draws, scenarios | Nonempty model version, ordered distinct draw IDs, distinct scenario names including base. Draws are equally weighted within each scenario. Scenarios are separate stress tests with no invented probability weights. |
| options | Exactly one hold and at least one challenger. Each has unique ID, eligibility yes, no or unknown, reason, nonempty evidence references, and outcomes. hold must be eligible. An ineligible option requires dated proof and null outcomes. Unknown eligibility requires null outcomes and prevents a global winner. |
| outcomes | For each eligible option, exactly one array per scenario with one nonnegative integer count of total team runs allowed per draw in draw order. No padded missing values. The producer must pair the same game conditions and shocks across options. |

All evidence rows are mandatory. Reject duplicate references within an option. A missing referenced ID is a blocked evaluation, even when its option was excluded. Unavailable evidence cannot justify an exclusion.

Before calling with real data, the producer owns schedule completeness, roster feasibility, availability, positions, equal outs, coverage and matchup assumptions. The offline evaluator can check structure and declared proof status only. A scenario array alone cannot establish these properties. Keep retrospective output private and explicitly unvalidated.

## Ordered decision rule

1. Reject malformed packets and future evidence with a nonzero exit and no result. Report the field path. For well-formed packets, stop in order at unusable evidence (blocked), unknown eligibility (defer), or no eligible challenger (hold). Include all reasons at the first stopping stage. Inspect evidence for exclusions too.
2. For each eligible challenger and each scenario, compute paired gain for each draw as runs allowed by hold minus runs allowed by the challenger. Positive favors the change. Calculate the exact arithmetic mean and the nearest-rank lower percentile, sorted ascending at 1-based position ceil(percent × draw count / 100). Compare before rounding. This percentile describes outcome spread, not uncertainty in the estimated mean.
3. An option qualifies only if its mean meets the minimum AND its lower percentile is at least negative maximum downside in **every** scenario. If none qualify, return hold. If one qualifies, return prefer. If several qualify, require a unique leader by mean among qualifiers in every scenario and the same leader throughout. Any tie for first or change of leader returns defer. Compare no ineligible action. This is a proposed conservative screening policy, not a claim of optimal utility.
4. Report the binding scenario, margins to both limits and excluded alternatives. The values in the example exercise boundaries, not a recommended risk tolerance. Replaying a different policy creates a separate input digest. Repeated calls on identical inputs must agree.

## Output and lifecycle

Emit a single JSON object with version, mode, case_id, revision, previous, input_sha256, evaluator_version, policy, model, cutoff, expires, disposition, selected, reasons, comparisons and publishable=false. Digest the parsed input serialized as sorted-key compact JSON, UTF-8, ASCII escapes, no NaN. Pin the evaluator revision in the run manifest. Use integer run units in outcomes and exact decimal arithmetic for thresholds. Record sums and counts as well as displayed means. Write atomically. Identical output may be reused. Never overwrite an unrelated result.

- selected is hold for hold, a challenger ID for prefer and null otherwise. reasons is a sorted array of reason codes with affected IDs. Use strings CODE/ID for individual evidence or option reasons and CODE/ID/SCENARIO for failed comparisons. Use unqualified codes for overall outcomes. Restrict identifiers in reason strings to ASCII letters, digits, periods, underscores and hyphens. Sort and deduplicate reasons. Include CLEAR on prefer, NO_ALTERNATIVE only when every challenger is ineligible, TIE before REVERSAL if both occur. Use EVIDENCE_MISSING, EVIDENCE_STALE, EVIDENCE_FAILED, EVIDENCE_NOT_RUN, ELIGIBILITY_UNKNOWN, INELIGIBLE, NO_ALTERNATIVE, BELOW_MINIMUM, DOWNSIDE, TIE, REVERSAL and CLEAR as applicable.
- comparisons is empty on early stops. Otherwise list eligible challenger and scenario pairs in ID order, with sum_gain, count, mean_gain, lower_gain, mean_margin, downside_margin and pass. Display decimals to six places, half even. Preserve the exact numerator and denominator for recomputation. Include all failing pairs. Use the lowest margin per challenger for each constraint to identify binding scenarios, retaining ties. Include binding_mean and binding_downside booleans on each comparison.
- A valid blocked report exits nonzero for job visibility. Hold, prefer and defer are valid evaluations and exit zero. No result authorizes a live move. An expired historical result is still replayable as of decision_at. A later consumer must check expiry again before any reuse.

## Follow-on boundaries

The first implementation deliberately omits persistent registration. In the next change enforce unique (case_id, revision), verify previous hash against the immediate parent, deduplicate identical submissions and reject divergent retries. A revised snapshot invalidates current use of a dependent result without changing its historical score. Keep editorial dispositions and model promotion separate from decision records.
