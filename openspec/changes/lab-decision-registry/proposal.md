# Private decision registry

## Why

The offline replay (lab-decision-replay) proves one packet gives one verdict. It keeps nothing. A late correction, a mismatched parent or two identical submissions have no home, so an old call cannot be reproduced or invalidated on purpose. Handoff row 2 of the [research charter](../../../docs/RESEARCH_LAB.md) is this change.

## What Changes

- Register a replay packet and its verdict as an immutable decision revision in the existing `lab_events` table (new kind `decision`), through the existing `lab.record` path.
- Add a dated evidence manifest and a revision-to-evidence dependency table (schema v28). Link optional existing study IDs.
- Derive invalidation at read time. A late correction to an evidence artifact marks only the decision revisions that cite it. The stored verdict and its historical score never change.
- Add `pad study register` and `pad study decisions`.
- No agents, model calls, network, new writer, publication, forecasts or trade prices.

## Impact

Touches `learn/lab.py` (one new event kind), `study/replay.py` (reuse `decide`), `storage/schemas.py` (two tables, version bump) and `cli.py`. Existing replay, lab, dossier and daily behavior stay unchanged.
