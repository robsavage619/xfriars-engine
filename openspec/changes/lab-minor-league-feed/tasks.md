# Build order

- [x] 1.1 Schema v37 and migration test.
- [x] 1.2 Client methods: clubs, day lines (paginated), season totals.
- [x] 1.3 `capture_clubs` with the affiliation rule. Tests.
- [x] 2.1 `load_range`: parse, drop unaffiliated, outs check, hash, versioning, load rows, provenance. Tests.
- [x] 2.2 `reconcile`, `check` and `moves`. Tests with hand-built totals.
- [x] 3.1 CLI verbs and the daily launchd job.
- [ ] 4.1 iMac: run the full 2026 season and check it. Record results and the check, 2025 if time allows.
- [ ] 5.1 Ruff, pyright, suite against the 22-test baseline, docs, mark D3 built, commit.
