# Design

## Context

The stored numbers are right for the day they were ingested: fourteen of fourteen batting lines matched the API through July 18. `ingest/sync.py` lists six steps and none of them is pitching, schedule, pitch events or league cohorts. The STALE branch in `storage/coverage.py` compares season years only.

## Goals / Non-Goals

**Goals:**

- The stored 2026 season is complete and matches the source.
- A stale database is reported as stale and blocks present-tense output.

**Non-Goals:**

- Roster and transaction freshness (phase 2).
- Scheduling the sync (phase 5).

## Decisions

- Anchor recency to `max(game_date)` in the data and compare that to the wall clock. A detector's "recent stretch" then means recent in the data, and the freshness check decides whether the data is recent enough to talk about.
- Thresholds are per domain, because transactions go stale in a day and season aggregates do not change in the offseason. The offseason needs its own threshold so a complete season does not read as stale in December.
- Refuse on stale data by default. A flag for deliberate retrospective runs can be added when a retrospective story needs it.

## Risks / Trade-offs

- A strict threshold blocks all offseason work. The offseason rule above has to land in the same change.
- The backfill depends on the 48-hour staleness guard in leaderboard ingest, which has already blocked one refresh.
