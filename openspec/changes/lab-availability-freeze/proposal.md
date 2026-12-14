# Pregame availability freeze

## Why

Step D7 of the [plan](../../../docs/RESEARCH_LAB_PLAN.md) and the charter's "Before bullpen replay" row: for every reliever and game, freeze pregame availability as confirmed available, confirmed unavailable or unknown, with the dated source, the observation time and prior workload. The charter also says a player's absence from a game cannot establish that he was unavailable, so a bullpen replay needs this record frozen before the game, not rebuilt after it.

D1 supplies all-club roster snapshots and league transactions. D4 supplies absence episodes. Both are forward-captured, so this can only be frozen from now on. Past dates have no pregame vintage and are refused.

## What Changes

- `study/availability.py`: `freeze(conn, game_date, cutoff)` and `report(conn, game_date)`.
- New table `availability_freezes` (schema v36): one row per pitcher, club and game date per freeze, append only, with state, reason, source, source observation time, cutoff and prior workload.
- `pad lab freeze-availability [--date D]` and a launchd job on the iMac at 11:00, after the 10:20 all-club snapshot and before first pitch.
- Provenance run `lab/availability-freeze` with a check for each club that plays and has a fresh snapshot.

## Impact

One module, one table, one CLI verb, one schedule. Confirmed available needs a source the lab does not ingest yet (club pregame notes), so every active pitcher is `unknown` for now. The report says so rather than hiding it.
