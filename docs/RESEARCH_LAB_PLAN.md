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

Rechecked against the code and schema on December 16, 2026. Section 6 rows marked built are not repeated here.

| Item | What exists | What is missing |
|---|---|---|
| Roster evidence | 30-club 40-man and active snapshots; transaction legs keep the effective date apart from the first-observed time | Injured-list and option codes are unchecked until they appear in season |
| Contracts, payroll, prospects, draft | Imported on the iMac by `pad lab import-trade-lab`, counts reconciled on 2026-12-15; consent entry and derivation (`lab_consent_*`, `pad lab consent-record`) | Consent defaults to unknown; only the derived ten-and-five and Padres page entries exist |
| Rights holder | `study/rights_holder.py`, `pad lab rights-holder` (built 2026-12-16) | Not yet run on the iMac; consent is separate and stays unknown |
| Plate appearances | Views, game and duplicate checks, count reconciliation; wOBA and xwOBA reconciliation added 2026-12-16 | The wOBA comparison has no iMac result or tolerance yet |
| Bullpen decision | Packet, simulator, four models and the pregame availability freeze | The first in-season freeze is the real test; the simulator stays exploratory |

## 3. Not built

| Item | Charter section | Waits on |
|---|---|---|
| Dated archives of prospect lists, projections and depth charts | Where to get the data | Out by decision (D8, 2026-12-16; section 4) |
| Depth chart, acquisition board, season and playoff simulator | The standing baseball operation | Those archives, and standings distributions validated on archived dates |
| Organizational research (what changes after joining San Diego) | The standing baseball operation | The depth chart and acquisition board |
| Daily research coordinator that calls a model | Daily work and memory | A superseding ADR (ADR-014, ADR-017) |
| Day-30 comparison | First month and editorial handoff | A month of real assignments and a same-day baseline to compare them with |

The editor memo has a template and a check: `pad lab memo-new PATH` and `pad lab memo-check PATH`. The check covers the seven charter fields, a lab ID, a reproduction step, a count with a date, causal wording without a stated design, and a 500-word limit. It does not verify numbers.

## 4. Out by decision

- **Model-calling agent roles** (research director, scouting, analysts, methodologist, coordinator): ADR-014 and ADR-017 keep the worker fake-only, so the $30 experiment and every role that calls a model stay out until a superseding ADR. Their deterministic parts (queue, intake, scorecards) are in section 6.
- **D8, projection, depth-chart and prospect archives (decided 2026-12-16):** no archive for now. Buy no membership and collect nothing new, by script or by hand. The terms pages read that day restrict FanGraphs access to its own interface and ban automated scripts on MLB.com, so the Trade Lab's FanGraphs and MLB Pipeline fetchers are not to be run; what they already stored stays private and unpublished. Since 2026-12-16 the Trade Lab's code refuses those fetches (savage-trade-evaluator 30fad6c); collecting by hand is barred only by this decision. Given up: dated 30-club prospect lists and projection snapshots, which cannot be recovered later, and the depth chart and acquisition board stay blocked. Revisit when a real question needs outside projections, and confirm each page has a member export before paying.
- **Handoff 7, roster strategy:** waits on budget, control and alternative-use data, plus a consent source that does not exist.

## 5. What the iMac holds

Each line carries the date it was checked. The charter says to treat each proof as unknown until it passes on the exact data used.

- **League Statcast** (December 14): `statcast_all_pitches` 8,723,645 rows, 2015 to 2026; `statcast_pitch_events` and `statcast_thrown_pitches` are views over it. The plate-appearance check passed all 12 seasons.
- **Retrosheet** (December 14): 16,540,502 events and 74,298 transactions. League schedule 2010 to 2026.
- **Transactions** (December 16): `mlb_transactions_league` 2010 to 2025, 206,017 rows, all 30 clubs every season; `transaction_legs` 812,240 rows imported December 14 and loaded daily since.
- **Rosters** (December 14): the first all-club capture stored 60 snapshots (30 clubs, two types); twice daily since.
- **Contracts, payroll, prospects, draft** (December 15): imported and reconciled; a weekly import is installed with its first run due December 20.
- **Lab records** (December 14 to 15): one question (`811dde64488d4688`) recorded; no live decision has been run through the machinery.
- **Waiting on a run:** the wOBA comparison, `pad lab rights-holder`, `pad lab provenance-backfill` and the revised absence counts, all built December 16.
- **Empty:** `statcast_league_windows` (December 14).

## 6. Plan, in order

Each line is a separate contract, then a build, then a run, in the pattern already used. Sizes are estimates for contract plus build plus tests, not counting an iMac run.

**Housekeeping (done 2026-12-16).** The usage-model, within, responsible, state, calibration-table and provenance run items are ticked. The calibration run failed.

**Data feeds**
1. **D1, all-club roster archive and a current league transaction feed (built, schema v33; scheduled on the iMac).** 30-club 40-man and active snapshots at 10:20 and 16:20, and a daily 05:30 transaction load with first-observed times; the first run found no gaps and no base misses. Injured-list and minors codes only arrive in season, so the injured-list and option parts are unchecked until then.
2. **D2, evidence provenance (built, schema v34).** One manifest per load, with source version, retrieval time, coverage-through, counts and checks. Applies to D1 and every feed after it. About half a day.
3. **D3, minor-league feed (built, schema v37; 2026 loaded and checked; 2021 to 2025 loaded and passing every check; 2019 and 2018 back to 2010 loaded on December 16–17, all ten pass the game-log check (2013 after `pad lab milb-fill` stored 78 lines the feed dropped), see docs/evaluation.md; 2020 has no minor-league season).** All organizations, hitting and pitching, daily lines, assignments, season-specific membership. About a day.
4. **D4, absence history (built, no new table).** Classify injured-list actions, build episodes, keep open spells open. About a day.
5. **D5, rights import.** Built and run on the iMac; counts reconciled against the source. Consent source built (schema v38): ten-and-five derived from service time, everything else needs a named source entered by hand.
6. **D6, plate-appearance table and nightly league append check (built, schema v35).** About a day.
7. **D7, pregame availability freeze for relievers (built, schema v36; first in-season freeze is the real test).** Needs D1 and D4. About half a day.
8. **D8, dated archives for projections, depth charts and prospect lists (no archive for now, decided 2026-12-16; section 4).**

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

1. Where consent facts come from. Without a source, row 7 stays blocked by design.

Settled 2026-12-15: the forecast question's primary metric (plate-appearance-weighted error), its 1.0 wOBA-point threshold, and the ADR-017 reopen rule (unchanged). See `docs/evaluation.md`.
