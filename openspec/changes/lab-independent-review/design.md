# Design for independent review

## Storage

Assessments and configuration runs are `lab_events` rows with kinds `assessment` and `config_run`, using the same keys, digests and immutability as decisions. `lab.history()` already skips `decision`. Replace that literal with a shared tuple of engine-private kinds so one list names all of them. Sealed outcomes and scoring attempts get their own tables because they carry payload that must not leave through `history()` or any report.

Schema v30:
- `sealed_outcomes(exam_id PRIMARY KEY, sha256, payload JSON, sealed_at)`.
- `scoring_attempts(exam_id, attempt_no, at_time, result, PRIMARY KEY (exam_id, attempt_no))`, result `scored` or `refused`.

## Blinded packet

`pad review packet --decision CASE --revision N` or `--exam ID` prints the packet and its SHA-256. It is rebuilt from stored records, never supplied.

- Decision: version, cutoff, expires, games, policy, evidence rows, scenarios, draws count, model string, and per option: id, eligibility and outcome arrays. Omitted: disposition, selected, reasons, comparisons, option reason text, linked study IDs and the result digest. The reviewer recomputes the verdict with their own code or reads the arrays.
- Exam: protocol, metric, minimum gain, blocks, cutoff, window and arms with labels replaced by the hash of each arm's version, sorted by that hash. Omitted: investigator, role names, question and memory references.

## Assessment record (kind `assessment`)

id (case ID or exam ID), target_kind, target_digest, revision (decision revision or 1), packet_sha256, reviewer, verdict (`approve`, `revise`, `reject`), checks (a list of name, status `pass`, `fail` or `not_run`, note), reasons (list of nonblank text), previous (digest of the prior assessment of this target or null). Required check names: `leakage`, `alternative_cohort`, `placebo`, `stronger_baseline`.

Registration rules, in order, writing nothing on refusal:
1. The target exists, and `packet_sha256` equals the engine's rebuild of its blinded packet now. A reviewer shown anything else is refused with `PACKET_MISMATCH`.
2. For an exam, reviewer is not the exam's investigator (case-insensitive, trimmed), matching the existing self-approval rule. Decisions carry no owner field yet. That gap is stated in the output as `owner: unrecorded`, not guessed.
3. `approve` requires every required check to be present and `pass`. `not_run` or a missing check blocks approve. `revise` and `reject` require at least one reason.
4. Revisions follow lab rules: identical resubmission is a no-op, a divergent retry or a stale `previous` is refused.
5. An approval is about method. It never changes a belief state, a disposition or a production model. Those stay their own events.

## Sealed scoring

- `pad review seal EXAM_ID OUTCOMES.json` (steward): the exam must exist, its window must have ended, outcomes must cover exactly the exam's blocks with `null` for unavailable, and the exam must not already be sealed. Stores payload and its hash. No command prints a sealed payload.
- `pad review score EXAM_ID --reviewer NAME --lesson TEXT`: in one transaction, inserts a `scoring_attempts` row. If it is attempt 1, it reads the sealed payload, builds the existing `Resolution` (source = sealed hash), records it through `lab.record` and returns the evaluation summary, with result `scored`. Any later call inserts a `refused` row, returns `ALREADY_SCORED` and no payload. A crash between the insert and the resolution rolls both back.
- No agent endpoint, worker response, status command or report reads `sealed_outcomes`. A test greps the research API and worker modules and the lab report path for the table name.
- This is a process control inside one trust domain, not cryptography. It turns a second look into a refused, logged event. Encrypting payloads under a key Rob holds is the stronger option and is out of scope.

## Agent configuration comparison

`config_run`: id, packet_sha256 (the shared frozen input), config (`engine_only`, `one_researcher`, `full_team`), reviewer, order_seed, novel_reproducible (int), errors_introduced (int), errors_caught (int), decisions_changed (int), minutes (float, includes human review), usd (float, includes model, compute and data), accepted (`true`, `false` or `null` for unresolved).

`pad review compare --packets-from FILE` reads config runs and reports, over packets that have all three configs only (paired): counts per config, accepted investigations, usd and minutes per accepted investigation (null when zero accepted), net finding score `novel_reproducible + errors_caught - errors_introduced` per packet, and a fixed-seed bootstrap interval on each pairwise paired difference. `pending` counts unresolved runs per config and never enters a win, loss or mean. A config is flagged `no_gain` when its interval against the next simpler config includes 0. Reviewers are blind to config in the sense that the record carries only the order seed. The tool does not claim a shuffle happened.

## Retrieval

`pad review find QUERY [--kind hypothesis|assessment|belief]` searches rejected or retired work and returns date, source, state and reason:
- hypothesis_log rows whose outcome is not `emitted` (reason and as_of),
- assessments with verdict `reject` or `revise` (reasons),
- beliefs in state `retired` or `disputed` (lesson, falsifier).
Matching is case-insensitive substring on ID, metric, claim and reason text. No semantic search.

## Registry link

`study decisions` adds `assessment`: `approve`, `revise`, `reject` or `unassessed` for each revision's latest assessment, and the assessed packet hash. `current` is unchanged.

## Boundaries

No scoring of forecasts here (lab.evaluate already does that). No agent execution, no promotion, no publication. A passing assessment is not permission to publish.
