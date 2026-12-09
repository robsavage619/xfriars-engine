# Phase 5: automation on the always-on machine

Source: `docs/GAP_PLAN.md`. About half a day, after phases 1 and 2.

## Why

Nothing runs unless Rob runs it. The data went stale in July because sync is manual, and a card only reaches the Board when someone asks for one.

## What Changes

- `pad serve` runs as a kept-alive service and is the only writer to the database.
- A scheduled sync job and a scheduled daily job call the server's API.
- The Studio opens on the laptop through a private tunnel.
- A failed or stale run is visible.

## Capabilities

### New Capabilities

- `scheduled-automation`: Sync and the daily story run on a schedule on the always-on machine, with one writer to the database and failures that are seen.

### Modified Capabilities

None.

## Impact

`board.py` (a new daily action beside `POST /api/actions/sync`), a service definition and two scheduled jobs on the always-on machine, the coverage panel in `studio/`.
