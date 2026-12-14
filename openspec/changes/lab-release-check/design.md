# Design

## Lookup

`lookup(conn, source, ids)` classifies each cohort ID against `xw_ids_seen`, `xw_unmapped` and `xw_ambiguous`: `mapped` (has a `person_key` and is not ambiguous), or excluded with a reason `unmapped` (in `xw_unmapped`, with its row count and season span), `ambiguous` (the ID is in `xw_ambiguous` for that source, or its person has several IDs in that source) or `unseen` (not in the data at all). It returns every ID with its reason and the counts; nothing is dropped from the output.

## Release

`release(conn, study_id, requires, results, capabilities, cohort, fields, dates, trade_lab, now)` returns and stores one `lab_releases` row:

- Each name in `requires` must have status `pass` in `results`. Missing, `not_run` and `fail` all fail it, so omitting a check cannot pass.
- `capabilities` maps each required capability to whether coverage backs it; a false or absent one fails.
- `cohort` is `{source, ids}`. Every excluded ID must have an accepted exception for this study; otherwise the release fails with the count of unaccepted exclusions. Counts, the excluded list and the accepted exceptions are stored whether it passes or not.
- `fields` are `table.column` names that must exist; `dates` maps `table.column` to a `(start, end)` that the column's minimum and maximum must cover. These are checked separately from the join proofs.
- `trade_lab` is the pinned version string and is stored.
- A cross-source person comparison (`cross_source=True`) adds C1 to C5 to `requires` and `cross-source-person` to the required capabilities.

The verdict is `pass` only when every problem list is empty. Problems are named, never summarized away.

## Exceptions

`accept_exception(conn, study_id, source, source_id, reason, accepted_by)` is refused unless a lookup run now shows the ID as excluded, and unless the reason and name are non-empty. It cannot be recorded for an ID that maps cleanly, and it is append-only (a second one for the same ID is a new row).

## Version pin

`trade_lab_version(path)` returns the file name, size and modification time of the attached Trade Lab database, so a later reader can tell which copy a release ran against.

## Out of scope

Running the checks inside the module (the CLI does that with the existing `create_views` and `run_checks`), changing any check, and blocking a study from being written.
