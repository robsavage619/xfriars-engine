# Research lab: what is built and what is left

**Audit of December 14, 2026 against [the charter](RESEARCH_LAB.md).** Built means code plus tests in the repo. Evidence comes from reading the source, the schema and the open task lists. The iMac database was not queried for this audit (the Terminal tab was unavailable); section 5 lists the one read-only inventory that closes that gap.

## 1. Built

| Charter item | Evidence |
|---|---|
| Handoff 1, offline replay | `study/replay.py`, `tests/test_decision_replay.py` |
| Handoff 2, evidence manifest and decision dependencies | `study/registry.py`, `tests/test_decision_registry.py`, schema tables `evidence_manifest`, `decision_dependencies` |
| Handoff 3, as-of bullpen packet | `study/bullpen.py`, `tests/test_bullpen_packet.py`, `verify` names the changed source field |
| Handoff 4, paired series simulator and calibration | `study/series.py`, `study/calibrate.py`, `study/calibration_table.py`; four usage models in `study/usage_model.py`. The calibration result did not meet the acceptance test, so the simulator stays exploratory |
| Handoff 5, research worker core | `research/`, tables `research_jobs`, `research_ledger`, `research_state`, `research_deliveries`; fake dispatcher only (ADR-017) |
| Handoff 6, independent review | `study/review.py`, tables `sealed_outcomes`, `scoring_attempts`, `tests/test_independent_review.py` |
| Padres 40-man snapshots, twice a day | `ingest/roster_snapshots.py`, launchd job on the iMac; the daily briefing flags a stale snapshot |
| League Statcast, Retrosheet play by play, game logs, Lahman, bWAR | iMac backfill with passing gates (per the backfill record) |
| Study dossiers, hypothesis queue, scan engine with alpha-investing | `study/dossier.py`, `detect/hypothesis/`, `detect/investing.py` |

## 2. Partly built

| Item | What exists | What is missing |
|---|---|---|
| Transactions | `ingest_transactions(team_id)` runs in the daily sync for the Padres only | The other 29 clubs, 2010 onward, per-club-season verification, both sides of every deal reconciled, a first-observed time |
| Minor leagues | `ingest_milb`: Padres affiliates, hitting, one season snapshot that is replaced | Pitching, daily game lines, assignment dates, all 30 organizations, season-specific club and level membership |
| Roster evidence | Padres 40-man only | All clubs; active roster, injured list and option assignments; effective time kept separate from first-observed time |
| Contracts, payroll, prospects, draft | Trade Lab holds them. `lab-rights-import` contract is committed (`ec45b55`), build in progress in the main session | The import itself, observation dates, the consent table |
| Dossiers | Study dossiers exist | Stable question ID, prior belief, competing explanation, decision, cohort, as-of date, evidence IDs, revisit trigger, lesson, superseded-belief links |
| Bullpen decision | Packet, simulator and four models | Pregame availability frozen as confirmed available, confirmed unavailable or unknown, with source and prior workload |

## 3. Not built

| Item | Charter section |
|---|---|
| Absence history (injury episodes, open spells, rehab, returns) | Where to get the data, first priority |
| Dated archives of prospect lists, projections and depth charts | Where to get the data, second priority |
| Plate-appearance derivation from league events and daily hitter totals; nightly league append verified against finalized games | What to collect, first |
| Evidence provenance on every load (source version, retrieval time, coverage-through, row counts, checks, corrections, prior versions kept) | What to collect, first |
| 30-day forecast rehearsal (cutoffs, two frozen forecasts, scoring on new plate appearances only, leak tests) | Forecast validation |
| Question intake identity and deterministic scheduling queue | How the lab decides what to learn |
| Decision record with one immutable ID across board, dossier, scorecard and article | The record behind every recommendation |
| Three scorecards: baseball, agent contribution, journalism | How the system proves its value |
| Production-change protocol (freeze incumbent and candidate, rolling rehearsal, prospective shadow run, rollback) | How the system proves its value |
| Depth chart, acquisition board, season and playoff simulator | The standing baseball operation |
| Organizational research (what changes after joining San Diego) | The standing baseball operation |
| Daily research coordinator beside the briefing; operational metrics (last complete snapshot, pending and failed work, oldest unresolved decision, drift, reserved versus settled cost) | Daily work and memory; operational ownership |
| Rollback and restore rehearsal before scheduled writes | Operational ownership |
| Per-study release check: `pad coverage --checks` on pinned inputs; the person-level `xw_unmapped` and `xw_ambiguous` lookup wired before exceptions | What changes after reading the data model |
| Editor memo template and the day-30 comparison | First month and editorial handoff |

## 4. Out by decision

- **Model-calling agent roles** (research director, scouting, analysts, methodologist, coordinator): ADR-014 and ADR-017 keep the worker fake-only, so the $30 experiment and every role that calls a model stay out until a superseding ADR. Their deterministic parts (queue, intake, scorecards) are in section 6.
- **Handoff 7, roster strategy:** waits on budget, control and alternative-use data, plus a consent source that does not exist.

## 5. Open verification

One read-only pass on the iMac closes the gap in this audit: row counts and date ranges for `mlb_transactions` (distinct clubs and rows per year), `milb_batting` by season, `player_game_logs`, `statcast_pitches`, `retrosheet_events`, `roster_snapshots` and `game_schedule`. The script is at `/private/tmp/claude-501/s/329277813681/scratchpad/inv.py`. Run it from the repo on the iMac with `uv run --frozen python inv.py`; the open takes 2 to 4 minutes. The charter itself says to treat each proof as unknown until it passes on the exact data used.

## 6. Plan, in order

Each line is a separate contract, then a build, then a run, in the pattern already used. Sizes are estimates for contract plus build plus tests, not counting an iMac run.

**Housekeeping, about an hour.** Tick the four stale `tasks.md` run items (usage-model, within, responsible, state) and record the calibration-table run, which failed.

**Data feeds**
1. **D1, all-club roster and transaction archive.** Extend snapshots to 30 clubs (40-man, active, injured list, options) and load league transactions from 2010 with effective and first-observed times. About a day.
2. **D2, evidence provenance.** One manifest per load, with source version, retrieval time, coverage-through, counts and checks. Applies to D1 and every feed after it. About half a day.
3. **D3, minor-league feed.** All organizations, hitting and pitching, daily lines, assignments, season-specific membership. About a day.
4. **D4, absence history.** Classify injured-list actions, build episodes, keep open spells open. About a day.
5. **D5, rights import (contract already drafted).** Contracts, payroll, prospects, draft, consent defaulting to unknown. Build is underway in the main session.
6. **D6, plate-appearance table and nightly league append check.** About a day.
7. **D7, pregame availability freeze for relievers.** Needs D1 and D4. About half a day.
8. **D8, dated archives for projections, depth charts and prospect lists.** Needs your decision on permitted use before any automation.

**Research machinery (no new data)**
9. **R1, 30-day forecast rehearsal.** Runs on data already loaded. About a day, plus an iMac run.
10. **R2, question intake, dossier fields and the scheduling queue.** About a day.
11. **R3, decision record with one immutable ID.** About half a day.
12. **R4, the three scorecards and the production-change protocol.** About a day.
13. **R5, per-study release check and the person-level identity lookup.** About half a day.
14. **R6, operational metrics and the restore rehearsal.** About half a day.

**After the feeds**
15. **Depth chart and acquisition board, then organizational research.** Needs D1, D3, D5 and D8.
16. **Season and playoff simulator.** Only after standings distributions validate on archived dates.
17. **Handoff 7.** Needs D1, D5, D8 and a consent source.

## 7. Decisions needed from Rob

1. Permitted use for FanGraphs, RosterResource and MLB Pipeline archives before D8.
2. Where consent facts come from. Without a source, row 7 stays blocked by design.
3. Whether the all-club snapshot job should join the existing launchd schedule on the iMac.
