# Build order

## 0. Decision
- [ ] 0.1 Rob confirms the plan to ship the worker core with only the fake dispatcher, and records ADR-017 before any real client is proposed. Stop here if he does not.

## 1. Schema and ledger
- [ ] 1.1 Schema v29: research_jobs, research_ledger, research_state. Test fresh and v28 upgrade.
- [ ] 1.2 Ledger and audit functions with no I/O beyond the connection. Test every invariant and the halt flag.

## 2. Service
- [ ] 2.1 Enqueue, lease order, heartbeat, expiry sweep, dispatch, deliver, release, with bearer token and loopback check. Test every spec scenario through the FastAPI test client on a temporary database.
- [ ] 2.2 Delivery routes proposals through app/results.land. Test that an action-shaped payload stays inert and a valid proposal lands.

## 3. Worker and CLI
- [ ] 3.1 Outbox, retry with the same key, FakeDispatcher with scripted faults. Test connection loss, restart redelivery and duplicate delivery against a live test service.
- [ ] 3.2 pad research worker, status, audit, release, budget. Test exit codes and that status counts equal table counts.
- [ ] 3.3 Test that a research failure leaves pad daily's result unchanged.

## 4. Handoff
- [ ] 4.1 Docs with one copyable run. ruff, pyright, suite. State plainly that nothing can spend a dollar until a real dispatcher exists and Rob approves it.
