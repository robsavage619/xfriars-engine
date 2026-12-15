# Build order

## 1. Storage
- [x] 1.1 Schema v44: `xw_lahman_rejections`. Test migration from v43 and a second `pad init` changing nothing.

## 2. Views
- [x] 2.1 `_LAHMAN_IDS` and the disagreement branch honor rejections; absent table behaves as today. Tests for each scenario above, including one claim kept.

## 3. Command
- [x] 3.1 `study/identity_reject.py` and `pad lab identity-reject`: validation, dry-run effect, atomic idempotent write.
- [x] 3.2 `identity-allow` rule `rejected_claim`, listed first.

## 4. Run on the iMac
- [x] 4.1 Backup, `pad init`, dry run of the seed file, record counts. Result: C5 25 to 11 (three records left out, see evaluation.md). Then `--write`, then `identity-allow --write`, then C2 to C5 status.

## 5. Close
- [x] 5.1 Ruff, pyright, full suite against the 22-test baseline, mutation checks, docs, commit.
