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

- Phase 2 shipped on 2026-12-08 in 00b5c6a and 8755086. The tasks were checked against the live database and the MLB Stats API on 2026-12-09.
- Contracts stay owned by the trades project. This repo reads them through the read-only `hist` attach and does not refresh them.

## Risks / Trade-offs

- Five 40-man players have no 2027 contract row (Salas, Koenig, Gutierrez, Rodolfo Durán, Musgrove). Whether Spotrac lists them is unchecked, so they would price as missing.
- Two projects writing transaction data would drift. The decision above settles the owner.
- `available_roster_ids()` filters on `team_rosters.status`; a roster refresh must keep that column correct or injured players resurface.
