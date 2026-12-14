# Build order

## 1. Storage
- [x] 1.1 Schema v33: `transaction_legs`, `transaction_loads`, append-only. Test migration from v32 and a second `pad init` changing nothing.

## 2. Transactions
- [x] 2.1 Leg hashing and `leg_index`. Test that feed order does not change the key and that a changed description changes the hash.
- [x] 2.2 `import-transactions`: read-only, scope, count match, rejected reasons, idempotent. Test the Retrosheet exclusion.
- [x] 2.3 `load-transactions`: windows, date limits, failure handling, idempotence, quiet window row. Test with a stub client.
- [x] 2.4 `dated_by`, `known_by`, and `transactions-check` with the five checks.

## 3. Rosters
- [x] 3.1 `roster snapshot-all` over the 30 clubs with per-club failure handling, and `--check-all`. Test with a stub client, one failing club and a stale club.

## 4. Run on the iMac
- [x] 4.1 `pad init` for v33, the backfill from the iMac's Trade Lab copy, one forward load from the newest backfilled date to today, then `transactions-check`. Record counts, gaps, base misses, the by-type gap against the base and one-sided trades.
- [x] 4.2 One `snapshot-all` for both roster types. Record the status codes seen. Re-run during the season to confirm injured-list and minors codes arrive; until then the offseason Active-only answer is expected.

## 5. Close
- [x] 5.1 Ruff, pyright, full suite against the 22-test baseline, docs, commit. Mark D1 in the plan as built, and note that scheduling remains Rob's decision.
