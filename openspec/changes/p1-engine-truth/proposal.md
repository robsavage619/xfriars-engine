# Phase 1: make the engine true again

Source: `docs/GAP_PLAN.md`. About half a day. Every other phase depends on it.

## Why

The database stops on July 18, 2026 and the Padres finished 91-71. `pad coverage` reports no problem and `pad discover` still prints present-tense stories about a 48-50 team. Every gate compares a card to the database, and no gate compares the database to the calendar.

## What Changes

- Backfill July 19 through the end of the 2026 season.
- `pad sync` also runs pitching, schedule, pitch events and league cohorts.
- Staleness is judged by date per data domain. Today it is judged by season year.
- Present-tense stories are refused when the data is older than a threshold.
- The default season is the latest season with data. Today it is the calendar year.

## Capabilities

### New Capabilities

- `data-sync`: One sync command brings every stored table to the same latest date, so no domain falls behind the others without anyone noticing.
- `data-freshness`: The engine knows how old its data is and refuses to speak in the present tense about data that has gone stale.

### Modified Capabilities

None.

## Impact

`ingest/sync.py`, `storage/coverage.py`, `cli.py` (the `season or _la_today().year` pattern), and the 28 `date.today()` defaults found in the audit.
