# Design for evidence provenance

## Why extend ingest_runs

A second manifest table would leave two records of one load and 25 writers on the old one. Adding nullable columns keeps every existing call working and puts the new fields in the place freshness checks already read.

## Schema (v34)

`ingest_runs` adds:
- `source_version VARCHAR`: what the source says about itself (an API path with its version, a Trade Lab file's modified time and size, a Savage CSV date). Null when the source gives none.
- `coverage_start DATE`, `coverage_through DATE`: the span of event dates the run covers. A quiet window still has a span.
- `counts_json JSON`: fetched, new, changed, held, rejected by reason. Keys vary by feed.
- `checks_json JSON`: check name to `{"ok": bool, "detail": str}`.
- `content_sha256 VARCHAR`: SHA-256 of the sorted per-row hashes the run saw. The same content loaded twice gives the same value.

The migration uses `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`, the way earlier column additions in `schemas.py` did. A second `pad init` changes nothing.

## record_run

The yielded dict keeps `rows_written` and accepts `source_version`, `coverage_start`, `coverage_through`, `counts`, `checks` and `content_sha256`. On clean exit they are written with the existing UPDATE. On an exception they are not, and `complete` stays false, so a failed run can never look recorded. A run that sets `coverage_through` without `checks` is stored, and `pad lab provenance` flags it `NO_CHECKS`.

## Feeds that record

| Source name | coverage | checks |
|---|---|---|
| `lab/transactions-load` (one run per `load-transactions` call) | window range | every window ok; fetched equals new plus held |
| `lab/transactions-import` | first to last imported date | stored plus held plus rejected equals source count |
| `lab/roster-snapshot-all` | the capture date | 30 clubs times the requested types captured, none failed |
| `lab/rights-import` | `spans` from the rights manifest, widest | table counts match; payroll ratio inside the band |
| `baseball-savant/league-pitches-append` | last game date appended | rows_written recorded; no checks defined yet, so `NO_CHECKS` shows |

`content_sha256` is the sorted leg hashes for the two transaction feeds, the sorted snapshot hashes for rosters and the combined table hashes for rights. The rights import's existing `rights_imports` row and the two D1 tables stay as they are and are not duplicated by this.

## Readers

`known_run(conn, source, as_of)` takes a required date and returns the newest run with `complete` true and `finished_at` before the end of `as_of`, or none. It never defaults to today.

`pad lab provenance [--max-age-days N]` prints one line per source: last finish, completeness, coverage through and its age in days, counts, checks failed. Flags: `UNRECORDED` (latest complete run has no coverage), `INCOMPLETE` (latest run failed), `CHECK_FAILED`, `NO_CHECKS`, and `STALE` only when `--max-age-days` is given, because a feed that is quiet in the offseason is not broken. Exit 1 on `INCOMPLETE` or `CHECK_FAILED`. Unrecorded sources are listed with a count and do not fail the command, since 20 of the 25 writers are outside this change.

## Out of scope

Retrofitting the other 20 writers (each is done when its feed is next touched; D3, D4 and D6 record from their first version). Linking decision evidence to a run. Backfilling coverage for old rows.
