# League transactions and all-club rosters

## Why

Step D1 of the [plan for what is left](../../../docs/RESEARCH_LAB_PLAN.md) asks for two things the lab does not have. Transactions load for the Padres only, through `ingest_transactions`, which replaces rows in place, so it keeps no first-observed time and no earlier version of a corrected row. Roster snapshots cover the Padres 40-man only. Control, absence history, minor-league assignment and the availability freeze all need every club.

Three facts found while drafting shape this change:

- The MLB transactions feed takes no team filter. One league-wide query returns every club's moves, so no 30-club loop is needed.
- The iMac's `mlb_transactions_league` (206,017 rows, 30 clubs, 2010 to 2025, keyed on transaction and club) is a subset of what the Trade Lab holds, not a full league record. For 2024 it has 14,451 transaction IDs against 62,291 in the Trade Lab, and every one of its IDs is in the Trade Lab. By type, 2024 trades are 247 against 335, designations for assignment 258 against 950, and assignments 3,306 against 27,254. Nothing in this repository writes that table, so it cannot be kept current. It stays untouched.
- The Trade Lab already holds 837,430 league transaction legs from that feed, from 1992 to 2026-11-12, with transaction, effective and resolution dates and both clubs per leg. Re-fetching 2010 to 2026 would copy what it has.
- The 40-man roster feed carries the injured list and minors status in season. For 2026-07-15 the Padres showed D10 (2 players), D15 (5), D60 (4), RM reassigned to minors (6) and a bereavement list entry. In the offseason it shows all 40 as Active.

## What Changes

- Schema v33: `transaction_legs` (immutable, one row per leg and version, with `first_observed_at`) and `transaction_loads` (one row per fetched or imported window).
- `pad lab import-transactions --db PATH`: read-only backfill of the Trade Lab's Stats API legs from 2010-01-01. Each row is marked retrospective when its first observation is long after the event.
- `pad lab load-transactions --start --end`: league-wide forward load in windows, idempotent, recording coverage whether or not a window returned rows.
- Two readers with required dates: what had happened by a date, and what the lab had observed by a date.
- Checks: both sides of every trade, window coverage without gaps, and a cross-check against the existing Padres table.
- `pad roster snapshot-all` and `pad roster snapshots --check-all`: capture and check the 40-man and active rosters of all 30 clubs through the existing snapshot rules.

## Impact

One schema bump, one new module under `ingest/` and CLI verbs. The existing `mlb_transactions` table, `ingest_transactions`, the daily sync and the bullpen packet's availability code are unchanged. Two transaction stores will coexist: the Padres table keeps feeding what it feeds now, and moving consumers to the archive is a separate change. The all-club snapshot is a command only. Whether it joins the iMac's launchd schedule is Rob's decision and is not made here.
