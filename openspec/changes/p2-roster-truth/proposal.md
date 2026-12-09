# Phase 2: know who is a Padre

Source: `docs/GAP_PLAN.md`. About half a day.

## Why

The stored roster is 13 players short and 17 over against the live 40-man, transactions are four weeks stale and miss the December 1 moves, and there are no pitching lines for players who arrived from other clubs. The engine cannot say who is a Padre.

## What Changes

- Transactions are refreshed and stored once per transaction.
- The roster is refreshed as part of sync.
- League pitching lines are ingested, at least for acquired players.
- Contract terms are refreshed so December signings can be priced.

## Capabilities

### New Capabilities

- `roster-truth`: The stored roster, transactions and contract terms match the live club, so every card features players who are on the team and available.
- `league-pitching-lines`: Season pitching lines exist for pitchers outside the Padres, so an acquired pitcher has a record to talk about on the day he arrives.

### Modified Capabilities

None.

## Impact

`ingest/` (a transactions path and a league pitching path), the roster step in sync, the attached trades database (`transactions`, `spotrac_player_contracts`), `player_season_pitching`.
