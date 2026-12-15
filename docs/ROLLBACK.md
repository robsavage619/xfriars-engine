# Rollback and restore

What to do when a scheduled write damages the database, and what has been proven. Written from the restore rehearsal of 2026-12-14 on the iMac.

## What a backup holds

`pad lab backup --out DIR` writes one parquet file for each of 59 tables that cannot be refetched or rebuilt: decisions, snapshots, consent, evidence, run records, drafts, predictions, scored sets, hand-reviewed allowlists, standings and team rosters (point-in-time), and every `lab_` table. It also writes `restore.sql` and `manifest.json` (rows, a content fingerprint and a SHA-256 per file). The 2026-12-14 backup was 1,316,316 rows in 98 MB and took 19 seconds.

It does not hold the raw history and feed tables (Statcast, Lahman, Retrosheet, game logs, MiLB, league feeds). Those reload from their public sources with `pad ingest`. The reload has not been rehearsed.

`ops.py` refuses to back up when a table exists that it has no decision for, and a test fails when `initialize` creates one. That caught 11 tables on the live database that only an ingest creates. Each now has a decision.

## The scheduled backup

`com.savage.padres-lab-backup` runs `pad lab backup-run` at 13:00 local on the iMac. Each run writes a dated directory under `~/lab-backups`, rehearses the restore into a scratch database, stores the result and deletes the scratch files. After a passing run it keeps the newest seven dated directories and deletes the rest. A failing run keeps its directory renamed with `-failed` and prunes nothing. The job's log is `data/lab-backup.log`. If another process holds the database it retries three times, a minute apart, then fails. `pad lab ops` lists `backup_missing` or `backup_stale` when no restore rehearsal has passed in 48 hours.

## Before enabling or changing a scheduled write

```bash
uv run pad lab backup --out ~/lab-backup-$(date +%Y%m%d-%H%M)
```

```bash
uv run pad lab restore-rehearsal ~/lab-backup-YYYYMMDD-HHMM --scratch ~/lab-backup-YYYYMMDD-HHMM.scratch.db
```

The rehearsal checks every file against the manifest, builds an empty database with `initialize`, runs `restore.sql` on it and compares every table's fingerprint. Exit code 0 means pass. It stores the result in `lab_restore_rehearsals`. Delete the scratch database afterward. Do not enable a scheduled write on a backup whose rehearsal failed.

`pad lab ops` prints the operating state and exits 1 when it lists a halt reason: no 40-man snapshot, a snapshot older than 36 hours, a failed `lab/` run, or the research worker's own halt flag.

## Rolling back

1. Stop the scheduled jobs that write to the database. List them with `launchctl list` and unload each one that belongs to this project.
2. Copy the live database file aside with `cp` and keep the copy. This is the way back from a bad restore.
3. Run the newest verified backup's `restore.sql` against the live database. `ops.restore` points it at the directory the backup is in now, so a copy on another disk or machine restores as it is, and it deletes child tables before parents so foreign keys do not block a restore over a populated database:

```bash
uv run python -c "import duckdb, pathlib; from padres_analytics.study import ops; from padres_analytics.config import DUCKDB_PATH; c = duckdb.connect(str(DUCKDB_PATH)); ops.restore(c, pathlib.Path('DIR'))"
```

4. Run `pad lab ops` and check the halt list is empty and the counts match the backup's `manifest.json`.
5. Reload the jobs one at a time.

`restore.sql` touches only the backed-up tables. For each it creates the table when missing, adds any column the live table has gained, deletes the rows and loads the backup's rows. Raw history tables are left as they are. Everything written after the backup to a backed-up table is lost, so take a backup before each risky change, not once.

## What the rehearsal proved and what it did not

Proved: a backup restores into a freshly initialized database with every one of 59 tables matching its row count and content fingerprint, in 33 seconds, and a changed or missing file, a restore that drops rows, or a table with no decision each fail with the table named.

Also proved on 2026-12-14: the scheduled job ran under launchd (`kickstart`), exit code 0, and the run by hand and the launchd run each passed in about 45 seconds.

Not proved: a restore over the live database (steps 2 to 4 above were not run on it), the reload of the raw history tables, and off-machine copies: every backup sits on the same disk as the database. Restoring into a fresh database exposed two differences from the live schema, so the same difference may exist in the other direction: the live `predictions` table has a `detector` column that `initialize` does not create, and `standings` and `team_rosters` exist only because an ingest created them.
