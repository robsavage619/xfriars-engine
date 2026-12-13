# Build order

## 1. Inputs
- [x] 1.1 Find the roster, transaction and coverage-status tables the packet reads. Record exact names and columns in design.md before coding. If no dated roster or status source exists, say so and ship the builder with roster unknown.
- [ ] 1.2 Test: vintage filtering on ingested_at, future-dated rows excluded, duplicate rows counted once.

## 2. Builder
- [ ] 2.1 Pure function from rows to packet with no I/O and no clock. Test every spec scenario with small in-memory fixtures.
- [ ] 2.2 Test byte-identical reruns and refusal to overwrite a different file.

## 3. CLI and verifier
- [ ] 3.1 `pad study bullpen-packet` with build and `--verify`, documented exit codes 0, 3, 4 and one copyable invocation in docs/evaluation.md.
- [ ] 3.2 Test the late scratch and future-rows scenarios through the CLI on a temporary database.
- [ ] 3.3 Run ruff, pyright and the suite. Report coverage by club and role only from stored data. Stop before simulation, forecasts or any live decision.
