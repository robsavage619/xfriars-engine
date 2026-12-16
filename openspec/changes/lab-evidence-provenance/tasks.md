# Build order

## 1. Storage and recorder
- [x] 1.1 Schema v34: six nullable columns on `ingest_runs`. Test migration from v33, old rows unchanged, second `pad init` changing nothing.
- [x] 1.2 `record_run` writes the new fields on clean exit only. Test clean run, failed run, writer that sets only `rows_written`.

## 2. Feeds
- [x] 2.1 League transactions load and import record coverage, counts, checks and content hash. Test same content twice gives the same hash, and a failed window flips its check.
- [x] 2.2 `snapshot-all` and the rights import record theirs. Test with the stub client from the D1 tests.
- [x] 2.3 League Statcast append records coverage and rows. Test it shows `NO_CHECKS`.

## 3. Readers
- [x] 3.1 `known_run` with a required date. Test before, after and between two runs, and the `TypeError`.
- [x] 3.2 `pad lab provenance [--max-age-days]` with the five flags and exit codes. Test each flag.

## 4. Run on the iMac
- [x] 4.1 `pad init` for v34, then one run of each recording feed: `load-transactions --days 7`, `snapshot-all`, `import-trade-lab`, and the league append if a game day is due. Record `pad lab provenance` output, including the unrecorded count. (Run 2026-12-14; the append was not due. 1,305 sources unrecorded.)

## 5. Close
- [x] 5.1 Ruff, pyright, full suite against the 22-test baseline, docs, commit. Mark D2 in the plan as built. (Done: commit 1a17be8 recorded the run; the plan marks D2 built.)
