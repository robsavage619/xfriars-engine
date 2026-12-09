# Design

## Context

The attached trades database has a `transactions` table through 2026-11-12 and `spotrac_player_contracts` through the 2026 season. This repo has no ingest command for transactions. `player_season_pitching` is Padres only.

## Goals / Non-Goals

**Goals:**

- Stored roster equals the live 40-man.
- Every rostered pitcher has a season line.

**Non-Goals:**

- Pitch-level data for new arrivals (phase 6a).
- Prospect data.

## Decisions

- Open decision, from the plan: refresh the `transactions` table in the trades project, or add `pad ingest transactions` here keyed on transaction id. Pick one before starting; do not build both.
- Contracts are refreshed from the trades project, which already owns the Spotrac scrape.
- League pitching ingest starts with acquired players and widens only if phase 6 needs the population.

## Risks / Trade-offs

- Two projects writing transaction data would drift. The decision above settles the owner.
- `available_roster_ids()` filters on `team_rosters.status`; a roster refresh must keep that column correct or injured players resurface.
