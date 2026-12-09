# Tasks

## 1. Transactions

- [x] 1.1 Decide: refresh in the trades project or add `pad ingest transactions` (decided: `pad ingest transactions` here, into `mlb_transactions`, 00b5c6a)
- [x] 1.2 Store one row per transaction id (`transaction_id` is the primary key; 585 rows, 585 distinct)
- [x] 1.3 Check the Duran trade is one row (id 951608, 2026-12-01, all four players on the one row; the API shows no newer transactions through 2026-12-09)

## 2. Roster

- [x] 2.1 Add a roster refresh to sync (`roster` and `current-roster` steps)
- [x] 2.2 Check: stored roster equals the live 40-man (40 of 40, no player missing or extra, diffed against the API on 2026-12-09; no offline test, since it needs the network)

## 3. Pitching and contracts

- [x] 3.1 Ingest league pitching lines for acquired players (`ingest_league_pitcher_seasons`, a sync step)
- [x] 3.2 Check Bieber, Abreu and Romero have 2026 rows (Bieber, Abreu, and Romero for two clubs)
- [x] 3.3 Refresh `spotrac_player_contracts` from the trades project (refreshed 2026-12-08, now through 2027; 39 active Padres rows for 2027)
- [x] 3.4 Check contract terms exist for the December arrivals (Duran is on the 2027 Padres list at $10.5M; 35 of 40 rostered players have 2027 terms, the five without are Salas, Koenig, Gutierrez, Rodolfo Durán and Musgrove)
