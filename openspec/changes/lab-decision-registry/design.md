# Design for registering a decision

## Reuse, not a new store

Convention beats novelty: `lab_events` already gives append-only revisions, `UNIQUE(digest)`, `PRIMARY KEY (kind, item, revision)`, idempotent identical resubmission, and previous-hash checks (`lab.record`). A decision is a new event kind there. No second revision mechanism.

## Decision event

kind `decision`, item = case_id. Payload: the validated replay `Packet` verbatim, `result_sha256` (digest of `decide(packet)` output, computed by the registrar, never supplied), and `studies` (list of study IDs, may be empty). Digest rules follow replay design.md. `revision` and `previous` come from the packet and must equal lab_events sequencing and the immediate parent's digest.

## Registration rules (in order)

1. Parse and validate with the replay evaluator. Reject malformed or future-leaking packets with the field path and write nothing. A blocked verdict is recorded, not rejected: the refusal is part of the record.
2. Each `studies` ID must exist in `study_dossiers`. Unknown ID rejects.
3. Identical digest as the stored revision: return the stored digest, write nothing. Same (case_id, revision) with a different digest: reject as divergent retry. Revision 1 requires previous null. Revision N requires previous equal to the digest of N-1, and N-1 to exist. Gaps reject.
4. Wall clock enters only here: registration requires `now < expires` of the new revision, using UTC. Evaluation stays clock-free.
5. In one transaction, insert the event, the manifest rows and the dependency rows. Any failure rolls back all three. Reuse the engine's single write connection; a locked database is a visible error, never a retry loop or silent skip.

## Tables (schema v28, `CREATE TABLE IF NOT EXISTS`, bump `SCHEMA_VERSION`)

- `evidence_manifest(evidence_id, sha256, known_at, through, valid_until, status, first_registered, PRIMARY KEY (evidence_id, sha256))`. Same ID with a new sha256 is a new version. Rows are never updated or deleted. Identical row on re-registration is a no-op.
- `decision_dependencies(case_id, revision, evidence_id, sha256, PRIMARY KEY (case_id, revision, evidence_id))`. One row per evidence entry in the packet.

## Invalidation (derived, never stored)

A revision is `current` when it is the highest revision of its case, now < expires, and every dependency's `sha256` is still the latest manifest version for that `evidence_id` by `first_registered`. Otherwise report one reason per cause: `SUPERSEDED_REVISION`, `EXPIRED`, `EVIDENCE_CORRECTED/ID`. Only revisions that cite a corrected ID are affected. Stored verdicts are returned unchanged with `current=false`. Nothing is rewritten; a replacement is a new revision the producer submits.

## Interface

- `pad study register INPUT`: exit 0 recorded or identical, 1 recorded with blocked verdict, 2 rejected (message names the rule above).
- `pad study decisions [--case ID]`: one line per revision: case, revision, disposition, selected, current, reasons.

## Boundaries

Registration does not make a result usable for a live move. `publishable` stays false. Editorial dispositions and model promotion stay separate records. Revision of an exam, belief or review in `lab.py` is untouched.
