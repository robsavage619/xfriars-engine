# Design

## One run

1. Name the run `YYYYMMDD-HHMMSS` (UTC) under the root, default `~/lab-backups`.
2. Back up through a read-only connection, then close it.
3. Rehearse the restore into `<run>/scratch.db`, then delete the scratch files.
4. Open a write connection and store the rehearsal. If the database is locked, retry three times, 60 seconds apart, then fail visibly.
5. If the rehearsal passed, prune. If it failed, rename the run directory to `<name>-failed` so it is kept for inspection and never counted or pruned.
6. Exit 0 only when the rehearsal passed and the row was stored.

## Pruning

Only directories directly under the root whose names match `^\d{8}-\d{6}$` and that hold a `manifest.json`. Keep the newest `keep` (default 7) and delete the rest. A directory that does not match is never touched, so old hand-made backups and `-failed` runs stay.

## Staleness

`metrics` adds `backup_missing` when no passing rehearsal is stored and `backup_stale` when the newest passing one is older than 48 hours. Both join the halt list, so a failing job shows up in `pad lab ops` within two days.

## Out of scope

A restore over the live database, off-machine copies, and encrypting the backup.
