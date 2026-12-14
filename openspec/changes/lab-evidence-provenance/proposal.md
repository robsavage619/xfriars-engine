# Evidence provenance on every load

## Why

Step D2 of the [plan for what is left](../../../docs/RESEARCH_LAB_PLAN.md) asks that every load say where its data came from, how far it reaches, how many rows it moved and what was checked. Today the lab has four separate records of that, none complete:

- `ingest_runs` has a source, two times, a completeness flag, a row count and a free-text note. About 25 call sites write it. It has no coverage end, no source version, no checks and no content hash.
- `transaction_loads` and `rights_imports` (both new) carry counts and spans for one feed each.
- `evidence_manifest` records what a decision depended on, not what a feed delivered.
- Nothing lets a replay ask which version of a feed the lab held on a given date.

A study that cites a feed today cannot say how current it was, and a feed that quietly stopped short looks the same as one that finished.

## What Changes

- `ingest_runs` gains nullable columns: `source_version`, `coverage_start`, `coverage_through`, `counts_json`, `checks_json`, `content_sha256`. No new table, so the existing 25 writers keep working and the one recording mechanism stays one.
- `record_run` accepts those fields from the caller and writes them on exit.
- The D1 feeds (league transaction load and import, all-club roster snapshots), the rights import and the nightly league Statcast append record them. The other writers are not changed here.
- `known_run(conn, source, as_of)` returns the newest complete run finished by the end of `as_of`, so a replay can name the version and coverage the lab held.
- `pad lab provenance` lists the latest run per source with its coverage, counts and checks, and names every source that records none.

## Impact

One schema bump (v34), edits to `runs.py` and five feed modules, one CLI verb. Old rows keep null coverage and show as unrecorded; nothing is backfilled or guessed. Linking `evidence_manifest` entries to a run's `content_sha256` is a separate change.
