# Build ledger: research and simulation lab

Resume point for any session. Plan: `xFriars-RESEARCH-AND-SIMULATION-BUILD.md` (Codex visualizations, 2026-12-13). Baseline `b1cf5c2`. Worktree branch `claude/research-sim-build-bfa07a`. Laptop only: no iMac, no `deploy/`, no scratch database. Not edited by this build: `docs/ROLLBACK.md`, `docs/IDENTITY_REVIEW.md`, `docs/evaluation.md`, `deploy/reload-rehearsal.sh`.

Next eligible: Wave C, 03 then 04 (04 needs a human reviewer) and S2 (independent of the database).

## Baseline (2026-12-14)

Full suite: 1545 passed, 22 failed, 9 skipped. All 22 failures launch Playwright/Chromium (`RenderError`), which the sandbox blocks. They predate this work. The three guard files (`test_release.py`, `test_scorecards.py`, `test_forecast_rehearsal.py`) pass.

## Wave A

| ID | Status | What changed | Tests and validation | Blockers and pending checks |
|---|---|---|---|---|
| 00 authority split | Blocked on editor | Nothing. The plan recommends option 2 in `docs/LEARNING_PATHS.md` (scorecards own deterministic forecasts, `lab.py` owns agent and memory exams). | None yet. | The maintainer must approve the option. Then add routing by frozen study type and a synthetic-disagreement test. Do not choose for them. |
| 01 forecast audit | Partly done | `study/forecast_rehearsal.py`: `_outcomes` also counts true plate appearances (`is_pa`). Each scored row keeps legacy `pa_out` (wOBA denominator units, so sealed v1 numbers are unchanged) and adds `true_pa_out`. `summarize` adds `denominator_weighted_diff_points` (same value as the legacy key) and `true_pa_weighted_diff_points`. New `detect/rate_change.py`: midpoint mix/within decomposition with an `unsupported` bucket. | `test_forecast_rehearsal.py`: strikeout plus sacrifice bunt gives denominator 1 and 2 true PA. `test_rate_change.py`: barrel fixture gives +1.25 and -2.25 points (sum equals the -1.0 change in barrels per PA, tolerance 1e-10), mix-only .15 to .25 case, absent-category and bad-share refusals. | Replays A to D need `league_plate_appearances` for 2016-25. Not available on the laptop (plan: zero `statcast_all_pitches` rows). Replay A (45 windows, 13,457 eligible, 12,381 scored) and B (true-PA-weighted gain) are blocked. Pending integration check: run on the rehearsal's rebuilt tables once its owner signs off. Not built: event audit (C), aligned forecast (D), frozen input manifest, one-disposition-per-row check. |
| 06 coverage inventory | Not started | Nothing. | None. | Needs the real database. Pending integration check after the reload rehearsal. Measurement-era field (2025 vs 2026 `plate_x`) is unbuilt. |
| S0 calendar-aware workload | Done in code | `study/series.py`: `run(..., calendar_aware=False)` adds a v2 streak keyed on calendar dates (a gap or unplayed date resets, a doubleheader adds one date). `replay_input(..., calendar_aware=True)` uses `series-sim-v2/` model prefix, defers when the hold's availability is unknown, and labels the variance diagnostic `variance_sensitivity`. A negative effective rate raises `NEGATIVE_RATE`. Default stays v1. | `test_series_simulator.py` (17 pass): v1 gives identical vectors for June 1-2 and June 1-3 gap (the defect); v2 differs and is lower after a gap; doubleheader counts once; negative rate rejected; unknown hold defers. | Section 13.1 "realized-use" label for outs-conditioned results is not added. Hold-and-fallback eligibility check for v2 covers the hold only through `_eligibility` (it already includes fallbacks). No fatigue coefficient is validated. |

## Wave B

| ID | Status | What changed | Tests and validation | Blockers and pending checks |
|---|---|---|---|---|
| 02 protocol records | Core done | New `study/protocol.py`: typed `Protocol`, `InputRelease`, `EligibilityRow`, `Prediction`, `Outcome`; canonical SHA-256 (sorted keys, UTF-8, no NaN); `store` writes into `lab_events` under new kinds (no migration), same digest is a no-op, changed content is a conflict; `utc` refuses naive timestamps; `label` returns prospective only if registered < issued <= first target game and every input has a first-known time by issue; `pair` is a full outer join (missing, extra, duplicate, partial or unordered bounds, unfrozen outcome, duplicate outcome all refused). | `tests/test_protocol.py` (4). Guard files `test_release.py`, `test_scorecards.py` still pass (38 total with S1 tests). | Not built: unique-eligibility-row check per subject and cutoff, decision-to-replay linkage with cycle rejection and staleness, release type with required checks, revision-bound approvals, 72-hour reconciliation rule. Replay-from-empty-database is covered only for `store`. Needs the maintainer's 00 decision for the decision-linkage part. |
| S1 simulation manifest | Done | New `study/sim_manifest.py`: `Manifest` (schedule, event vocabulary, outcome units, input digests, model, seed, draws, rule vintage, assumptions, unknowns) and `validate`/`manifest_digest`. Blocks duplicate `game_pk`, duplicate events, a schedule not known at issue, a schedule older than 2 days (proposed value, not evidence), expiry before issue, a club playing itself. | `tests/test_sim_manifest.py` (2): digest moves on seed, draws, input digest, unknowns and schedule version; stable on rebuild. | Not wired into `registry.py` or `decisions.py` yet. The 2-day schedule age is a placeholder pending editor approval. A "read-only reconstruction" from the real schedule table is untested (no data). |

## Not started

03, 04, 05, 07, 08, 09, S2 to S8, section 3 relationship registry. Waves B to F depend on 00 approval and on database access.
