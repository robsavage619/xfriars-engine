# xFriars Research Lab

**Research charter · Revised December 13, 2026 · Proposed operating model**

If San Diego can make one move before the deadline, what should it be willing to give up, and when should it walk away?

The lab should be able to defend an answer on the morning of the decision, preserve the information it used and revisit the call after the season. It should do that even if we never write the article. A reader gets to see what we learned, where we disagree and what would change our minds.

Build a private baseball operations group inside padres-analytics. Its standing responsibility is a dated view of the Padres, every plausible alternative around the league and the questions that could change our rankings. Savage Trade Lab owns trade valuation. xFriars publishes reporting from selected investigations. Keep the first month private. The first credible evidence of an edge will take longer.

**Public benchmarks.** The [Mets' applied AI posting](https://blogs.fangraphs.com/instagraphs/job-posting-new-york-mets-applied-ai-engineer/) describes multi-step research agents, controlled data access, audit trails and approvals. The [Dodgers' research roles](https://blogs.fangraphs.com/instagraphs/job-posting-los-angeles-dodgers-multiple-openings/) connect maintained models to coaching and executive decisions. The [Tigers' analyst roles](https://blogs.fangraphs.com/instagraphs/job-posting-detroit-tigers-baseball-operations-analyst-roles/) connect projections to acquisitions, roster construction and tactics. These are public responsibilities. Internal architectures and performance remain unknown.

## The standing baseball operation

| Product | What it must answer | How it earns trust |
|---|---|---|
| Player forecasts for all 30 clubs | What skills, playing time and range of production can we reasonably project over 30 days, the rest of the season and the next season? | Separate opportunity from rate. Compare each horizon with simple regression, multiyear history and archived public projections where licensed. Score errors, interval coverage and calibration by role and experience. |
| San Diego depth chart | Where does the next PA or inning go if a player is added, lost or moved? | Allocate playing time once. Reconcile team totals, positions, handedness, bench cover, options, workload and replacement depth. Preserve the incumbent forecast for comparison. |
| Roster and season simulator | How does each feasible action change expected runs, wins, October chances and future commitments? | Use the same schedule and random draws for each alternative. Model correlated playing time, shared injuries or workload scenarios and opponent strength. Validate standings distributions and playoff probabilities on archived dates before quoting them. |
| Acquisition board | Which external player improves on the best internal answer enough to justify the cost? | Compare promote, redeploy, sign, trade and stand pat under the same constraints. Retain rejected candidates, the opposing club's best alternative and price ranges that reverse the choice. |
| Organizational research | Which players change after joining San Diego, how, and under which conditions? | Separate selection, deployment, park, aging and opportunity from development. Track departures, comparable movers and stayers, pre-trends and placebo dates. Withhold causal credit when alternatives remain plausible. |
| Decision record | What did we recommend, what did the club do, and where did our reasoning fail? | Freeze predictions and alternatives before outcomes. Grade observable components. Unchosen outcomes remain estimates. Never treat the club's actual move as ground truth. |

**First full decision.** Would San Diego gain more from acquiring a reliever or changing who gets the next high-leverage inning? Start with the next series and extend to the remaining schedule. Compare the current bullpen, a role swap, an internal call-up and an external arm. Account for consecutive days worked, inherited runners, opponents, the innings vacated by a promotion and the pitcher pushed off the roster. If a reliever moves from the seventh to the ninth, someone still has to pitch the seventh.

Price the next-best use of the same resources. Put the reliever up against a bat, rotation depth and saving the money and prospects for a later deadline. Vary the budget, prospect cost and contention outlook. State the price or roster condition where the preferred move changes. A fair deal can still be the wrong use of San Diego's last available dollar.

Freeze the alternatives before simulating. Report the range of runs prevented over standing pat, downside under heavy use, the price at which the internal option wins and the assumptions most likely to reverse the answer. Test the forecast of who was available separately from performance conditional on pitching. A player's absence from a game cannot establish that he was unavailable. Without credible acquisition terms, issue a role recommendation or a scouting question and keep the external player on watch.

## How the agents work together

Run persistent assignments with separate evidence and permissions. Start each day from changes to the baseball world and unresolved research. Use a deterministic queue to resume work. A model call must have a question and a stopping condition.

| Assignment | Work returned | Independence |
|---|---|---|
| Research director | Rank open decisions by deadline, plausible impact, chance that more evidence changes the choice and cost. Protect time for long investigations. | Cannot change scoring rules after seeing results. |
| Pro scouting and player development | Search all clubs for comparable players, propose mechanisms and specify the pitches, games or video a scout should review. | File an initial assessment before seeing the asking price or the roster group's preference. |
| Quantitative researcher | Submit a testable design, alternative explanations, baseline and minimum useful effect. Propose a new feature or model when an existing template cannot answer the question. | Experimental code runs on an isolated development snapshot with resource limits. No production writes, secrets, network or sealed outcomes. Reviewed changes alone enter the engine. |
| Roster analyst and opposing club analyst | Independently recommend an action for each club, including no deal. Reconcile feasible packages only after both valuations are frozen. | Each sees its own alternatives and the same dated facts. Unknown willingness stays unknown. |
| Independent methodologist | Try to break the result using leakage checks, alternative cohorts, placebo tests and a stronger baseline. Return approve, revise or reject with reasons. | Blind to the author's argument and desired answer. A separate scoring process controls held-out data. |
| Editor | Select a reporting question, outstanding interviews, source checks and a suitable explanation. | Cannot promote an exploratory finding to a confirmed edge. |

Use inexpensive models for bounded search and extraction. Give competing analysts separate contexts. Multiple instances of one model can share the same blind spots. Independent computations and future results settle disagreements. Keep source evidence, dissent and signed-off conclusions distinct. If the verdict hinges on a missing fact, name that fact and defer the call.

**Daily** refresh the board, mark changed assumptions, grade due calls and commission the most useful next test. **Weekly** challenge one standing belief, review unexpected misses and decide whether to continue, retire or replicate each major project. **Monthly** compare each production model with challengers on the same observations. **At each roster deadline** freeze an independent recommendation before the club acts. **After each season** publish a candid scorecard of resolved predictions, outstanding uncertainties and corrections.

## A real scouting exercise

Could we use expected offense to spend scarce scouting time better? The [replay query](shortlist-replay.sql) picks hitters with below-average wOBA and at least 300 PA, then asks how many reached 300 PA and beat the following season's average. Missing next seasons count as misses. Each method gets the same number of slots. Results are successful selections, including repeat players across years.

| Annual slots | Total slots | Actual wOBA | Expected wOBA | Up to three years of results | Most PA |
|---|---:|---:|---:|---:|---:|
| 5 | 40 | 11 | 20 | 19 | 20 |
| 10 | 80 | 29 | 39 | 31 | 33 |
| 20 | 160 | 57 | 65 | 66 | 60 |

The expected and actual ten-player lists shared 18 of 80 slots. The expected list had 63 selections reach 300 PA the next season, compared with 58 on the actual list. Before prospective scoring, distinguish a verified short season from an incomplete feed. Block the affected comparison when coverage cannot be established. The ten-player screen produced six more successes than sorting by playing time. At five it tied that shortcut. At twenty the multiyear screen edged it out. **Keep this as a research lead.** Separate whether the screen finds better hitters from whether it finds players who keep jobs. Test a combined history and playing-time model before asking for scouting resources.

The local December 10 Statcast aggregate snapshot supplies the data. Selection seasons 2015–18 and 2021–24, with outcomes through 2025. League averages use PA weights among hitters with at least 50 PA. The two single-year forecasts use a 220-PA prior. The history screen weights league-relative results 3/2/1 with the same prior in current-year units. Earlier years have shorter histories, and 2020 can enter as history. Ties break by player ID. These are exploratory comparisons on revised data, with eight annual cohorts, overlapping lists and multiple list sizes. There is no claim of a stable advantage, market availability or surplus value. Keep future evaluation independent.

## What changes after reading the data model

The [v25 design](DATA_MODEL.md) and the laptop describe different inventories. The smaller per-player tables on the laptop are a poor guide to league coverage. The design records 8,565,721 league Statcast rows on the iMac. That is a count of events including automatic calls. The iMac's current checks still need to be verified. Code and fixtures establish what the engine can test.

| Question | Reuse | Condition for use |
|---|---|---|
| What happened on each pitch? | League Statcast, 2015–26. Use statcast_thrown_pitches for pitch rates and statcast_pitch_events to reconstruct plate appearances. | Restrict to regular season for this pilot. Persist C8 by load and season. Start in 2016 because the design permits a 2015 tolerance. |
| Did a swing change? | Bat tracking and batting stance | Require C12 and a complete 2024 or later baseline for change. Report tracked swing coverage for each player. |
| How unusual was a game decision? | Matched Retrosheet events from 1908 through 2014, then Statcast. Games and team records follow section 4 of the model. | Require complete seasons, C11 and C15. Review every unmatched game from a game-log league even if C15 passes. A recognized home league alone cannot explain a failed match. Preserve game-log league scope and withheld team results. Never infer a counterfactual from a box score alone. |
| How did the Padres use a player? | MLB player seasons for San Diego from 1969, other clubs from 2010. Current schedule and box data. | Attribute activity to the club at the event. A rostered pitcher's season can include other clubs. |
| Who changed clubs? | Retrosheet transactions through 2009, league MLB transactions for 2010–25, Trade Lab for current context | Verify all 30 clubs by season for the MLB feed from 2010 onward. Reconcile both sides before counting a deal. The Padres feed alone cannot establish ownership across MLB. |

The December 12 notes in [the model](DATA_MODEL.md#open-items) supersede parts of its opening status. Step 4 reports C1 passed, 359 Retrosheet, 828 Lahman and 113 bWAR IDs needing review, plus identity conflicts. The checkout already has step 6 checks. Treat each named proof as unknown until it passes on the exact data used. A single-source study can proceed without unrelated historical joins.

**Release check for each study.** Run `pad coverage --checks` on the same pinned inputs as the study. Record individual statuses, including attached Trade Lab versions. The [coverage contract](../src/padres_analytics/storage/coverage.py) permits callers to omit checks. Require explicit passes for the study’s sources and verify the actual cohort, dates and fields separately. For cross-source player comparisons require CROSS_SOURCE_PERSON, C1–C5 and a per-person check against xw_unmapped and xw_ambiguous. Wire this lookup before accepting exceptions. Preserve excluded records and counts. A failed join cannot silently shrink the comparison group.

## What to collect, in order

| Priority and owner | Data product and cadence | Acceptance test |
|---|---|---|
| First, engine | For every load record source version, retrieval time, coverage through date, row counts, missing fields, checks and corrections. Preserve prior versions. | Reproduce an old report after a correction. Missing, stale, failed or unrun required checks block only dependent work. |
| First, engine | Derive one row per completed plate appearance from league events. Store game, at-bat, batter, pitcher, sides, final result, official denominator and the known-at date. Build daily hitter totals. | Check unique endings, automatic calls, incomplete appearances, walks, hit batters, sacrifices and missing estimates. Reconcile PA, wOBA and xwOBA to season totals within documented rounding. Block an unsupported estimate. |
| First, engine | Verify the in-progress league append against finalized games daily in season. Revisit corrections and make repeated loads safe. Preserve the tracked player feeds during migration. | Require C8 against official totals through the same date and game coverage by team. C9 must pass on matching populations before retiring tracked feeds. A missing game cannot be offset by a duplicate. |
| Start saving now, Trade Lab and engine | Extend the league transaction series from 2026 using existing feeds. Archive daily complete 40-man, active roster, injured list, option assignments and moves for every club. Keep both effective time and first observed time. | Missing clubs stay missing. Resolve a player to one rights holder or an explicit unsigned, disputed or unknown state. Replay a midseason trade and an option without assigning two owners. |
| Before bullpen replay, engine | For every reliever and game, freeze pregame availability as confirmed available, confirmed unavailable or unknown with the dated source, observation time and prior workload. Record warm-ups only when observed. | Grade availability only against independently verified statuses. Publish the verified fraction by club and role. Vary the unknowns and withhold a preferred move if it depends on guessing them. |
| Before trade recommendations, Trade Lab | Version player contracts, guaranteed cash by year, tax obligations, retained salary, bonuses, options, buyouts, service, arbitration, control and consent restrictions. Snapshot projections, playing time, depth and prospect evaluations when released. | Verify material terms against dated sources for each named player. Mark estimates and unknowns explicitly. Compare both sides with the commitments and alternatives each had that day. |
| When a study needs it | Add affiliate assignments, level, age, park and league context for development. For tactics add pregame availability, prior workload, defensive alignment and park conditions where observable. | Demonstrate sufficient comparable cases and missingness by club and season. Do not infer private medical findings, bullpen readiness or coaching intent. |

Reuse dated information from Savage Trade Lab through a narrow read-only export. Keep private material out of the public site and current data out of its sealed historical lab. Store source, allowed use and credit with each extract. A present-day download of a past season supports retrospective exploration. Only an archived vintage can establish what was available then.

## Forecast validation before roster simulation

**Question.** Given the same playing time and regression toward average, does expected production improve forecasts of a hitter's next 30 days enough to change whom we investigate?

The earlier exploratory screen used 2015–25 season aggregates, excluding transitions involving 2020. Only 1,625 of 2,219 eligible player-seasons reached 300 PA again. Among those returners the expected-stat forecast reduced mean absolute error by 0.62 wOBA points with the engine's 220-PA prior. The approximate player-clustered 95% interval ran from −0.01 to 1.24 points. It improved four of eight season pairs. This result says little about playing time, price or next month's performance.

1. **Rehearse in winter.** Replay consecutive, nonoverlapping 30-day windows on completed regular seasons with full coverage. Set common league-wide cutoff dates 30 days apart before inspecting outcomes. Require 30 calendar days remaining in the regular season. Freeze the cohort of hitters with at least 100 season PA on each cutoff. Include all clubs. Never filter on future PA. Label every examined window exploratory.
2. **Freeze two forecasts.** Use season-to-date actual wOBA and xwOBA, each weighted by PA divided by PA plus 220, with remaining weight on its own league mean computed at the cutoff using hitters with at least 50 PA. Match the [existing detector](../src/padres_analytics/detect/angles.py). Also compare a simple league-mean forecast. Keep the same players and dates across forecasts.
3. **Score future events only.** For each player-window compute wOBA on new PA in days 1–30. Compare paired absolute errors for positive denominators. Give each scored player-window equal weight. Report zero and missing opportunities separately, PA distribution, attrition by forecast group and a sensitivity check weighted by future opportunities. Never assign zero offensive quality to a player who didn't play.
4. **Decide before confirmation.** Freeze the cohort rule, metric, useful improvement threshold, uncertainty method, number of windows and test family before observing new outcomes. Derive the threshold from how much improvement would change a shortlist at a fixed scouting capacity. Estimate detectable effects from rehearsal. If too few observations exist, accumulate more windows. Report player dependence and shared calendar shocks, year-by-year reversals and the simple baseline.
5. **Confirm once.** Register one primary comparison on untouched future windows, with a fixed end date and no early winner. An independent reviewer gets the design and evidence without the investigator's argument. Require improvement over both baselines and an interval clearing the practical threshold before preferring the forecast. That result establishes forecast accuracy only. Before changing the scouting list, run a separate registered test. Freeze the number of openings, eligible targets, predicted rankings and tie rules. Compare total offensive runs above the same fixed replacement baseline delivered over 30 days by each equal-sized list, including zero contribution for no appearances. Count shared selections on both lists. Treat splits discovered afterward as new questions. A December pilot tests the process. Prospective baseball results wait for games.

Do not reuse the [current grading rule](../src/padres_analytics/predict.py) for this experiment. It reads cumulative season numbers when the grader runs and measures direction. A late rerun must grade the same frozen 30 days. Test that adding later rows leaves forecasts and outcomes unchanged. Exclude future-derived columns such as batter_days_until_next_game and pitcher_days_until_next_game from every model input.

## Daily work and memory

After a successful sync, the engine freezes a small evidence packet. A separate low-cost coordinator reads relevant prior findings, vetted baseball literature, changes since yesterday, open questions and the available study templates. It submits structured proposals to the engine's single writer. Studio remains model-free. The existing [daily briefing](../src/padres_analytics/daily.py) can continue if research fails. Surface that failure separately.

- Rotate among pitching, offense, development, tactics, roster construction and wider baseball research. Each day revisit a prior prediction or unresolved question first. Rank new work by likely decision impact, uncertainty, timeliness, evidence quality and cost.
- During the pilot, fund up to three short proposals and one deeper investigation per day. Continue all previously registered deterministic work on schedule. A quiet day is valid. Reopen a prior rejection only when new evidence, a better design or a scheduled review changes the question.
- Use the [hypothesis queue](../src/padres_analytics/detect/hypothesis/store.py) for discovery. For longitudinal studies use reviewed, parameterized calculations over approved views. No agent receives arbitrary database access, publishing rights or access to confirmation outcomes. Treat retrieved material as evidence only.
- Extend [study dossiers](../src/padres_analytics/study/dossier.py) with a stable question ID, prior belief, competing explanation, decision, cohort, as-of date, evidence IDs, code revision, forecast, outcome, uncertainty, verdict, lesson, owner and revisit trigger. Append revisions and link superseded beliefs. Search by player, club and mechanism. Every closed investigation must leave a lesson.
- Keep discovery separate from confirmation. [Scanner defaults](../src/padres_analytics/detect/registry.py) make multiple-testing controls advisory. A rare result earns investigation. Reserve confirmatory tests before scoring, log failures and reruns, correct for multiple comparisons within a declared family and prevent repeat looks. Keep research quality separate from engagement.
- Use the cheaper model for extraction, synthesis and question selection. Python and SQL own every number. Buy an independent stronger review only for material findings. Use $30 as an initial 30-day model-cost experiment including retries and reviews. Record what goes unexamined. Set the ongoing budget from measured incremental value and review burden. Reserve maximum call cost before dispatch, stop paid calls when the remaining balance is insufficient and keep deterministic checks running.

## The record behind every recommendation

Keep one immutable decision ID across the roster board, dossier, scorecard and any published article. Each update points to its predecessor. A decision must be reproducible from the following records.

| Record | Minimum evidence |
|---|---|
| Decision at cutoff | Owner, question, action deadline, resource constraints, feasible alternatives, status quo, excluded candidates with reasons and evidence available by that time |
| Forecast for each alternative | Source snapshot IDs, code and model versions, random seed, assumptions, projected roles, distribution of outcomes, binding constraints and sensitivity to unknowns |
| Challenge and verdict | Independent assessment, material disagreement, disconfirming observation, recommendation or abstention, maximum price, expiration and trigger for reconsideration |
| Resolution | Frozen scoring rule, due date, outcome coverage, observed results, comparison with baselines, error diagnosis and next test |

Store the calculation artifacts once. Agents receive only the evidence relevant to their assignment. Invalidate affected recommendations on a new transaction, correction, role change or expired source. Recompute from the new snapshot and preserve the original call. If two runs consume the same inputs, keep one decision record and do not spend a second confirmation test.

## How the system proves its value

Maintain three separate scorecards. Good prose cannot compensate for a losing model.

1. **Baseball.** Archive all eligible candidates and rejected picks. Compare the same dates, opportunities and constraints across methods. Score forecast accuracy, probability calibration, coverage of uncertainty intervals, shortlist yield and realized contribution where observable. For simulated alternatives report sensitivity to assumptions separately. Benchmark each model against the best available simple rule and existing production forecast.
2. **Agent contribution.** Replay the same input packets through the current engine alone, the engine with one inexpensive researcher and the full proposed team. Blind reviewers to origin. Record novel reproducible findings, errors introduced, errors caught, decisions changed, elapsed time and total cost per accepted investigation. Include model, compute, data and human review. Retire any role whose extra work does not improve outcomes.
3. **Journalism.** Record independently assignable questions, original reporting generated, corrections and reader understanding. Engagement can guide presentation. It never sets player evaluations.

For each production change, freeze the incumbent, candidate version, input snapshot, prediction horizon, minimum useful improvement, allowed degradation in important subgroups and rollback rule. Rehearse on rolling historical dates, then run both forecasts prospectively without changing the live recommendation. Promote only after independent replication and an editor-approved decision review. If an input changes meaning, coverage breaks or calibration breaches its registered limit, revert to the last valid baseline or abstain. Archive the miss and open a follow-up.

## When a trade idea earns a recommendation

A local Trade Lab snapshot contained 1,632 2026 40-man rows for 1,491 players. Of those players, 136 appeared under multiple clubs. Roster ingests spanned May 21–November 12. Projections reached November 12 and 2027 payroll reached December 8. A season lookup cannot prove current ownership.

1. Specify San Diego's problem, the internal replacement and the best cheaper alternative. Estimate actual plate appearances or innings gained after displacement.
2. Reconcile transaction legs by deal, club, player and direction, including cash and unresolved consideration. Match each player through a unique verified ID and club-season. Check roster and transaction identities explicitly. Statcast C1 does not cover them.
3. Verify both clubs' current assignments, role openings, eligibility, roster spots, salary and tax impacts, years of control and material clauses. Refresh moves and roster evidence through the decision before publication. Leave unresolved cases on a dated watchlist.
4. Show the Trade Lab value distribution and downside for each side. Keep fit as a separately argued scenario given the Savage Trade Lab evaluation, which found no measurable forecast gain from club context. Compare with relevant deals known at the time. Explain why the other club might prefer keeping the player. Give a maximum price and what would change the recommendation.
5. Label a hypothetical proposal as such. Only sourced reporting can establish availability, interest or negotiations. Grade forecast quality separately from whether a deal happened.

## How one finding becomes a Padres story

Suppose the rebound forecast works for the league but repeatedly misses on one hitter profile. The offense researcher checks whether the misses persist after accounting for speed, handedness and park. The development researcher asks whether the Padres have changed those traits in comparable acquisitions, including players who lost playing time. The roster researcher compares an internal option with outside candidates at realistic costs. The editor can pursue “Who keeps fooling the rebound forecasts?” even if no transaction makes sense. A result that vanishes in another season goes back into the dossier with the failed explanation.

## First month and editorial handoff

| Period | Deliverable | Stop condition |
|---|---|---|
| Week 1 | Save dated snapshots. Run relevant proofs on the iMac and record source versions. | A missing proof blocks the affected study. Log the cause and keep independent work moving. |
| Week 2 | Reconstruct PA, replay the first experiment and test corrections, missing games and future leakage. | If event totals disagree, restrict work to season-level exploration. |
| Week 3 | Run private daily research alongside the existing briefing. Reserve one slot per system per date. Hide origin, randomize order and record assignment decisions, empty slots and overlaps. Credit a shared lead to both, with no novelty credit. | If a reader cannot reproduce the claim or identify a decision, return it for revision. |
| Week 4 | Review lessons, register a future test if adequately powered and rehearse one two-club case. | No automatic launch. Report data gaps, cost, unsupported claims, repeat ideas and time saved or spent. |

The editor sees a one-page memo with the fan's question, what changed, the strongest contrary evidence, who benefits, the denominator and dates, what to ask a reporter, and the next check. Promote descriptive findings with their limits. Reserve causal language for a design that addresses selection and alternatives. A coach's arrival followed by improved performance is a lead.

At day 30 compare assignments per scheduled slot, distinct new assignments, reproducibility, cost per assigned lead and review minutes against the same-day baseline. Report counts and uncertainty, including zero assignments. Use month one to judge operational readiness. Keep future baseball outcomes marked pending. Keep human approval, number verification and publication review intact.


## Deployment by evidence

- **First month, winter.** Deliver reproducible player forecasts, a dated all-club board with explicit gaps, a live research backlog and one retrospective bullpen decision. Record where the historical data cannot reconstruct a choice.
- **Before the next regular season.** Freeze the projection baselines, roster constraints and first scouting comparison. Demonstrate that the same decision date produces identical candidates and that a future transaction cannot alter an earlier recommendation. Stress-test injuries, doubleheaders and missing feeds.
- **During the season.** Run the bullpen and scouting decisions privately, grade new outcomes on schedule and publish only independently verified descriptive reporting. Extend to trades after both clubs' evidence passes. Withhold any unsupported October probability or claim of a bargaining edge.
- **After enough independent decisions mature.** Review the prespecified scorecards and publish the failures alongside successes. Expand into additional departments only where the method improves real decisions or creates defensible new knowledge. A full season can still be too small for a trade strategy verdict.
