# Build order

## 1. Storage and capture
- [x] 1.1 Schema v31 and the capture function with its refusals. Test every capture scenario, including an injected failure between the inserts.
- [x] 1.2 `pad roster snapshot` and `pad roster snapshots` with `--check`. Test exit codes and that no option sets the time.

## 2. Packet
- [x] 2.1 Live mode reads the newest eligible snapshot and records its provenance. Test eligible, after-cutoff, stale, later-capture verify stability and unchanged retrospective bytes. Existing bullpen tests keep their assertions. Only the fixture changes, to seed a snapshot where it seeded team_rosters.

## 3. Handoff
- [x] 3.1 Docs: the launchd definition, load and check commands, and the 36 hour window. ruff, pyright, suite.
- [x] 3.2 State that the first real live packet needs a series starting after a snapshot, and that no historical packet can ever be live.
