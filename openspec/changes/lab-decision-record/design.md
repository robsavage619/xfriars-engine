# Design

## ID and revisions

`decision_id` is the first 16 hex digits of SHA-256 over `question_id` and `action_deadline`, so opening the same call twice gives the same ID and the second open is reported as a duplicate. Every write appends a row `(decision_id, revision, previous_digest, digest, reason, status, section payloads, input_sha256, recorded_at)`; a row is never updated. `previous_digest` is the digest of the row before it (null on revision 1), and a write whose predecessor is not the newest row is refused. A revision carries all four sections forward, replacing only the one written.

## Sections and minimum evidence

Each section is a JSON object with required keys, checked on write; anything missing refuses the write.

- `cutoff`: owner, question_id (must exist in `lab_questions`), cutoff_at, action_deadline, resource_constraints, feasible_alternatives (at least two IDs, one of them the status quo), status_quo, excluded_candidates (each with a reason), evidence_ids. Every evidence ID must exist in `evidence_manifest` with `known_at` no later than `cutoff_at`.
- `forecast`: one entry per feasible alternative, each with source_snapshot_ids, code_version, model_version, seed, assumptions, projected_roles, outcome_distribution, binding_constraints and sensitivity. Needs a cutoff. Missing an alternative refuses the write.
- `verdict`: independent_assessment, material_disagreement, disconfirming_observation, recommendation (an alternative ID or `abstain`), max_price, expires_at, reconsider_trigger, frozen_scoring_rule, due_date. Needs a forecast.
- `resolution`: scoring_rule (must equal the verdict's frozen_scoring_rule), outcome_coverage, observed_results, baseline_comparison, error_diagnosis, next_test. Needs a verdict, and is refused before the verdict's `due_date`.

## Duplicates

`input_sha256` hashes the section payload with the SHA-256 of each cited evidence ID. If the newest row already holds the same section with the same `input_sha256`, nothing is written and the call returns the existing revision with `duplicate=True`.

## Invalidation and checks

`invalidate(conn, decision_id, reason, detail)` appends a row with status `invalidated` and reason one of `transaction`, `correction`, `role_change`, `expired_source`. Earlier rows, including the original verdict, are untouched. A later `add_section` for forecast or verdict returns the status to `forecast` or `verdict`. `check(conn, now)` reads, never writes, and lists open decisions with `EXPIRED` (verdict `expires_at` has passed) or `EVIDENCE_CORRECTED/<id>` (a newer SHA-256 is registered for a cited evidence ID); a resolved decision is never listed.

## Links

`link(conn, decision_id, kind, ref)` records where the ID appears: kind is `roster_board`, `dossier`, `scorecard` or `article`; `dossier` refs must be an existing `study_id`.

## Out of scope

Recommending anything, calling a model, the scorecards themselves (R4), automatic invalidation from the transactions feed, and migrating the bullpen cases.
