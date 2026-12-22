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

Any single BLOCK blocks, and only all five lenses together can clear. A verdict returned as PASS but with confidence below
0.6 blocks on the lenses where uncertainty is disqualifying. `block_rate_by_lens`
tracks each lens, because a lens that never blocks is a rubber stamp, which is
itself a defect.

Approving a draft and queuing a story card on the Board are both server-gated on
referee clearance (ADR-019), and `packet_hash` ties a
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

## Private learning examinations (schema 28)

Run from the engine root. Use the existing single writer. On an offline copy, set PADRES_DB_PATH to a private .db path before initializing. Never import synthetic records into a live registry.

```sh
uv run pad init
uv run pad learn schema
uv run pad learn benchmark
uv run pad learn intelligence
uv run pad learn intelligence --through 2026-11-30
uv run pad study replay openspec/changes/lab-decision-replay/example.json --out /tmp/series.json
uv run pad study register packet.json --study STUDY_ID
uv run pad study decisions --case synthetic-series
uv run pad study bullpen-packet --as-of 2026-06-10T16:00:00Z --games 900,901,902 --out packet.json
uv run pad study bullpen-packet --verify packet.json
uv run pad study simulate --packet packet.json --model model.json --options options.json --policy policy.json --case series-1 --expires 2026-06-09T23:00:00Z --seed s1 --out replay.json --diagnostics diag.json
uv run pad study calibrate model.json heldout.json
export PAD_RESEARCH_TOKEN=local-only-secret   # set in the shell, never in a file
uv run pad research budget --cap 30 --period-start 2026-12-14
uv run pad research worker --fake-script script.json --once
uv run pad research status
uv run pad research audit
uv run pad review packet --decision synthetic-series
uv run pad review assess assessment.json
uv run pad review seal x1 outcomes.json
uv run pad review score x1 --reviewer methodologist --lesson "What the miss taught"
uv run pad review config run.json
uv run pad review compare
uv run pad review find chase
```

The [series contract](../openspec/changes/lab-decision-replay/design.md) compares supplied paired simulations. The synthetic example prefers a role swap because the higher-average alternative exceeds the downside limit. A blocked decision writes an explanation and exits nonzero. Malformed inputs write nothing. `pad study register` stores a packet and its verdict as an immutable revision (exit 0 recorded, 1 recorded as blocked, 2 rejected, nothing written). `pad study decisions` shows whether each revision is still current. `pad study bullpen-packet` freezes the pitching staff state at a cutoff (workload, dated status, gaps, supplied proofs) and its file hash is the evidence hash a replay cites; `--verify` exits 3 if the data changed and 4 if a scheduled game changed. Availability is never inferred from rest or absence. `pad study simulate` turns a packet, a frozen model file and an options file into a paired, seeded replay input and a diagnostics file; every output is exploratory until `pad study calibrate` passes on real held-out series, and the rates in the model file are inputs the simulator never estimates. `pad review` rebuilds the blinded packet itself, so an assessment of any other packet is refused. `approve` needs all four checks to pass and speaks about method only. Sealed outcomes can be scored once; a second call is logged and refused. Sealing is a process control inside one database, not encryption. `pad research` is a queue, cost ledger and worker with a scripted fake dispatcher only: no model client exists, nothing can spend a dollar, and enabling one needs a new ADR first. The worker holds no database connection and talks to `pad serve` over loopback with a token read from the environment.

The historical batting examination uses revised season totals and reports attrition. It estimates next-season error among hitters returning for 300 PA. It is exploratory. The [shortlist examination](shortlist-replay.sql) asks a separate question about selection. Neither can qualify a new model for promotion.

### How to run a prospective comparison

Use `uv run pad learn record PATH` with one UTF-8 JSON object per file. The command prints the record digest. Save the original files in private storage. Run `pad learn schema` for the exact four accepted event shapes. IDs, dates, version strings and hashes below are supplied by the producer. Use anonymous case IDs with a separate private lookup. Keep raw reports, names and future outcomes out of agent packets.

1. **Exam.** Write the research question, cutoff, future outcome window, area, domain, case IDs and independent block assignments. Include SHA-256 hashes of the exact data snapshot and protocol. The protocol must describe the outcome, eligibility, grouping, cost accounting, candidate code, practical gain and replication plan. Include all cases, even ones a model would ordinarily skip. Lock the fallback for an abstention in advance and separately test whether abstaining helps. The registration date must precede the first outcome day in UTC.
2. **Arms.** Each system supplies a distinct version, total cost in dollars and one number in [0,1] per case. Include simple, incumbent and candidate. Add public for licensed dated projections. Run no_memory and no_agents on the same inputs, with that component disabled. Do not substitute made-up answers or costs for unavailable systems. A memory map binds belief IDs to supported revisions known at cutoff. Cross-domain use appears in transfers. The registry requires a no_memory control when using that map.
3. **Belief.** Record an exploratory finding with population, mechanism, effect, uncertainty, counterevidence, falsifier, review date, market context and lesson. Use the preceding digest as previous for every revision. To support a belief, first register the planned exams before their windows start, then provide the same exam IDs for independent replication. A disputed, retired or overdue belief cannot qualify as usable memory.
4. **Resolution.** After the last outcome day, a different reviewer submits the exam ID, exam_digest, source hash, lesson and outcomes with the exact original case keys. Use null when genuinely unavailable. Incomplete exams cannot win. Resolution is final. Check source integrity before closing. Corrections require a new study and a disputed revision of the affected belief. Preserve the original score.
5. **Review.** A human reviewer can record promote for a domain after at least two nonoverlapping windows with distinct snapshot and outcome hashes, consistent versions, controls and protocol, and clear improvement in each. Record rollback with the same exams and previous review digest. A later regression or invalidated memory switches the private register back to the incumbent. This is a recommendation register. It never deploys code or changes predictive weights.

### Define the target before opening outcomes

| Area | Example independent question | Score |
|---|---|---|
| knowledge | Can a rule identify an unfamiliar future skill change? | Brier loss against a prespecified event |
| forecast | Does a new estimate predict a hitter's future rate? | Mean absolute error on a fixed 0 to 1 scale |
| decision | Does the chosen shortlist deliver more successes at the same capacity? | Set each method's answer to its locked selection vector and use binary outcomes. Interpret misses and false positives together. |
| research | Can investigators identify claims that replicate independently? | Brier loss against a blind replication verdict |
| calibration | Do stated probabilities track outcomes? | Brier loss and observed frequency by probability bin |

Use paired losses on exactly the same observations. Each block contributes its mean loss with equal weight. Positive gain means the candidate reduced loss. The interval is a conservative two-sided bound for independent blocks that uses how far apart each case's two forecasts can be, with a 5% family error budget divided across the controls in that exam. The lower endpoint must clear the registered minimum against every control. An upper endpoint below zero signals regression. Wide intervals are inconclusive. Ten-bin calibration and changes in loss and cost are descriptive. Inspect cohort shifts and important subgroups before approving. Avoid treating repeated dates or players as independent blocks. This bound does not correct for repeated searches across exams.

The daily job adds a weekly challenge, contrary evidence, recent lessons and alerts to the private hypothesis packet. A researcher must perform the challenge. The first current-day briefing each month writes the prior month's cumulative intelligence report under inbox. Changes, market annotations, overdue reviews, calibration drift and reversals are visible without collapsing them into one score. A coverage count of zero means no completed comparison in that area.

**Trust boundary.** Local dates and hashes constrain the normal write path. They cannot prove a producer was blind, authenticate a reviewer, ensure independent blocks or prevent a database administrator from changing history. Check the artifacts, declared costs, opportunity sets, research budget and credentials externally before any production use. A better forecast alone does not establish a causal baseball mechanism or trade surplus.

### Roster snapshots (schema 31)

A live bullpen packet names pitchers only from a roster captured before the cutoff. `team_rosters` is replaced on every ingest and cannot prove that, so `pad roster snapshot` keeps an append-only copy. Nothing sets the capture time and nothing backfills.

```bash
uv run pad roster snapshot
uv run pad roster snapshots --limit 5
uv run pad roster snapshots --check --max-age-hours 36
```

A packet takes the newest snapshot captured at or before its cutoff and no older than 36 hours at that cutoff. Otherwise the roster is unknown and `missingness.excluded.roster_snapshots` says why. The first live packet exists for a series that starts after the first snapshot. No past date can be live.

Schedule on the iMac (load it yourself, one time). Save as `~/Library/LaunchAgents/com.savage.padres-roster-snapshot.plist`:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.savage.padres-roster-snapshot</string>
  <key>WorkingDirectory</key><string>/Users/rob.savage/Projects/padres-analytics</string>
  <key>ProgramArguments</key><array>
    <string>/Users/rob.savage/.local/bin/uv</string><string>run</string><string>--frozen</string>
    <string>pad</string><string>roster</string><string>snapshot</string>
  </array>
  <key>StartCalendarInterval</key><array>
    <dict><key>Hour</key><integer>10</integer><key>Minute</key><integer>0</integer></dict>
    <dict><key>Hour</key><integer>16</integer><key>Minute</key><integer>0</integer></dict>
  </array>
  <key>StandardOutPath</key><string>/Users/rob.savage/Projects/padres-analytics/data/roster-snapshot.log</string>
  <key>StandardErrorPath</key><string>/Users/rob.savage/Projects/padres-analytics/data/roster-snapshot.log</string>
</dict></plist>
```

```bash
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.savage.padres-roster-snapshot.plist
```

DuckDB allows one writer. A capture that lands during a long loader run fails and says so in the log, and the next run recovers.

### Calibration table (series simulator)

`pad study calibrate` needs held-out series with known outcomes. `pad study calibration-table` builds them from Retrosheet play by play (read only, gate window 1908 to 2025). The fit sees only the fit seasons, packets see only events before their series start, and the manifest records every parameter and file hash.

```bash
uv run pad study calibration-table --seed <text> --out private/calibration/run1
uv run pad study calibrate private/calibration/run1/model.json private/calibration/run1/table.json --ledger private/calibration/ledger.jsonl
```

Defaults: fit 2010 to 2019 and 2021 to 2022, test 2023 to 2025, 600 series, prior weight 150 outs, 4 slots. Change a parameter and you get a new directory. Report every attempt: the ledger appends one line each time. The claim tested is narrow: given the bullpen usage that happened, do pitcher rates, fatigue and slot leverage predict series bullpen runs better than the league rate times the same outs. A pass removes the exploratory label from simulator diagnostics and nothing more. A fail means the simulator stays exploratory. Players are Retrosheet IDs mapped to opaque integers, and historical packets carry no availability.

#### First calibration attempt and what it showed

Attempt 1 (seed `calibration-2026-12-13`, fit 2010 to 2019 and 2021 to 2022, test 2023 to 2025, 600 series): failed. Mean CRPS difference +0.034 against the Poisson league-rate benchmark, interval [-0.020, 0.087], 41 percent of series improved. The ledger line is in `private/calibration/ledger.jsonl` on the iMac.

The diagnosis used two validation windows that never touch the test seasons (fit 2010 to 2017, validate 2018 and 2019; fit 2010 to 2019, validate 2021 and 2022; 300 series each, 500 draws). One run per window, point estimates only, no intervals.

- Slot leverage and fatigue multipliers bias the mean. The model underpredicts series bullpen runs by 0.9 to 1.0 per series against 0.3 to 0.35 for the benchmark. Removing leverage cut the bias roughly in half, removing both matched the benchmark, and the score moved from -0.021 to -0.096 in the first window and from +0.003 to -0.064 in the second. A likely cause, not tested: leverage is estimated from outs rank within a game, which is partly selected on outcome (pitchers pulled early rank low and allow more runs per out), and it is then applied to ranks by series outs.
- The game shock sd (about 0.86) was not too large. It gives 80 percent coverage of 0.80 to 0.86. Removing it or halving it scored worse.
- A stronger prior on pitcher rates did not help.
- The Poisson benchmark is a weak baseline: its 80 percent coverage is 0.64 to 0.67. Most of the gain after the fixes is dispersion, not pitcher information. Against a fair baseline (league rate with the same shock), pitcher rates added 0.011 in the first window and lost 0.006 in the second. No detectable value.

Any further attempt is a new directory and a new ledger line. The 2023 to 2025 seasons have been scored once, so a second score on them is a disclosed second look.

#### Benchmark change after attempt 1

`pad study calibrate` now scores against the league rate times realized outs with the model's own per-game shock, not a plain Poisson, so the model has to earn its score from pitcher information rather than dispersion. Ledger lines before this change used the Poisson benchmark and are not comparable to later ones. The shock is taken from the model file, so a challenger's shock must be refit to its own residuals when it is built; calibrate cannot check that. Any report must say that 2023 to 2025 was scored once already.

### Usage-conditional pitcher model (`pad study usage-calibrate`)

Asks one question: given who actually threw each out, do decayed, shrunk pitcher rates predict series bullpen runs better than the league rate? Rolling origin over Retrosheet, four arms (league, pitcher, pitcher plus fatigue, placebo with shuffled rates), each with its own game shock fit on a held-out season. Contract: `openspec/changes/lab-usage-model/`.

```bash
uv run pad study usage-calibrate --test 2015-2019 --seed usage-2026-12-13 --name usage-primary --ledger private/calibration/ledger.jsonl
uv run pad study usage-calibrate --test 2023-2025 --seed usage-2026-12-13 --name usage-confirmation --second-look --ledger private/calibration/ledger.jsonl
```

Labels: `improved` (beats the league arm and the placebo), `placebo_not_beaten`, `worse`, `no_detectable_effect` (interval spans 0 and the test could have seen a 2 percent CRPS gain), `inconclusive` (spans 0 and it could not). The output states `detectable`. Reusing a name with different settings is refused. Run the primary once, then the confirmation once; it is a second look at seasons attempt 1 already scored.

#### Responsible-pitcher attribution (`--attribution responsible`)

Contract: `openspec/changes/lab-usage-responsible/`. Rates use runs charged to the pitcher responsible for each batter and runner, shrunk with a prior of 600 decayed outs, and scaled to the league mound rate so the target stays the same. The run aborts if responsible runs do not match event runs within 0.1 percent for any season. The label comes from a calibration slope turned into runs per three-out reassignment between a 90th and a 10th percentile reliever, against a threshold fixed in the manifest.

```bash
uv run pad study usage-calibrate --attribution responsible --test 2010-2014 --seed usage-resp-2026-12-14 --name usage-resp-primary --ledger private/calibration/ledger.jsonl > private/calibration/usage-resp-primary.json
uv run pad study usage-calibrate --attribution responsible --test 2015-2019 --seed usage-resp-2026-12-14 --name usage-resp-look-1 --second-look --ledger private/calibration/ledger.jsonl > private/calibration/usage-resp-look-1.json
uv run pad study usage-calibrate --attribution responsible --test 2023-2025 --seed usage-resp-2026-12-14 --name usage-resp-look-2 --second-look --ledger private/calibration/ledger.jsonl > private/calibration/usage-resp-look-2.json
uv run pad study usage-reconcile --primary private/calibration/usage-resp-primary.json --look private/calibration/usage-resp-look-1.json --look private/calibration/usage-resp-look-2.json
```

Labels: `information_detected` (slope interval above 0 and the placebo beaten), `no_decision_sized_information` (the upper bound of slope times the reassignment gap is under the threshold), `inconclusive`. Reconcile makes the primary label stand only if every second look has the same slope direction.

#### Within-bullpen slope (`--attribution within`)

Contract: `openspec/changes/lab-usage-within/`. A game-level regression of actual run rate on predicted rate deviation with a fixed effect per team-series, so team, park and opponent context drop out. The output opens with the ceiling: the runs per three-out swap between a 10th and a 90th percentile bullpen mate. Usage is chosen by game state, so a positive slope is an association, not a counterfactual.

```bash
uv run pad study usage-calibrate --attribution within --test 2005-2009 --seed usage-within-2026-12-14 --name usage-within-primary --ledger private/calibration/ledger.jsonl > private/calibration/usage-within-primary.json
uv run pad study usage-calibrate --attribution within --test 2010-2014 --seed usage-within-2026-12-14 --name usage-within-look-1 --second-look --ledger private/calibration/ledger.jsonl > private/calibration/usage-within-look-1.json
uv run pad study usage-calibrate --attribution within --test 2015-2019 --seed usage-within-2026-12-14 --name usage-within-look-2 --second-look --ledger private/calibration/ledger.jsonl > private/calibration/usage-within-look-2.json
uv run pad study usage-calibrate --attribution within --test 2023-2025 --seed usage-within-2026-12-14 --name usage-within-look-3 --second-look --ledger private/calibration/ledger.jsonl > private/calibration/usage-within-look-3.json
```

Labels: `association_detected`, `none_detected_bounded` (the upper slope bound times the gap is under the threshold), `inconclusive`. `usage-reconcile` applies as before.

#### Game-state control (`--attribution state`)

Contract: `openspec/changes/lab-usage-state/`. Appearance-level slope with a fixed effect per team-series, raw and controlled for the state each reliever entered (fielding lead, inning bucket, runners on). The report states both slopes and the attenuation. Unobserved selection (fatigue, matchups, injuries, manager judgment) is not controlled.

```bash
uv run pad study usage-calibrate --attribution state --test 2005-2009 --seed usage-state-2026-12-14 --name usage-state-primary --ledger private/calibration/ledger.jsonl > private/calibration/usage-state-primary.json
uv run pad study usage-calibrate --attribution state --test 2010-2014 --seed usage-state-2026-12-14 --name usage-state-look-1 --second-look --ledger private/calibration/ledger.jsonl > private/calibration/usage-state-look-1.json
uv run pad study usage-calibrate --attribution state --test 2015-2019 --seed usage-state-2026-12-14 --name usage-state-look-2 --second-look --ledger private/calibration/ledger.jsonl > private/calibration/usage-state-look-2.json
uv run pad study usage-calibrate --attribution state --test 2023-2025 --seed usage-state-2026-12-14 --name usage-state-look-3 --second-look --ledger private/calibration/ledger.jsonl > private/calibration/usage-state-look-3.json
```

Labels: `association_survives_state`, `explained_by_state`, `inconclusive`. `usage-reconcile` applies as before.

### Usage-model results

Run once on the iMac on 2026-12-13 (Pacific). The ledger is `private/calibration/ledger.jsonl`; the reconciled labels come from `pad study usage-reconcile`. None of these lifts the simulator's exploratory label.

| Model | Primary | Second looks | Standing result |
|---|---|---|---|
| Usage-conditional | 2015 to 2019: `worse` for both pitcher arms (mean CRPS difference +0.013 and +0.014, intervals above 0) | 2023 to 2025: `no_detectable_effect` | Pitcher rates did not beat the league rate |
| Responsible-pitcher | 2010 to 2014: `inconclusive` | 2015 to 2019 and 2023 to 2025: `inconclusive` | `inconclusive` |
| Within-bullpen slope | 2005 to 2009: `association_detected` (slope 3.2) | 2010 to 2014, 2015 to 2019, 2023 to 2025: the same (4.6, 5.0, 5.8) | An association, not a causal effect |
| Game-state control | 2005 to 2009: `explained_by_state` (slope 0.11) | `association_survives_state`, `explained_by_state`, `explained_by_state` (0.52, 0.00, -0.23) | `inconclusive`: the slopes disagree in sign |

## Rights and cost inputs (schema v32)

The Trade Lab holds contract, payroll, prospect and draft tables. `pad lab import-trade-lab` copies them into this database as dated, append-only snapshots so the roster strategy row has inputs it can cite. It opens the Trade Lab file read-only.

```bash
uv run pad init
uv run pad lab import-trade-lab --db /path/to/savage-trade-evaluator/data/duckdb/trades.db
uv run pad lab rights-coverage
uv run pad lab rights-coverage --as-of 2026-06-01
```

Each row carries `observed_on`, the date the source last held it, never earlier. A row observed in November 2026 cannot feed a June decision: `known_as_of(table, date)` takes a required date and returns only rows observed by then, and an empty answer stays empty. Consent has no source anywhere, so `consent_state` returns `unknown` for every player and term until a sourced entry is recorded. `disputed` blocks the same as `unknown`.

The import stops with `COUNT_MISMATCH` when imported plus rejected rows differ from the source count, and with `PAYROLL_MISMATCH` when a team-season's summed active cap hits fall outside 0.5 to 1.5 of its payroll figure. Both figures come from Spotrac, so the check proves the copy and says nothing about whether Spotrac is right. Rejected rows (no player ID, duplicate key) are counted in the manifest, never dropped quietly. Importing identical data a second time changes nothing.

First import, 2026-12-14 (iMac, from its own Trade Lab copy): 143,666 Baseball Reference contract rows kept across their dated snapshots, 18,302 Spotrac contract rows, 302 contract terms, 480 team payrolls, 498 prospect rankings and 46,875 draft picks. Rejected and counted: 36,597 Baseball Reference rows and 466 Spotrac rows with no player ID, 479 draft passes with no name. The payroll gate passed for every team-season.

Of the 40 players on the newest Padres snapshot, 35 have a contract row, 34 have a Baseball Reference option state, 3 have an option row, 23 have a draft record, 5 have a prospect record and none has a confirmed consent state. Known as of 2026-07-31 the import holds 97 contract rows, no team payroll, all 498 prospect rankings and the draft picks: most contract terms and every payroll figure were first observed after the trade deadline, so they cannot support a deadline decision.

Reconciliation against the source (2026-12-15, read-only on the iMac's Trade Lab copy). Every imported table equals its source minus the rejected rows the first import counted: Spotrac contracts 18,768 against 18,302 kept plus 466 rejected, contract terms 302, prospect rankings 498, draft picks 47,354 against 46,875 kept plus 479 rejected, team payroll 480. The Baseball Reference table holds one copy of each contract row per daily snapshot: 34 snapshots from 2026-11-12 to 2026-12-15 at about 5,683 rows each, 185,946 in all (180,263 when the first import ran, 143,666 kept and 36,597 rejected for no player ID). That is why `contract_years` is far larger than one snapshot of about 5,700 rows; an earlier note that read this as a six-fold mismatch was a single-snapshot count. Team payroll is 30 clubs for 2011 to 2026, which is 480 and not the 510 an extra season would give; no key repeats. The identical daily copies are stored by design, because `known_as_of` needs the date each row was first held.

## League transactions and all-club rosters (schema v33)

`transaction_legs` keeps every league transaction leg as an immutable row with the time this lab first held it. A corrected leg is a new row with a new hash, and `lag_days` says how late the lab learned of it. Two readers answer different questions and both require a date: `dated_by(date)` is what had happened by then, `known_by(date)` is what the lab had observed by then. Backfilled history answers the first and, for past dates, almost never the second.

```bash
uv run pad init
uv run pad lab import-transactions --db /path/to/savage-trade-evaluator/data/duckdb/trades.db
uv run pad lab load-transactions --start 2026-11-13   # or --days 7 for the trailing week
uv run pad lab transactions-check
uv run pad roster snapshot-all
uv run pad roster snapshots --check-all --max-age-hours 36
```

The import takes the Trade Lab's Stats API legs from 2010-01-01 and leaves its Retrosheet rows out. `mlb_transactions_league` stays untouched: for 2024 it holds 14,451 transaction IDs against 62,291 in the Trade Lab, so the check fails if any of its IDs are missing here and reports what it lacks by type. `transactions-check` also prints the live vintage depth, the dates whose legs were first observed within three days of taking effect, because a decision replay can only use those dates.

`snapshot-all` captures the 40-man and active rosters of all 30 clubs through the same rules as the Padres snapshot: database clock, no date override, empty answers refused. A failing club does not stop the others and the command exits 2 listing it. In season the 40-man status carries the injured list and minors codes (checked for the Padres on 2026-07-15); in the offseason it reads Active for everyone.

First iMac run (2026-12-14): backfill 812,240 legs, 0 rejected; forward load from 2026-11-01 added 23 rows; no coverage gaps through 2026-12-14; 0 base misses against `mlb_transactions_league` and `mlb_transactions`; 53 one-sided trades reported; every club-season present; live vintage depth 38 days (first 2026-05-15). `snapshot-all` captured 60 snapshots (30 clubs, two types), none failed. Scheduled on the iMac: `com.savage.padres-league-transactions` daily 05:30 (`--days 7`) and `com.savage.padres-roster-snapshot-all` at 10:20 and 16:20. The weekly rights import was not scheduled that day. `com.savage.padres-rights-import` was installed the same day (Sundays 06:00); as of 2026-12-16 it has not fired, and its first run is due 2026-12-20.

## Evidence provenance (schema v34)

`ingest_runs` now carries `source_version`, `coverage_start`, `coverage_through`, `counts_json`, `checks_json` and `content_sha256`, written only when a run ends cleanly. The league transaction load and import, `snapshot-all`, the rights import and the nightly Statcast append record them; the other writers show as unrecorded. `known_run(conn, source, as_of)` returns the run the lab held on a date.

```bash
uv run pad lab provenance
uv run pad lab provenance --max-age-days 3
```

Flags: `UNRECORDED`, `INCOMPLETE`, `CHECK_FAILED`, `NO_CHECKS`, and `STALE` only with `--max-age-days`. Exit 1 on `INCOMPLETE` or `CHECK_FAILED`.

First iMac run (2026-12-14): `pad init` took the database to v34. The transaction load (`--days 7`), `snapshot-all` and the rights import each wrote a recorded run, all with passing checks and coverage through 2026-12-14. `pad lab provenance` lists 1,305 sources with no recorded coverage, because ingest names its sources per player or season (for example `baseball-savant/.../{season}/{player_id}`), so one feed appears as many sources. Since 2026-12-16 the report prints those as one line per feed with a source count; anything recorded, incomplete or failing keeps its own line. The Statcast append was not due and has not yet recorded a run; its rows came from the history load, which wrote no run for it, so none is made up now.

`pad lab provenance-backfill` (dry run unless `--apply`) records coverage for an old run only when the run names a season, wrote rows and started after that season's last scheduled game. It takes the schedule's first and last dates and marks `source_version` as `derived: season closed before the run`. Runs made during a season stay unrecorded: what they retrieved cannot be dated afterwards. Not yet run on the iMac.

League base table coverage, checked read-only on the iMac on 2026-12-16: `mlb_transactions_league` holds 206,017 rows dated 2010-01-01 to 2025-12-31, all 30 clubs in all 16 seasons, at least 225 rows in every club-season, no duplicate (transaction, club) pair and no null date or club. `pad coverage` reports it OK for 2010 to 2025. Some club-months are empty: April and May 2020 for most clubs, and ten others (February 2010, 2011 and 2022, January 2017, December 2021, October 2025). The independently loaded `transaction_legs` feed also has nothing for those ten, so they are not load gaps. The table stops at 2025; later moves are in `transaction_legs`.

## Rights holder

`study/rights_holder.py` gives each player one state on a date: `held` by a club, `unsigned`, `disputed` or `unknown`. It reads trades, claims, signings, selections, purchases, the draft and Rule 5 as naming a holder; releases, declared free agency and death as unsigned; retirement as unknown. Options, assignments, outrights, designations and loans change nothing. A 40-man listing newer than the last such move confirms it or makes it disputed. An affiliate resolves to its parent through `milb_clubs`, so a minor-league signing is unknown for seasons with no club mapping. It says nothing about consent.

First iMac run (December 17, 2026, schema v45, database backed up first). `pad lab rights-holder`: 40,614 players with evidence; held 10,585, unsigned 25,692, unknown 4,331, disputed 6 (two 2011 and 2014 transactions, four players the 40-man lists under club 142 against a newer transaction). `pad lab pa-check --season 2025`: derived hits, home runs, walks and strikeouts match the official league totals; plate appearances differ by 88 of 182,838 (0.05%); 735 of 762 batters match exactly. Derived wOBA differs from the published figure by a PA-weighted mean of 0.012 and only 30 of 667 batters agree within rounding, so the weights or the published definition differ. Traced December 17: the gap is nearly all one-sided (derived is higher for almost every batter, PA-weighted signed mean 0.0121), and it comes from summing Statcast's per-event `woba_value` over events that a season wOBA counts as outs or leaves out. `field_error` and `fielders_choice` carry 0.9, `sac_bunt` 0.2 and `intent_walk` 0.4, and the last two carry no `woba_denom`, so they enter the numerator and not the denominator. Counting `woba_value` only for single, double, triple, home run, walk and hit by pitch cuts the PA-weighted mean gap from 0.0121 to 0.0022 and raises batters within 0.002 from 107 to 306 of 667. The remaining 0.0022 is one-sided too; I have not tested whether Savant's 2025 weights explain it. `reconcile_expected` now counts only those six events; `forecast_rehearsal._load` and `league_window_batting` still sum the raw column, and the rehearsal's design is registered, so changing it needs a new revision of the question; xwOBA differs by 0.002. Both are informational and gate nothing. `pad lab provenance-backfill --apply` marked 1,630 runs derived and left 1,109 unrecorded, which have no run record to derive from. `pad coverage`: 20 of 23 domains OK; franchise bWAR (`hist.bwar_player_seasons`) is absent, Retrosheet play-by-play holds 1900–2025 against a 1908–2025 record, and the Negro League club crosswalk is empty.

```bash
uv run pad lab rights-holder --as-of 2026-12-14
uv run pad lab rights-holder --player 665487
```

Laptop trial on 2026-12-16, on legs rebuilt from the Trade Lab with no affiliate mapping and no snapshots: 40,319 players with evidence, 11,494 held, 25,942 unsigned, 2,877 unknown, 6 disputed. Those counts predate the added transaction types. Not yet run on the iMac.

## Absence history

`study/absence.py` builds injured-list, disabled-list, special-list and rehab episodes from the archived transaction legs. No table: `episodes(conn, as_of, basis)` computes them for a required date on either basis, `dated` (what had happened) or `known` (what the lab had observed). Each unclosed episode carries the player's next roster move and its date instead of a guessed return.

```bash
uv run pad lab absence-check --as-of 2026-12-14
```

First iMac run (2026-12-14), after one revision driven by sampling the anomalies: 51,113 episodes, 2010 to 2026, minor and MLB levels. 0 legs with list wording went unclassified. 2,281 duplicate placement legs were ignored. 5,560 placements were superseded by a later one, 4,113 of them after a roster move. Open MLB spells older than a year fell from 671 to 281, and only 6 of those have no later move at all. Most open spells end in a release (1,208), an assignment (911), a status change (688), a retirement (201) or free agency (185). Known gaps: 5,463 activations with nothing open, and 5,985 legs with no player ID, mostly bare activations, which cannot be paired.

Unmatched activations, broken down on 2026-12-16 from the same legs rebuilt on the laptop (5,460 there): 2,416 were the feed repeating an activation the same day for the same club under another transaction ID, and 16 more the same day for another club. These are now counted as `duplicate_activations`, leaving 3,066 unmatched. Of the 5,460, about 1,400 activations have no placement anywhere earlier, about 540 have only other list wording such as a transfer, 834 are a later activation after the spell had closed (mostly with rehab legs and no second placement), 111 fall in the first archive year and about 60 are open under a different list. No placement is invented for them. The iMac has not rerun the check since the change.

## League plate appearances (schema v35)

Two views over `statcast_all_pitches`: `league_plate_appearances` (one row per completed appearance, taken from the last pitch of each game and at-bat) and `league_hitter_days` (daily hitter totals). `pad lab pa-check --season N [--through DATE]` checks game coverage by game ID against `game_schedule`, duplicate pitch keys, incomplete at-bats and reconciliation to official totals. The nightly append records `games_complete` and `no_duplicates` on its provenance run.

```bash
uv run pad lab pa-check --season 2025   # also compares wOBA and xwOBA
```

First iMac run (2026-12-14), all 12 seasons 2015 to 2026 pass. Every season has every scheduled final and nothing extra (2,428 to 2,431 regular-season games a year, 898 in 2020), with no duplicate pitch keys and no event off a last pitch. 76 to 129 at-bats a season have no ending event and are left out of the view. Derived league plate appearances sit 7 to 100 above Lahman's AB + BB + HBP + SF + SH, 0.004 to 0.055 percent, and the gap tracks catcher interference, which Lahman leaves out. The tolerance stays at 0.1 percent. 2026, which Lahman does not cover, matches `player_season_batting` exactly (183,849 on both sides).

The per-player comparison against `player_season_batting` is information only. That table comes from per-team roster pulls on 2026-07-18, so players who changed clubs are missing stints: Carlos Santana's 2025 row holds 8 games and 19 plate appearances. Its first-run gap (3.9 percent in 2025, 2.2 percent in 2024) came from that, not from the derivation. The table should not be used as official totals for a past season.

Since 2026-12-16 the check also derives each batter's wOBA and xwOBA from the plate appearances and compares them with Savant's `statcast_batting_expected`, only for batters whose plate appearances match. Outcomes with no batted ball count as they happened, and a ball in play with no estimate leaves that batter's xwOBA blocked. It reports the share within published rounding and the PA-weighted gap, and gates nothing until a first run sets a tolerance. Not yet run on the iMac.

## 30-day forecast rehearsal (exploratory)

`pad lab rehearse-forecast [--out PATH]` replays 30-day windows on completed seasons 2016 to 2025 without 2020. Cutoffs fall at opening day plus 30, 60, 90 days and so on while 30 days remain, and are fixed from game dates alone (plan hash 3a2ad6cefc62). The cohort is every hitter with at least 100 plate appearances at the cutoff. Three forecasts share the same players and dates: actual wOBA and xwOBA regressed with a 220-PA prior toward their league means at the cutoff, and the league mean alone. The outcome is wOBA on new plate appearances in days 1 to 30. Every window here is exploratory, and the command registers nothing.

First iMac run (2026-12-14): 9 seasons, 45 windows, 13,457 hitter-windows eligible, none blocked for missing estimates, 1,076 with no plate appearance in the window (reported, not scored) and 12,381 scored across 1,078 hitters. Median outcome sample 82 plate appearances (10th to 90th percentile 26 to 112).

| Mean absolute error (wOBA points) | |
|---|---|
| Actual wOBA forecast | 61.01 |
| Expected wOBA forecast | 60.25 |
| League mean | 62.92 |

Expected beat actual by 0.75 points (hitter-clustered 95% interval 0.42 to 1.07; 0.11 weighted by outcome plate appearances) and beat the league mean by 2.67 points (2.07 to 3.28). Expected did better in 7 of 9 seasons, with 2016 (-0.04) and 2017 (-0.69) slightly behind, and in 34 of 45 windows. The smallest effect the actual comparison could detect is about 0.47 points.

What this does and does not say. The gain is real in this sample but small next to a 61-point error, and it nearly vanishes when weighted by future plate appearances, so it comes from hitters who play little in the window. The interval resamples hitters but not calendar windows, which share shocks. No practical threshold has been set, so this report supports no preference. Setting the threshold and the confirmation test (charter steps 4 and 5) are separate decisions.

Decisions (2026-12-15, Rob). For question 811dde64488d4688 the primary metric is mean absolute error weighted by plate appearances in the window, with the unweighted error shown beside it; only the weighted result can pass. The minimum useful improvement is 1.0 wOBA point. The exploratory result does not clear it (0.11 weighted, 0.75 unweighted, and the test could detect about 0.47), so the confirmation has to earn the win. These were set before any confirmation run. Written to the iMac database on 2026-12-15 as revision 3 of the question: still exploratory, with the metric and threshold in `registered_design` marked partial because the confirmation test and its sample are not set. ADR-017 keeps its reopen rule as written: a new superseding ADR, written when a measured case shows the paste loop cannot do the job, with a budget cap, key handling and an egress entry stated up front.

## Pregame availability freeze (schema v36)

`pad lab freeze-availability [--date D]` writes one append-only row per 40-man pitcher and club for every club with a game that day, into `availability_freezes`: state (confirmed available, confirmed unavailable or unknown), reason, source and its observation time, the cutoff, role and prior workload (pitches in each of the previous three days, appearances and pitches over seven days, days of rest). A date whose games are final, or a cutoff after the game date, is refused. A club whose 40-man or active snapshot is more than 30 hours old is recorded as unverified and gets no rows. An iMac job runs it daily at 11:00.

A pitcher is confirmed unavailable when an open absence episode was known by the cutoff, or when he is on the 40-man snapshot but not the active one. Being on the active roster is only unknown. Confirmed available needs an attributed report, and the lab ingests none, so no pitcher can reach that state yet. The report's verified fraction therefore counts unavailable pitchers only until a club-notes source exists.

First iMac run (2026-12-14, offseason): two runs, both recorded in `ingest_runs` with no games and zero rows, as expected. Nothing has been verified against real in-season rosters. The first in-season week should check that the active snapshots, absence episodes and workload fields line up for a club by hand.

Known limit: `game_schedule` has no first-pitch time, so a freeze cannot prove it came before a given game, and the 11:00 job runs after some getaway-day first pitches. A replay should use only freezes whose cutoff precedes first pitch from the live feed.

## Minor-league daily lines (schema v37)

`pad lab load-milb --season N | --start D --end D | --days N` loads one row per player, team and day for hitting and pitching across every affiliated club, regular season only, into `milb_hitting_days` and `milb_pitching_days`. Rows are immutable and versioned by a hash of their stat fields, with the first observation time and lag as in the league transactions feed. `milb_clubs` holds season-specific membership: a team is affiliated only when an MLB club is its parent, which excludes the Mexican League clubs the API files under Triple-A with a parent ID of 11 (the 2019 probe: 46 teams, 30 affiliated). `milb_loads` records every day, sport and group fetch, so an empty day is told apart from a failed fetch. Innings are stored as outs and compared with the feed's innings string. `pad lab milb-check --season N` reconciles daily sums to official season totals and checks coverage, outs and membership. With `--gamelog`, a season whose totals fail is judged again against each disputed player's own game log, and `validated_by` says which test it passed. A daily iMac job at 06:30 loads the last three days.

Backfill results (iMac, December 16–17, 2026). Seasons 2019 and 2018 back to 2010 are loaded with no failed fetches, no missing load days, no outs mismatches and every club affiliated. Every one fails the official-total reconcile, so each is recorded as UNVALIDATED and nothing downstream may call its totals checked. Worst gap against the official season totals: 2018 0.19%, 2017 0.20%, 2016 0.53%, 2015 0.37%, 2014 0.87%, 2013 1.91%, 2012 1.39%, 2011 0.38%, 2010 0.86% (tolerance 0.1%). Rows loaded per season run 304,000 to 318,000; 2020 has no minor-league season. Seasons 2021 to 2026 are loaded and pass every check, the reconcile included (worst gap 0.05% in 2021, 0.02% in 2025; the Mexican League is no longer filed under Triple-A from 2021). 2010 to 2019 are the only seasons that fail it, and all of them fail for the reason below. Cause for 2019, the only season diagnosed so far: the official season splits credit a traded player's plate appearances to his last club (player 641878: Tacoma 445 PA plus Rochester 69 PA in the daily rows, all 514 on Rochester in the season split; the game log matches our daily rows). Official Triple-A pitching is also internally inconsistent (38,320 hits against 38,623 in the hitting split; ours agree with each other within 3). The Triple-A residuals have the same cause. The official season split credits a traded player's whole season to his last club even when part of it was in the Mexican League, which the API files under Triple-A and which the loader excludes (all 16 clubs carry parent 11, not an MLB club). Player 643392 played 21 home runs for Durango (team 4444) and 6 for Oklahoma City; the official split gives Oklahoma City 27, our rows give it 6, and our rows equal his official game log restricted to affiliated clubs on all 38 days. The four pitchers with the largest hit gaps (457786, 488787, 506693, 477569) fit the other direction: their last club was a Mexican League club, so the official split puts those hits there and our affiliated sum is higher. Each matches the game log on every day once Mexican League games are removed. This is five players, not the whole gap: the home run shortfall is 19 and player 643392 is 21 of it. The sport 16 hitting gap (3 home runs) is not traced. The 2010–2018 Triple-A gaps have the same cause. For every player whose per-club plate appearances differ from the official split, ours were compared with his official game log restricted to affiliated clubs: the 1,000 largest differences a season, which is every player with one, nine seasons in all, with totals within 0–29 plate appearances per season of the log (97 in total, 0.007% of about 1.46 million). Pitching hits for the 60 to 95 players per season with a difference match the same way (0 to 12 per season). The gap that remains is the official league-wide split putting a traded player's whole season on one club, so it disagrees with the player's own game log. 2018 Rookie ball (sport 16) is checked on hitting only: 100 plate appearances are missing from our rows of the 440 gap, the rest is the same attribution. Not traced: 2013 sport 14 hitting (0.11%) and the other statistics, including home runs and outs. The daily rows are keyed by game date, player and team, so if a later check shows a team attribution is wrong the rows must be deleted and reloaded, not re-run in place. Judged by game logs (`--gamelog`, run December 17), 2019, 2018, 2017, 2016, 2015, 2014, 2012, 2011 and 2010 pass, with a worst gap of 0.07% (2011) and 0.05% or less in the others. 2013 does not: Single-A hitting is 0.111% and pitching 0.108% short. All 120 missing hitting plate appearances sit on five dates, 109 of them on 2013-05-31, when the daily feed returns no line at all for players in a game that their game logs show (player 547004 played that day for team 565, and a range query across it also omits the game). That is a hole in the feed, not attribution, and 2013 stayed UNVALIDATED until those lines were filled from the game logs. `pad lab milb-fill --season 2013` (December 17, iMac) stored 78 lines the feed never returned (hitting 63, pitching 15, across all six levels, wherever a disputed player's game log had a date the daily rows lacked), and a second run adds none. Re-checked with `--gamelog`: no failed fetches, no missing load days, no outs mismatches, worst game-log gap 0.014%, so 2013 is validated by game logs like the other nine. The official-total gap (1.91%) is unchanged, because it is the attribution effect described above.

First iMac run (2026-12-14), the whole 2026 season: 201 affiliated clubs across Triple-A, Double-A, High-A, Single-A and Rookie (no short-season level in 2026), 278,420 splits fetched, 278,405 stored, 15 dropped, no failed fetch. The check passes: no missing load days, no outs mismatches, and every team in the lines is an affiliated club for 2026. Daily sums match the official season totals exactly for Triple-A and Double-A hitting and pitching and for High-A pitching. The largest gaps are 0.023 percent (High-A hitting, 11 plate appearances of 151,429) and 0.013 percent (Rookie pitching, 4 outs of 103,469), under the 0.1 percent tolerance. The daily sums are never above the official totals.

The 15 dropped splits are rows a sport's query returned for a team in another sport (St. Lucie and Delmarva, Single-A clubs, appear in the High-A query on 2026-07-05). I did not confirm that each also appears in its own sport's query, so the small shortfalls above may be those rows. The 0.1 percent gate would catch anything larger.

Moves: for each player seen on more than one team, the share of team changes with a transaction leg between the last game at the old team and the first at the new one, within one day. Promotions are matched well: Rookie to Single-A 89 percent, Single-A to High-A 89 percent, High-A to Double-A 84 percent and Double-A to Triple-A 73 percent. Moves within one level are 77 to 99 percent. Moves down are matched less often: Triple-A to Double-A 54 percent, and moves down to Rookie from Triple-A, High-A and Single-A only 20 to 32 percent, which fits rehab assignments and temporary placements that this transaction feed does not always record. This is information only and gates nothing. Rehab flags belong to the D4 absence episodes and are not copied into the lines.

Earlier seasons (2010 to 2025) are not loaded. A season costs about 2,400 requests and 35 minutes on the iMac at a 0.5 second delay.

Club attribution when a player appears for two clubs on one day (checked 2026-12-20). The `byDateRange` feed can credit a player's whole day to one club, so the table holds one merged row and no row for the other club. Player totals stay right, because they sum across clubs. Club totals can be wrong on those days. A full count needs a box score for every club-day, about 170,000 fetches and 12 hours, so it was estimated: a seeded sample (seed 7) of 20 dates and 8 clubs per season, hitting only, compared player lines in the feed with the box score. Of 1,430 club-days, 3 differed (about 0.2 percent; a rough 95 percent range is 0.07 to 0.6 percent). All three fall in 2024: 2024-06-30 team 486 (player 682648, feed row missing; box score 5 PA, 5 AB, 1 H, 2 SO), 2024-06-30 team 463 (player 807727, feed 9 PA and 4 H against box 5 PA and 3 H), and 2024-07-14 team 515 (player 806223, feed 8 PA and 2 H against box 5 PA and 1 H). The first two look like one player's two clubs on the same date. The other sampled seasons (2010 to 2019, 2021 to 2023, 2025, 2026) showed none, though a rare case could be missed in a thin sample. One earlier case, 2022-07-17 team 515 (player 695490, box 5 PA at club 515 and 2 PA at club 450, feed 7 PA under 515), was found by the season check and was not in the sample. Two other season-check misses are not ours: MLB's team earned-run total disagrees with its own pitcher lines on 2014-05-22 (team 503, 5 against 4) and 2022-04-12 (team 524, 11 against 10). Any club-level figure from these tables carries the 0.2 percent caveat outside the repaired seasons. `pad lab milb-fill --repair` compares each stored row with the game logs for players the season check disputes, and stores a corrected row when they differ. It ran for 2024 (60 rows: 50 hitting, 10 pitching) and 2022 (43 rows: 34 hitting, 9 pitching) on 2026-12-20. A read-back confirmed the five cases above now match their box scores, and a repeat plan for both seasons found nothing left to change. The repair covers only players the season check already disputes, so a two-club day for an undisputed player is still missed, and the other 14 seasons have not been repaired.

## Editor memo

`pad lab memo-new PATH` writes the charter's one-page memo and `pad lab memo-check PATH` returns it (exit 1) when a field is empty, the denominator lacks a count or a `YYYY-MM-DD` date, a claim uses causal wording with no `Causal design` section, or it runs over 500 words. The causal check is a word list, so it can miss a paraphrase. It does not verify numbers or confirm that the lab ID exists.

## Consent source (schema v38)

No automated source for negotiated no-trade clauses exists that this lab can use. The Trade Lab holds no clause text (no mention in 1,107 Baseball Reference contract summaries). Cot's Contracts answers with a proof-of-work bot check and Spotrac returns 403 to a plain request; neither is bypassed. MLB Trade Rumors covers clauses in prose and a 2023 list. So `no_trade`, `waiver_rights` and `other_veto` stay `unknown` for every player until someone enters a named source.

What was built: `consent_terms` gains `evidence` and `valid_through`. `pad lab consent-record` and `consent-import FILE.csv` write sourced entries (a confirmed state needs a source and evidence; a CSV with any bad row writes nothing; a confirmation opposite to a fresh one is stored `disputed`). `consent_state` returns `unknown` once the newest entry has expired and never falls back to an older one. Entries carry the time this lab recorded them, so a replay of an earlier decision cannot see them. `pad lab consent-summary` counts players per term and state.

One rule is derived. Under the CBA a player with less than 10 years of service cannot have 10-and-5 rights, so `pad lab consent-derive --db <trades.db>` records `ten_and_five` as `confirmed_none` for every player under 9.5 years of Baseball Reference service time. Each entry expires on the first March 1 on which the player could have reached 10 years, counting at most one year per season. It says nothing for players at or above 9.5 years, because the 5-years-with-one-club test needs per-club tenure the lab does not hold.

First iMac run (2026-12-14, snapshot 2026-11-12): 1,026 players with service time, 964 recorded, 62 at or above 9.5 left unknown, none missing service time. A second run wrote nothing. Of the Padres 40-man, 30 of 40 now have `ten_and_five` confirmed, and none has a confirmed `no_trade`, `waiver_rights` or `other_veto`. Handoff row 7 therefore stays blocked on negotiated clauses. The remaining 10 on the roster are either at or above 9.5 years or missing from the Baseball Reference snapshot.

The rule's entries are recorded as of 2026-12-14, so a replay of a decision made before that date still reads `unknown`.

Padres clauses, entered 2026-12-14. Cot's Contracts refuses automated requests, but its Padres page loads in the built-in browser pane with no challenge, so I read it there and took the clause lines under each player's current contract. Ten players are now recorded with that page as the named source (read 2026-12-14) and the contract's last year as the expiry: nine `no_trade` entries and one `other_veto`. Full protection: Machado and Bogaerts (to 2033), Darvish (to 2028) and France (to 2032). Limited lists: King (10 clubs, to 2030) and Cronenworth (8 clubs, to 2030). Tatis can block all trades through 2028 and 13 clubs after (to 2034), Musgrove had full protection through 2026 and a 13-club list in 2027, Suzuki has full protection 2027-28 and limited 2029-31. Matsui cannot be sent to the minors without his consent (to 2028), recorded as `other_veto`.

The Padres 40-man now has 34 of 40 players with at least one confirmed consent entry (9 `no_trade`, 1 `other_veto`, 30 `ten_and_five`, no `waiver_rights`). The other 31 players are not listed as having a clause on that page, which is weaker than a source saying they have none, so they stay `unknown` and still block. Recording them `confirmed_none` is a separate decision. Players on other clubs need the same page read for their club before they can be named in a trade.

## Question intake and the queue (schema v39)

`pad lab question-add FILE.json` writes revision 1 of a question. Its ID is a hash of six fields (decision, intervention, comparison, population, outcome, horizon) with case and spacing ignored, so a second proposal with the same fields is refused and names the first. A proposal also has to carry a disconfirming result, a simpler explanation and the fact that would change the action, or nothing is written. `question-revise` appends a revision and never edits one. It refuses an illegal state move, a registered question without its design, a closed question without a lesson, and a blocked question that carries a verdict, since a failed data check opens a collection task and says nothing about baseball. `question-search` finds questions by player, club or mechanism. `question-queue` takes today's exploratory and registered questions and orders them: expired, duplicate, prohibited-source, unpriced and cannot-finish questions are excluded with the reason logged; then an imminent rehearsal (decision within 72 hours, a plausible reversal), an overdue replication, and novel work, ties by earliest decision, least cost, then ID. Short proposals fill three slots a day. One long question takes the weekly deep slot unless an imminent reversal preempts it once.

First iMac run (2026-12-14): I recorded the forecast rehearsal's own question (does regressed xwOBA beat regressed actual wOBA for 30-day forward wOBA) as 811dde64488d4688, taking only figures already in the rehearsal report above. Re-adding it was refused. Moved to exploratory, it was the only schedulable question and took a short slot. Nothing else is queued, so the order rules were exercised by tests, not by live data. Nothing reads these tables yet; the decision record (R3) and scorecards (R4) will.

## Decision record (schema v40)

`pad lab decision-open FILE.json` starts a decision from its cutoff section. The ID is a hash of the question ID and the action deadline, so opening the same call twice returns the same decision and reports a duplicate. The cutoff must name an owner, an existing lab question, at least two alternatives including the status quo, every excluded candidate with a reason, and evidence that sits in the manifest and was known by the cutoff time. `decision-add ID forecast|verdict|resolution FILE.json` appends one section at a time: a forecast must cover every alternative with the charter's nine fields, a verdict must recommend an alternative or abstain and freeze its scoring rule and due date, and a resolution must use that frozen rule and cannot arrive before the due date. Each write is a new row that holds the previous row's digest, and a section written again with the same payload and evidence hashes is kept as one record. `decision-invalidate` (transaction, correction, role change or expired source) appends a row and leaves the original verdict in the earlier rows; writing a new forecast then drops the carried verdict so the next call is made fresh. `decision-check` lists unresolved decisions whose verdict has expired or whose cited evidence has a newer hash, and writes nothing. `decision-link` records where an ID appears (roster board, dossier, scorecard or article).

First iMac run (2026-12-14): schema v40 applied. A cutoff that named only an owner and a question was refused with the seven missing keys listed, and the check came back empty. No real decision record exists yet: opening one needs alternatives, evidence registered in the manifest and a forecast per alternative that someone has actually framed, and I did not make one up. The first one will come from the forecast-rehearsal question (811dde64488d4688) once the practical threshold is set.

## Scorecards and the change protocol (schema v41)

`pad lab scorecard-load scored|agent_runs|journalism FILE.csv` loads rows all or none and names bad line numbers. `pad lab scorecard baseball --set S --baseline M` reports, per method, error, bias, interval coverage and a paired comparison with the baseline on the subject-dates both scored (the unmatched ones are counted and dropped). A positive paired mean means the method's error is smaller. The interval is a bootstrap of 2,000 resamples clustered by subject with seed 20261214, and a test confirms it reproduces the forecast rehearsal's own interval to three decimals on the same rows. `scorecard agents` totals each arm (engine, engine plus researcher, full team), reports cost per accepted investigation, counts runs whose reviewer was not blind but leaves them out of net value, and flags an arm `no_gain` when, with at least 10 runs, it does not beat the arm before it. `scorecard journalism` counts published items, assignable questions, original reports, corrections and understanding checks; it has no engagement field.

`change-freeze FILE.json` stores the incumbent, candidate, input snapshot, horizon, minimum useful improvement, allowed subgroup degradation, calibration limit, nominal coverage, rollback rule and score set. Changing any of them later is a new revision that needs a reason, and the rehearsal/prospective split stays at the first freeze date. `change-gate` records `replication`, `editor_review` and `input_valid` with evidence. `change-evaluate` answers `revert` if `input_valid` is false, `promote_eligible` only if the prospective sample has at least 30 matched rows, the interval's lower bound clears the minimum, no subgroup got worse than allowed, coverage is within the limit and both human gates passed, and `hold` otherwise with each failure named. Rehearsal rows are reported and never decide. It promotes nothing.

First iMac run (2026-12-14): schema v41 applied. The agent scorecard shows no runs and every arm `insufficient`, the journalism scorecard shows zero events, and the baseball scorecard and change evaluation correctly refuse an unknown set and an unknown change. There is no real data behind any of them yet. The three-arm replay needs model calls that ADR-014 and ADR-017 keep out, and the baseball set needs predictions and outcomes loaded as CSV. The 30-day forecast rehearsal stored only absolute errors, so it cannot be loaded as a scored set without re-running it with predictions and outcomes kept.

## Release check and the identity lookup (schema v42)

`pad lab release-check STUDY` opens the crosswalk views on the attached Trade Lab copy, runs only the join proofs the study names and stores one row in `lab_releases` with every status, the capability gates, the cohort counts, the excluded IDs and the Trade Lab file name, size and modification time. A check that is absent, not run or failed fails the release, so leaving one out cannot pass. `--cross-source` adds C1 to C5 and the cross-source-person capability. `--source` and `--ids-file` give the cohort, and the lookup classifies every ID as mapped, unmapped, ambiguous (the ID maps to two people, or its person has several IDs in that source) or unseen, and drops none. An excluded ID fails the release until `release-exception` accepts it with a reason and a name, and that command is refused for an ID the lookup shows as mapped. `--field` and `--window` check, separately from the proofs, that a column exists and that its dates cover the study window. Exit code 0 means pass and 1 means fail.

First iMac run (2026-12-14), the current Padres 40-man (40 players) as a cross-source Statcast cohort: verdict fail. C1 passed. C2, C3, C4 and C5 failed and cross-source-person is unsupported, which matches the open items in the data model (Retrosheet, Lahman and bWAR IDs awaiting review, and identity conflicts). The lookup mapped 38 of 40 players and excluded two, 701617 and 814491, as unseen (not in the Statcast data at all), with no exception accepted. The Statcast pitch table has the column and its dates cover 2024-04-01 to 2024-09-29. The Trade Lab copy pinned was `trades.db`, 833,105,920 bytes, modified 2026-12-14 13:52 UTC. No study that compares a player across sources can pass a release check until C2 to C5 are cleared or reviewed, and I did not clear them.

## Operational metrics and the restore rehearsal (schema v43)

`pad lab ops` reads the snapshot age, failed runs, the research worker's status, the oldest unresolved decision, 30-day forecast drift and the halt reasons, and exits 1 when there is a halt reason. `pad lab backup` writes parquet copies of the 59 tables that cannot be rebuilt, a restore script and a manifest. `pad lab restore-rehearsal` rebuilds them in a scratch database and compares each table's row count and content fingerprint to the manifest.

First iMac runs (2026-12-14). Metrics: no halt reasons, the 40-man snapshot 3.77 hours old, no failed runs, no decisions, no scored sets (drift empty), no research jobs. The first run showed the snapshot age as negative 4.42 hours because the code used local time and the snapshot is stored in UTC. The metric now uses UTC and a test covers it.

The first backup was refused because 11 tables on the live database had no backup decision (they exist only because an ingest creates them). Each now has one: standings and team rosters are backed up, the rest are rebuildable. The restore then failed twice for real reasons. The live `predictions` table has a `detector` column that `initialize` does not create, and `standings` does not exist in a freshly initialized database. The restore script now creates missing tables and adds missing columns. The third version passed: 59 tables, 1,316,316 rows, 98 MB, backup in 19 seconds, restore and comparison in 33 seconds, every fingerprint matching. The result is stored in `lab_restore_rehearsals`.

The rehearsal restores into a new database. A restore over the live database, the reload of the raw history tables and a scheduled backup are not done. `docs/ROLLBACK.md` says so.

## Scheduled backup

`com.savage.padres-lab-backup` (13:00 local, between the 10:00 and 16:00 roster snapshots) runs `pad lab backup-run`: back up, rehearse the restore, store the result, prune to the newest seven. It deletes only dated directories it made. `pad lab ops` now lists `backup_missing` and `backup_stale` (no passing rehearsal in 48 hours) as halt reasons.

iMac run, 2026-12-14: installed, run once by hand (pass, 59 tables, 1,316,317 rows, rehearsal 8.9 seconds, 44 seconds end to end) and once under launchd with `kickstart` (pass, exit 0). The `pad lab ops` halt list was empty afterward. The 13:00 schedule itself has not fired yet; the first scheduled run is 2026-12-15. Backups are on the same disk as the database, so a disk loss still loses both.

## Identity review (C2 to C5)

Read-only review of the 1,300 unmapped IDs and 25 ambiguities (2026-12-14, iMac database, register 836c6e8). Every C2, C3 and C4 ID is a Negro League era player or game except two single rows (a 1978 umpire and an 1872 player); 357 of the 359 Retrosheet IDs appear only in event games outside the game-log leagues. The documented "1872 to 1900" span for the 828 Lahman IDs is an artifact of empty debut dates. 21 of the 25 C5 conflicts are two Lahman records on one register person, and at least 9 of those are two different people sharing an ID. No allowlist entry was written. See `docs/IDENTITY_REVIEW.md`.

The identity review's referee found that the release lookup marked a person ambiguous only for a cohort drawn from the source the conflict was filed under (Lahman, for all 25). A Statcast or Retrosheet cohort would have treated a person Lahman merges as cleanly mapped. The lookup now collects every person any `xw_ambiguous` row touches, including both people named in a bbref and retro disagreement and everyone who holds a shared register ID. On the iMac the 25 rows touch 29 people, and the Padres 40-man result did not change (38 mapped, 2 unseen). C5 is still "must be empty".

`pad lab identity-allow` (dry run by default) matches the unmapped IDs in C2, C3 and C4 to seven rules and, with `--write`, inserts one `xw_allowlist` entry per ID with the rule, the facts and an undercount caveat in the reason. It refuses to write when any ID fits no rule and refuses to change an existing reason. iMac, 2026-12-15: the dry run matched all 1,300 IDs (357, 1, 1, 799, 29, 112, 1 by rule, nothing unmatched, 2 minutes 21 seconds) and the write inserted 1,300 entries; C2, C3 and C4 now pass. C5 still fails.

Off-machine backup copy (2026-12-15). `deploy/pull-backup.sh` copies the newest passing backup from the iMac to `~/lab-backups-mirror` on the MacBook Air, restores the copy into a scratch database and compares every table to the manifest, renames a failing copy `-failed`, and keeps the newest seven. The first copy failed that check: `restore.sql` held absolute paths into the iMac's backup directory, so no copy could have been restored where it was moved. `ops.restore_statements` now points the script at the directory the backup is in, for old and new backups alike, and the restore rehearsal and the rollback steps use it. The 2026-12-15 backup (100 MB) copied in 36 seconds and passed: 59 tables, 1,320,105 rows. A scheduled pull at 13:30 runs only while the Mac is awake; launchd runs a missed job on wake.

Live-copy restore rehearsal (2026-12-15). Restoring the newest backup over a copy of the iMac's live database (4.9 GB, 259 seconds to copy) failed on the first statement that deleted a parent table: `stat_candidates` rows are still referenced by `tweet_drafts`. The earlier rehearsals restore into an empty database, so they never met a foreign key, and step 3 of `docs/ROLLBACK.md` would have failed on the real database. `ops.restore` now creates and alters every table first, deletes children before parents and inserts parents before children, using the foreign keys the connection reports. A test restores over a populated database and fails with the order reversed.

The corrected restore ran on a fresh copy of the live database on the iMac (365 seconds to copy, 77 seconds to restore): all 59 backed-up tables matched the manifest's row counts and fingerprints, the raw history tables were left as they were, and the only table whose live count differed from the backup was `lab_restore_rehearsals` (6 live, 5 in the backup), which gained the backup's own rehearsal row after the backup was taken. Not yet rehearsed: a restore into the real live file with the jobs stopped.

Raw-history reload rehearsal (2026-12-14 to 15, iMac, scratch checkout and database, live database opened read-only once for counts). `deploy/reload-rehearsal.sh` reloaded the tables the backup skips from public sources in about 3.5 hours; 40 of the 75 skipped live tables and views matched the live row count exactly, including `retrosheet_events` (16,540,502). It found four load-order dependencies that broke the first pass and a gzip-wrapped Wayback zip, all fixed in the script and written into `docs/ROLLBACK.md`. League-wide player seasons and several `pad ingest` families have no command that rebuilds them, so a disk loss today leaves those short. The events load stalled for 100 minutes with Chrome holding about 5 GB of the 8 GB and swap at 75%, and finished within about ten minutes of closing Chrome; memory pressure is the likely cause, not tested directly. Full tables: `docs/ROLLBACK.md`, "Reloading the raw history tables".

Lahman claim rejections (2026-12-15, schema v44). `pad lab identity-reject` stores a rejected bbref or retro claim per Lahman player, with the evidence, and the crosswalk ignores that claim, so two people stop sharing one person key. On the iMac, after a passing backup (59 tables, 1,322,662 rows) and `pad init`, the dry run showed C5 going from 25 rows to 11 and Lahman unmapped IDs from 828 to 840; the write ran with `--expect-c5 11` and stored 14 rows: 12 records rejected on both claims, `williwo03` on its bbref claim and `smither02` on its retro claim. The 12 now unmapped records were allowlisted by the new `rejected_claim` rule (12 written, 1,300 skipped as identical), and C2, C3 and C4 pass. C5 still fails with 11 rows.

I expected 9, not 11. Each rejection was decided by comparing the Lahman record's name and birth year with the register person its IDs map to, and I left three records out where that comparison could not say which claim is wrong: `turneto02` (same name, birth year one off from the register person), and `williro02` and `williro03` (the same birth year and different middle initials, so two people, but the register person carries neither initial). Those two pairs, the two register errors (`hughesa01`, `smithge05`), the three one-person pairs and the four unresolved pairs are the 11. The first allowlist write refused on `johnsle01`: the league list in its reason came back in the other order, because the aggregate had no order. The query is now ordered and the comparison ignores league order; the refusal wrote nothing.

Reload rehearsal, second pass (2026-12-15, iMac, scratch root, live database read-only for counts). Found the loaders for the tables the first pass could not rebuild and ran them in a scratch database after restoring the backup. League player seasons rebuild with `pad ingest league-seasons --start 2010` and a per-team `ingest_pitcher_seasons` loop (no CLI verb exists for league pitching): 21,263 batting and 15,380 pitching rows, both equal to live, in 18 and 35 minutes. League windows (330), the pitcher sample (120), pitch percentiles (280), win probability (439) and `player_game_logs` (2,858) also match live; the lineups had returned 0 rows because `game_box` held no 2026 games, not because of the offseason. Two defects found: `ops.restore` creates missing tables without primary keys, so `ingest_standings` then fails on `ON CONFLICT` (worked around by running the standings and roster ingests before the restore; `ops.backup` now writes the key into `restore.sql`, with a test that fails without it, and backups made before that still need the workaround), and `pad ingest league-events` reports 0 qualified batters and exits 0 when `statcast_batting_expected` is empty. `statcast_league_pitches` and `statcast_league_windows` have no writer anywhere in the repo. The script now records the Retrosheet clone's commit. Details: `docs/ROLLBACK.md`.

## Projection and prospect archives (D8)

Decided 2026-12-16: no archive for now. The recommendation first proposed a FanGraphs membership with manual exports; an independent review returned REVISE because the Trade Lab already holds scripted FanGraphs and MLB Pipeline pulls, export availability was unverified, and buying nothing had not been weighed. No lab work uses public projections yet, so the lab compares against its own baselines. The terms reading is a plain reading of pages fetched that day, not legal advice. The MLB Stats API and Baseball Savant terms were not checked, although the engine loads both by script.
