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
| Transactions | iMac `mlb_transactions_league` holds 206,017 rows for 30 clubs (a closed backfill, 2010 to 2025 by the coverage definition). The daily sync adds the Padres only (`mlb_transactions`, 585 rows) | Keeping the league table current after 2025, both sides of every deal reconciled, a first-observed time (the table has `ingested_at` only) |
| Minor leagues | `ingest_milb`: Padres affiliates, hitting, one season snapshot that is replaced | Pitching, daily game lines, assignment dates, all 30 organizations, season-specific club and level membership |
| Roster evidence | Padres 40-man only | All clubs; active roster, injured list and option assignments; effective time kept separate from first-observed time |
| Contracts, payroll, prospects, draft | Imported on the iMac by `pad lab import-trade-lab`: `contract_years` 162,270, `team_payroll` 480, `prospect_evaluations` 498, `draft_signings` 46,875. Counts reconciled against the Trade Lab source on 2026-12-15 (see evaluation.md) | Consent defaults to unknown; only the derived ten-and-five and Padres page entries exist |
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

Two read-only inventories ran on the iMac on December 14. Findings: league Statcast is loaded (`statcast_all_pitches` 8,723,645 rows; `statcast_pitch_events` and `statcast_thrown_pitches` views over it), `mlb_transactions_league` has 30 clubs and 206,017 rows, Retrosheet events 16,540,502 and transactions 74,298, the league schedule runs 2010 to 2026, and only 3 roster snapshots exist, all Padres. `milb_batting` has 115 rows, all 2026. `research_jobs`, `lab_events` and `evidence_manifest` are empty: the lab machinery has not yet been used on a live decision. `statcast_league_windows` is empty. The first audit wrongly listed league transactions as not wired. Verified on 2026-12-16: `mlb_transactions_league` runs 2010-01-01 to 2025-12-31 with all 30 clubs every season (see `docs/evaluation.md`). The rights import counts were reconciled on 2026-12-15. The charter says to treat each proof as unknown until it passes on the exact data used.

## 6. Plan, in order

Each line is a separate contract, then a build, then a run, in the pattern already used. Sizes are estimates for contract plus build plus tests, not counting an iMac run.

**Housekeeping (done 2026-12-16).** The usage-model, within, responsible, state, calibration-table and provenance run items are ticked. The calibration run failed.

**Data feeds**
1. **D1, all-club roster archive and a current league transaction feed (built, schema v33; scheduled on the iMac).** 30-club 40-man and active snapshots at 10:20 and 16:20, and a daily 05:30 transaction load with first-observed times; the first run found no gaps and no base misses. Injured-list and minors codes only arrive in season, so the injured-list and option parts are unchecked until then.
2. **D2, evidence provenance (built, schema v34).** One manifest per load, with source version, retrieval time, coverage-through, counts and checks. Applies to D1 and every feed after it. About half a day.
3. **D3, minor-league feed (built, schema v37; 2026 loaded and checked, earlier seasons not yet loaded).** All organizations, hitting and pitching, daily lines, assignments, season-specific membership. About a day.
4. **D4, absence history (built, no new table).** Classify injured-list actions, build episodes, keep open spells open. About a day.
5. **D5, rights import.** Built and run on the iMac; counts reconciled against the source. Consent source built (schema v38): ten-and-five derived from service time, everything else needs a named source entered by hand.
6. **D6, plate-appearance table and nightly league append check (built, schema v35).** About a day.
7. **D7, pregame availability freeze for relievers (built, schema v36; first in-season freeze is the real test).** Needs D1 and D4. About half a day.
8. **D8, dated archives for projections, depth charts and prospect lists.** Needs your decision on permitted use before any automation.

**Research machinery (no new data)**
9. **R1, 30-day forecast rehearsal (built; exploratory report recorded in evaluation.md).** Runs on data already loaded. About a day, plus an iMac run.
10. **R2, question intake, dossier fields and the scheduling queue (built, schema v39).** Questions get a stable ID from six fields, revisions append, and the queue orders work by the charter's rule.
11. **R3, decision record with one immutable ID (built, schema v40).** Four validated sections, append-only revisions, invalidation that keeps the original call.
12. **R4, the three scorecards and the production-change protocol (built, schema v41).** Paired baseball scoring, agent and journalism counts, and a frozen change that can only be held, reverted or marked eligible.
13. **R5, per-study release check and the person-level identity lookup (built, schema v42).** Explicit passes, a per-person lookup that drops no one, and exceptions only after the lookup shows the ID.
14. **R6, operational metrics and the restore rehearsal (built, schema v43).** Metrics, a table backup, a rehearsed restore and `docs/ROLLBACK.md`.

**After the feeds**
15. **Depth chart and acquisition board, then organizational research.** Needs D1, D3, D5 and D8.
16. **Season and playoff simulator.** Only after standings distributions validate on archived dates.
17. **Handoff 7.** Needs D1, D5, D8 and a consent source.

## 7. Decisions needed from Rob

1. Permitted use for FanGraphs, RosterResource and MLB Pipeline archives before D8.
2. Where consent facts come from. Without a source, row 7 stays blocked by design.

Settled 2026-12-15: the forecast question's primary metric (plate-appearance-weighted error), its 1.0 wOBA-point threshold, and the ADR-017 reopen rule (unchanged). See `docs/evaluation.md`.
