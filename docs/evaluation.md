# Evaluation and gating

What stands between a query result and a published claim, and what each layer
does and does not guarantee. [docs/METHODOLOGY.md](METHODOLOGY.md) carries the
statistical detail; this page is the map.

## Why so many layers

The engine runs dozens of metrics over a roster, every morning, for a 162-game
season, plus model-proposed hypotheses from `pad hypothesize`. Under that much
searching, "the most extreme number today" is almost always noise. Nearly every
layer below exists to remove candidates, not to find them.

## Layer 1: coverage preflight

`storage/coverage.py` audits per-domain season span, granularity, freshness, and
player coverage. `can_support()` gates detection, scouting, and story generation
on the answer, so the engine cannot analyze what it cannot prove it holds.

This closes a specific failure: an empty result has two causes, no data and no
finding, and they teach opposite lessons. The preflight makes the engine say
which one it hit.

Run it with `pad coverage`.

## Layer 2: statistical lenses

`detect/lenses.py` scores a candidate before anything else sees it.

| Lens | What it asks |
|---|---|
| `extremeness` | where the value sits in the empirical distribution (ECDF), shrunk toward the population mean by empirical Bayes |
| `rank` | ordinal position, capped at the top quartile |
| `pace` | milestone countdown given the current rate |
| `milestone_proximity` | within 10% of a threshold |

Empirical-Bayes shrinkage is what stops a 30-PA outlier from outranking a 300-PA
outlier at the same rate. `extremeness` returns nothing below rarity 0.80, so
every surviving candidate is already in the tail.

## Layer 3: multiplicity, and its two honest failures

### Benjamini-Hochberg is infeasible at this resolution

An ECDF over *n* players cannot resolve finer than `1/n`. A player who beats
everyone reaches `1 - 1/n`, so the smallest p-value proxy the method can emit is
`1/n`. BH requires the strongest result to clear `alpha/m`. With a 135-player
ingested population and a 46-comparison battery, that is 0.0074 against a
threshold of 0.0011. The best hitter in baseball could not pass. Empirical-Bayes
shrinkage makes it strictly worse, because it pulls rarity toward 0.5.

Flipping the gate to strict, which the original plan called for, would have
emptied the feed and read as a run of quiet days.

`bh_is_feasible(population, battery, alpha)` encodes the ceiling. Strict mode
refuses to enforce when infeasibility is provable, logs why, and falls back to
advisory. The veto fires only on proof: an unknown population must not disable
the gate, which is the same failure in reverse. Widening the population or
narrowing the battery makes BH feasible; lowering alpha never does, because both
sides scale together. ([ADR-007](../DECISIONS.md))

What gets reported instead is `expected_false_discoveries(battery, floor)`. At a
0.85 floor over 46 comparisons, about 7 hits are expected from chance alone,
which says plainly that a day surfacing 8 hits surfaced approximately nothing.

BH still runs within metric families for a single scan, where tests are
exchangeable and the threshold is reachable. ([ADR-013](../DECISIONS.md))

### Correcting today against today is the wrong family

The family that actually produces posted claims is the whole season's
exploration. BH cannot span it, for two independent reasons. It is not
incremental: it needs the complete hypothesis set, and the engine's set is never
complete. And its verdicts are not stable, so adding tomorrow's tests can revoke
today's survivor, which would mean retracting a card that is already public. The
second reason is operational rather than statistical, and it is the one that
rules BH out.

Alpha-investing (Foster and Stine) is incremental and never revokes. A season
opens with `W(0) = alpha`; each test spends `alpha_j / (1 - alpha_j)` and each
discovery earns the full alpha back. The default gamma-fixed policy makes the
per-test cost exactly `W(0)/gamma`, a flat burn rate where one discovery funds
`gamma` tests including its own. `best_foot_forward` is available for search
orders that genuinely front-load their finds.

Three things are stated rather than glossed:

- It buys **marginal FDR**, `E(V)/E(R) <= alpha`, which is weaker than FDR.
- It charges per claim reaching the publication pipeline, not per ECDF
  comparison. Charging comparisons is the pure choice and bankrupts a season on
  the first morning, turning a budget into a kill switch.
- Every ledger row records its `battery_size`, and the scan log prints the
  undercharge ratio next to the wealth. That gap is the multiplicity the
  guarantee does not cover, and it is meant to be looked at.

Default mode is advisory for exactly those reasons.
(`detect/investing.py`, [ADR-015](../DECISIONS.md))

## Layer 4: editorial interest, in bits

Statistical validity and editorial interest are different questions, and they
disagree constantly. A rock-solid finding that Merrill leads the Padres in swing
rate is true and dull.

`detect/interest.py` scores surprisal in bits off the candidate's own facts,
then subtracts the bits explained by the size of the search that found it. A
top-10% mark is 3.3 bits; if 36 family pairs were searched to find it, 5.2 bits
of that is the search, not the player. Calibration points:

| Claim | Raw | Search | Net | Score |
|---|---|---|---|---|
| top 10% of 500 | 3.3 | 3.2 | 0.2 | ~0.03 (correctly dull) |
| top 3% of 200 | 5.1 | 3.2 | 1.9 | ~0.32 (thin alone) |
| best in MLB | 9.0 | 3.2 | 5.8 | ~0.97 (a real card) |

This replaced a weighted score whose `timeliness`, `rootability`, and
`legibility` terms were hardcoded constants in every detector, contributing a
fixed 0.42 to 0.64 floor. That floor sat above `min_novelty = 0.25`, so the
emission gate was unreachable: a candidate with rarity exactly 0.0 still scored
0.42 and was emitted.

## Layer 5: render-time gates

| Gate | Enforcement |
|---|---|
| Digit audit | Every digit token in the caption must appear in `facts_json`. Numbers extracted from the rendered PNG are reconciled against the same payload. One mismatch aborts the draft. |
| Scope guard | The engine picks the strongest provably true framing tier. Any caption promoting the claim beyond it is rejected. |
| Subject gate | A franchise-scoped claim naming a player with no San Diego season raises rather than warns. |
| Logo gate | A card without the real logo asset raises. |

These are structural, not instructional. The caption writer is told the rules
and also cannot break them.

## Layer 6: the referee

`pad review` runs five adversarial lenses over the *argument*, not the
arithmetic. The referee may never compute a number: if it believes a figure is
wrong it must BLOCK and name the defect rather than fix it.

| Lens | Remit |
|---|---|
| `statistician` | Is the construction sound? Arbitrary endpoints, wrong denominators, survivorship-filtered populations, sample below the stabilization point, unaccounted multiplicity, correlated conjunctions. |
| `causal` | Does the claim assert a cause it has not earned? Attribution requires a non-team league cohort over the same window, reported as subject delta minus league delta against the control spread. |
| `coverage` | Is the claim inside the window its source supports? |
| `editor` | Is it worth a reader's attention? |
| `voice` | Does it read as written by a person? |

Any single BLOCK blocks. A verdict returned as PASS but with confidence below
0.6 blocks on the lenses where uncertainty is disqualifying. `block_rate_by_lens`
tracks each lens, because a lens that never blocks is a rubber stamp, which is
itself a defect.

Approval is server-gated on referee clearance, and `packet_hash` ties a
clearance to exact content, so editing a caption marks the clearance stale
rather than showing a green light the gate would refuse.

## Layer 7: the human

Posting is CLI-only. The Studio hands over `uv run pad post --live <id>` and has
no post button anywhere.

## After publication: self-grading

`predict.py` turns the falsifiable angles, the luck detectors that predict
regression toward a baseline, into dated predictions and grades them at
maturity. A prediction is gradeable only when the angle carries a `subject_id`,
a baseline, and a target.

Every prediction carries a stated probability. A bare direction is not a
scoreable forecast: a call the engine half-believes and one it is nearly sure of
both resolve to a single hit or miss, so a hit rate over them measures nothing
and cannot improve. Storing confidence turns the scorecard from a batting
average into a calibration curve.

Grading is directional on a cumulative season stat, so movement is diluted (a
30-day window is a slice of a season). That is surfaced rather than presented as
precision it does not have.

`pad predictions log | grade | scorecard`.

## Test coverage

665 tests, 11,804 test lines against 32,967 source lines (roughly 1:2.8).
Notable targets:

- `tests/test_prompts.py` (13 tests) asserts every prompt embeds the facts
  verbatim, the coverage windows, the banned voice tells, and a filled JSON
  contract example, so prompt drift breaks the build rather than a draft.
- `tests/test_results.py` proves a pasted payload carrying extra keys such as
  `"action": "approve_draft"` is inert, because shape alone selects the path.
- `tests/test_investing.py` covers the wealth ledger and the exemptions.
- `tests/test_gems.py` covers the subject gate, including the Aaron Judge case.
- `tests/test_verify.py` covers the digit audit and scope guard.

Run with `uv run pytest tests/`.
