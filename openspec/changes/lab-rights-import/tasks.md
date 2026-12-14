# Build order

## 1. Storage
- [ ] 1.1 Schema v32: the six tables and indexes, append-only. Test the migration from v31 and that a second `pad init` changes nothing.

## 2. Import
- [ ] 2.1 Read-only attach, the seven source tables, observation-date rule, identity checks, manifest. Test count mismatch, rejected rows, idempotent second run, source file unchanged.
- [ ] 2.2 Payroll cross check with the 0.5 to 1.5 gate. Test both sides and the modest-gap pass.

## 3. Readers
- [ ] 3.1 `known_as_of(date)` with no default and the thin-result report. Test a later row is excluded.
- [ ] 3.2 `consent_state` returning `unknown` by default and `disputed` when recorded. Test both.
- [ ] 3.3 `pad lab rights-coverage` against the newest roster snapshot.

## 4. Run on the iMac
- [ ] 4.1 `pad init` for v32, then one import from the Trade Lab database. Record the manifest, the observation spans and the Padres coverage counts in `reference_imac_ops.md` and `docs/evaluation.md`. Report plainly how much of the 40-man has any option state and that consent is unknown for all.

## 5. Close
- [ ] 5.1 Ruff, pyright, full suite against the 22-test baseline, docs, commit. Update the row 7 line in `docs/RESEARCH_LAB.md` to say which inputs now exist and which remain unsourced.
