# Design

## Metrics

`metrics(conn, now)` returns:

- `snapshot`: the newest Padres 40-man snapshot with its age in hours, and per `lab/` or `ingest` source the newest complete `ingest_runs` row with its age; a source whose newest run is incomplete is listed under `failed_runs`.
- `research`: the worker's `status` as it stands (job counts by state, oldest unresolved job, last delivered, reserved USD, cap, halt flag).
- `oldest_unresolved_decision`: among decisions whose newest revision is not `resolved`, the one first recorded earliest, with its age in days and its status.
- `drift`: for each scored set and method, mean signed error over the 30 days before the newest as-of date against the 30 days before that, each with its row count; null with the reason when either window has under 30 rows.
- `halt`: reasons to stop new research dispatch: `snapshot_stale` (newest snapshot older than 36 hours), `failed_run` (any `lab/` source's newest run incomplete) and the worker's own halt flag. An empty list means nothing in these metrics asks for a halt; the worker keeps its own gates.

## Backup

`BACKUP` names every table whose contents cannot be refetched or rebuilt (decisions, snapshots, consent, evidence, run records, drafts, predictions, hand-reviewed allowlists, every `lab_` table). `REBUILDABLE` names the raw history and feed tables that can be reloaded from public sources. A test requires every table `initialize` creates to be in exactly one set, so a new table forces a decision.

`backup(conn, out_dir, now)` writes one parquet file per `BACKUP` table that exists, a `restore.sql`, and `manifest.json` with per table: rows, a content fingerprint, the file's SHA-256 and bytes, plus the schema version. The fingerprint is the row count and the sum of 128-bit hashes of each row's text, with columns in alphabetical order, so it does not depend on row or column order. The restore script, for each table, runs `DELETE FROM t; INSERT INTO t BY NAME SELECT * FROM read_parquet(...)`.

## Rehearsal

`rehearse_restore(backup_dir, scratch_path, now)` checks every file's SHA-256 against the manifest, builds an empty scratch database with `initialize`, runs `restore.sql` against it, recomputes each fingerprint and compares. It returns the elapsed seconds, per-table problems and a verdict that is `pass` only with no problems. The result is stored in `lab_restore_rehearsals` by the CLI. A scratch path that already exists is refused.

## Out of scope

A command that restores over the live database, scheduling the backup, and changing the research worker's gates.
