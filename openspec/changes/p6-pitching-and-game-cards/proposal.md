# Phase 6: pitching lane and a per-game card

Source: `docs/GAP_PLAN.md`. About two days, after phases 1 and 2.

## Why

The outlets that break through are built on pitching and on one repeatable format. The engine is strongest on hitters and picks a different story each day. `statcast_pitches` holds 14 pitchers, all Padres, with no spin, no extension and no league population.

## What Changes

- Pitch data for the whole staff plus a league sample for benchmarks.
- A start summary card for any Padres start.
- One fixed per-game card after every final.
- Both cards render and queue from the scheduled job.
- Pitching detectors for velocity change, pitch-mix change and new pitches.

## Capabilities

### New Capabilities

- `pitch-data`: Pitch-level data covers the whole staff and enough of the league to rank a pitcher against it.
- `start-summary-card`: One page that sums up a single start: line, pitch mix, velocity against the pitcher's season, whiffs by pitch and location.
- `game-card`: One fixed format after every final: score, turning point, one hitter note and one pitcher note.
- `pitching-detectors`: Pitching changes are detected under the same statistical guards as hitting.

### Modified Capabilities

None.

## Impact

`ingest/` (wider pitch ingest and a league sample), `render/` (two new card templates composed from `build_arsenal`, `build_zone` and `build_release`), `detect/` and the metric registry, the phase 5 daily job.
