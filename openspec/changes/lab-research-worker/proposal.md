# Research worker core

## Why

Handoff row 5 of the [research charter](../../../docs/RESEARCH_LAB.md) asks for a separate worker that runs bounded packets, reserves cost before dispatch and queues writes through the service. The hard part is not the model call. It is surviving duplicate delivery, dead leases, lost connections, an empty budget and hostile source text without a double charge, a silent skip or a stalled daily briefing.

## Conflict to decide before any paid call

[ADR-014](../../../DECISIONS.md) says the app never calls a model, and the project rule says Claude only writes voice. A worker that spends tokens departs from both. This change does not resolve that. It builds the worker core with a `Dispatcher` interface and ships only a scripted fake. No API client, key handling or egress rule is added. Enabling a real client needs a new ADR (proposed number 017) from Rob, plus an egress allowlist decision. Until then the worker can only prove its safety properties.

## What Changes

- A local, token-protected research API on the existing service (the single writer): enqueue, lease, heartbeat, dispatch, deliver, release.
- Schema v29: `research_jobs`, `research_ledger` (append-only) and `research_state` (halt flag, budget cap).
- `pad research worker`, a separate process that holds no database connection. It speaks only to the service over loopback.
- `pad research status`, `pad research audit` and `pad research release`.
- Proposals are validated by strict schema and routed through the existing shape-classified door in `app/results.py`. No new door.
- No model client, packet producer, daily wiring, scheduling or publication.

## Impact

New modules under a `research` package, new endpoints in `app/api.py`, two tables and one state table. `pad daily`, Studio flows and the existing gates are unchanged, and a failure here never reaches them.
