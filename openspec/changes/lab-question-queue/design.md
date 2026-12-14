# Design

## Identity

`question_id` is the first 16 hex digits of the SHA-256 of the six charter fields (decision, intervention, comparison, population, outcome, horizon), each lowercased with whitespace collapsed, joined with a unit separator. The same six fields always give the same ID; rewording an alias does not. `alias(conn, question_id, phrasing)` links another phrasing to an existing question and never creates one. A proposal whose ID already exists is refused with that ID named, so a duplicate cannot become a second question.

## Intake rule

`propose` refuses, writing nothing, when any of these is empty: the six identity fields, `disconfirming_result`, `simpler_explanation`, `decision_changing_fact`. It writes revision 1 in state `proposed`.

## Revisions

A row is never updated. `revise(conn, question_id, changes, now)` copies the newest revision, applies `changes`, and appends revision n+1. The charter's dossier fields are columns: prior_belief, competing_explanation, cohort, as_of, evidence_ids, code_revision, forecast, outcome, uncertainty, verdict, lesson, owner, revisit_trigger, and `supersedes` (a `question_id:revision` it replaces). Search keys are `player_ids`, `club_ids` and `mechanisms`.

States and moves: proposed to exploratory or retired; exploratory to registered, blocked or retired; registered to supported, inconclusive, blocked, disputed or retired; blocked, disputed and inconclusive back to registered or to retired; supported to disputed or retired; retired to exploratory only when `evidence_ids` has an ID the retired revision lacked. Any other move is refused. Moving to `registered` needs `registered_design` (endpoint, comparisons, sample, budget, stopping rule, scoring version). Moving to supported, inconclusive or retired needs a non-empty `lesson`. Moving to `blocked` needs `blocked_reason`, and a blocked question can never carry a verdict, because a failed data check is a collection task and not a baseball result.

## Queue

`queue(conn, today, slots, now)` reads the newest revision of each question in a schedulable state (exploratory, registered, blocked is excluded) and returns the ordered list, writing one `lab_queue_log` row per question with the reason it was taken or waited. Exclusions, each logged: `expired` (`expires_on` before today), `duplicate_active` (a question with the same intervention, comparison, population and outcome is already registered, and this one is not), `prohibited_source`, `unbounded_cost` (no `est_cost`), `cannot_finish` (today plus `est_days` is after `decision_by`). Order among the eligible: imminent rehearsal with `reversal_plausible` and `decision_by` within 72 hours; then overdue replications (`kind='replication'` and `revisit_on` before today); then novel; ties by earliest `decision_by` (none sorts last), then least `est_cost`, then `question_id`. The first `long` question takes the weekly deep-study slot unless an imminent reversal preempts it, and a preempted one is logged `preempted` and carried forward once: if it was already preempted, it takes the slot and the reversal takes a short slot. At most one deep slot is given per calendar week, Monday to Sunday, and long questions never take short slots. Everything not taken within `slots` is logged `waited` with its rank.

## Out of scope

Calling a model, pricing the expected benefit of new information (the charter keeps that for when decision value is calibrated), and any link to the hypothesis queue.
