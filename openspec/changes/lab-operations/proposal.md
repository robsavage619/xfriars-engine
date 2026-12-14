# Operational metrics and the restore rehearsal

## Why

The [charter](../../../docs/RESEARCH_LAB.md) wants the lab to track the last complete snapshot, pending and failed work, the oldest unresolved decision, forecast drift and reserved versus settled cost, to stop new research dispatch on an integrity or budget failure, and to require a documented rollback and a restore rehearsal before any scheduled write is enabled. Six launchd jobs already write to the iMac database on a schedule and no restore has ever been tried. Plan step R6.

## What Changes

- Schema v43: `lab_restore_rehearsals`.
- `study/ops.py`: `metrics`, `backup`, `rehearse_restore`, the `BACKUP` and `REBUILDABLE` table sets.
- `pad lab ops`, `pad lab backup --out DIR`, `pad lab restore-rehearsal DIR`.
- `docs/ROLLBACK.md`: the rollback procedure, written from what the rehearsal ran.

## Impact

`metrics` only reads. It reuses the research worker's own `status` for jobs, cost and the halt flag instead of recomputing them. `backup` writes files and never touches the database. No restore command is added: the rollback is the generated `restore.sql`, run by a person after stopping the jobs, and the rehearsal runs that same script on a scratch database.
