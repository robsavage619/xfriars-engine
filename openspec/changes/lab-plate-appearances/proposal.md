# Plate appearances and the nightly append check

## Why

Step D6 of the [plan for what is left](../../../docs/RESEARCH_LAB_PLAN.md), and charter rows 148 and 149. League Statcast is loaded (8.7 million pitches, 2015 to 2026) but nothing derives one row per plate appearance, nothing builds daily hitter totals, and nothing checks the nightly append against finalized games. A missing game or a duplicated one would pass unseen.

Probing the iMac found:

- Regular-season games per season run 2,428 to 2,431 against 2,430 scheduled, so some seasons are a game short and one has an extra. A count alone cannot say which.
- Plate appearances are recoverable: the final pitch of each (game, at-bat) carries the event. About 100 to 130 at-bats a season have no event (incomplete), and Statcast labels 319 appearances in 2025 `truncated_pa`.
- Official totals exist to reconcile against: `player_season_batting` (Stats API, league-wide, PA, AB, H, 2B, 3B, HR, BB, SO), `lahman_batting` through 2025, and `game_schedule` (all 2,430 games a season, with status).
- Statcast rows carry no load time, so a per-row known-at date would need a new column on an 8.7 million row table. D2 already records when each append ran, so the known-at date comes from `known_run` instead.

## What Changes

- Schema v35: two views. `league_plate_appearances` (one row per completed appearance, with batter, pitcher, sides, final event, official wOBA numerator and denominator, estimate, `is_pa`, `is_ab`) and `league_hitter_days` (daily hitter totals).
- `pad lab pa-check --season N [--through DATE]`: game coverage by game ID against the schedule, duplicate pitch keys, incomplete at-bats, and reconciliation of derived season totals to the official ones. Exits 1 on a missing or extra game, a duplicate, or a league total outside tolerance.
- The nightly append records two checks on its D2 run: every final scheduled game for the appended days is present, and no duplicate keys.

## Impact

One schema bump, one module, one CLI verb, an edit to `league_append.run_append`. No new table, no new column, no change to what the append writes.
