# Scheduled backup

## Why

[ROLLBACK.md](../../../docs/ROLLBACK.md) says the scheduled backup does not exist. The charter requires a restore rehearsal before any scheduled write, and a backup taken once protects nothing the lab writes tomorrow. The iMac already runs eleven scheduled jobs that write to the database.

## What Changes

- `pad lab backup-run`: one command that backs up, rehearses the restore into a scratch database, records the result, and prunes old backups.
- `deploy/com.savage.padres-lab-backup.plist`, daily at 13:00 local, the same shape as the other lab jobs.
- `ops.metrics` adds `backup_missing` and `backup_stale` halt reasons.
- No schema change.

## Impact

The job reads the database and writes only under `~/lab-backups` and one row in `lab_restore_rehearsals`. It deletes only directories it made, and only after a passing run.
